"""Build the shared 2026H1 CCPMP inputs and publish validated scenario subsets"""

import json

from pathlib     import Path
from contextlib  import ExitStack
from dataclasses import dataclass

import numpy  as np
import pandas as pd

from .cnes_acquisition import sha256
from .utils            import staged_path
from .ccpmp_routes     import extend_routes
from .cnes_selection   import nonnegative_integers, read_candidate_municipalities_csv
from .ccpmp_format     import DISTANCE_UNIT, FORMAT_VERSION, Instance, read_instance, write_instance


SCENARIOS = ("standard", "restricted")
PERIOD    = {
    "start" : "2026-01-01",
    "end"   : "2026-06-30",
}
PAIR      = ["origin_code"  , "destination_code" ]
ESTIMATED = ("proxy_imputed", "specific_estimate")

RESOLVED  = (
    "ok"            ,
    "intramunicipal",

    *ESTIMATED,
)

INPUTS = {
    "municipal_activity"          : "data/municipal_data_2026_first_half.csv"                         ,
    "cnes_candidates"             : "data/cnes_telesurgery_candidate_municipalities_brazil_202606.csv",
    "observed_od"                 : "data/origin_destination_data_2026_first_half.csv"                ,
    "sih_admissions"              : "data/oncology_prostatectomy_2026_first_half.csv"                 ,
    "cnes_metadata"               : "metadata/cnes_candidates.json"                                   ,
    "reference_scenario_metadata" : "metadata/scenario_parameters.json"                               ,
}


@dataclass(frozen=True)
class BuildResult:
    summary: list[dict]
    checks : list[dict]
    paths  : dict[str , Path]

    metadata_path   : Path
    reference_counts: dict


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _load_activity(paths):
    municipal = pd.read_csv(
        paths["municipal_activity"],

        dtype={"municipality_code": "string"},
    )

    codes = municipal["municipality_code"]

    _check(
        codes.str.fullmatch(r"[0-9]{7}").fillna(False).all() and codes.is_unique, "Municipal activity must use unique IBGE codes"
    )

    municipal = municipal.set_index("municipality_code").sort_index()
    for column in ("demand", "observed_supply"):
        municipal[column] = nonnegative_integers(municipal[column], column)

    demands    = municipal.loc[municipal.demand         .gt(0), "demand"         ]
    capacities = municipal.loc[municipal.observed_supply.gt(0), "observed_supply"]

    _check(not demands.empty and not capacities.empty, "Municipal activity must have demand and supply")

    observed = pd.read_csv(
        paths["observed_od"],

        dtype={
            code : "string"
            for code in PAIR
        },
        float_precision="round_trip",
    )

    od = observed.set_index(PAIR).sort_index()

    expected_pairs = pd.MultiIndex.from_product([demands.index, capacities.index], names=PAIR)

    _check(od.index.equals(expected_pairs), "Observed OD must cover each origin x existing provider once")

    flows = nonnegative_integers(od["observed_flow"], "observed_flow")

    _check(
        (
            np.isfinite(od.distance_km   ).all() and
            od.distance_km .ge  (0       ).all() and
            od.route_status.isin(RESOLVED).all()
        ),
        "Observed OD contains an invalid distance or status",
    )

    admissions = pd.read_csv(
        paths["sih_admissions"],

        dtype="string",
    ).rename(
        columns={
            "residence_ibge_code" : PAIR[0],
            "procedure_ibge_code" : PAIR[1],
        }
    )

    _check(
        (
            admissions["procedure_code"].eq     ("0416010121"                  ).fillna(False).all()         and
            admissions["admission_date"].between(PERIOD["start"], PERIOD["end"]).fillna(False).all()         and
            admissions[PAIR            ].notna  ()                                            .all(axis=None)
        ),
        "Invalid SIH procedure, period or municipality"
    )

    admissions_by_pair = admissions.groupby(PAIR).size()

    _check(
        (
            admissions_by_pair.index.isin(expected_pairs).all() and

            np.array_equal(flows                       , admissions_by_pair.reindex(expected_pairs, fill_value=0)) and
            np.array_equal(flows.groupby(level=0).sum(), demands                                                 ) and
            np.array_equal(flows.groupby(level=1).sum(), capacities                                              ) and

            int(demands.sum()) == int(capacities.sum()) == len(admissions)
        ),
        "Observed flows, admissions, municipal demand and observed supply disagree"
    )

    return demands, capacities, observed


def _route_summary(statuses, existing, candidates):
    destinations = sorted(set(existing) | set(candidates))

    values = statuses.loc[:, destinations].to_numpy().ravel()

    counts = {
        status : int(count)
        for status, count in pd.Series(values).value_counts().sort_index().items()
    }

    available = sum(counts.get(status, 0) for status in RESOLVED)

    return {
        "geographic_destinations" : len(destinations),
        "routes_required"         : len(values      ),
        "routes_available"        : available,

        "routes_estimated" : sum  (counts.get(status, 0) for status in ESTIMATED),
        "routes_missing"   : len  (values) - available                           ,
        "coverage_pct"     : round(100 * available / len(values), 4)             ,

        "complete"            : available == len(values),
        "route_status_counts" : counts,
    }


def _validate_shared(instances):
    standard = instances["standard"]

    standard_columns = {
        code : i
        for i, code in enumerate(standard.candidates)
    }

    _check(
        set(instances["restricted"].candidates) <= standard_columns.keys(), "Candidate sets must be nested: restricted ⊆ standard"
    )

    for scenario, instance in instances.items():
        _check(
            (
                (instance.origins, instance.demands, instance.existing, instance.capacities) ==
                (standard.origins, standard.demands, standard.existing, standard.capacities)
            ),
            f"Common CCPMP data differ in {scenario}"
        )

        selected = [standard_columns[code] for code in instance.candidates]

        _check(
            (
                np.array_equal(instance.distances_existing_km  , standard.distances_existing_km               , equal_nan=True) and
                np.array_equal(instance.distances_candidates_km, standard.distances_candidates_km[:, selected], equal_nan=True)
            ),
            f"Common distances differ in {scenario}"
        )


def _verify_export(path, expected):
    actual = read_instance(path, allow_incomplete=True)

    for field in ("origins", "demands", "existing", "capacities", "candidates", "complete"):
        _check(getattr(actual, field) == getattr(expected, field), f"Round trip changed {field}")

    for field in (
        "distances_existing_km", "distances_candidates_km", "distances_existing_rounded_km", "distances_candidates_rounded_km"
    ):
        _check(np.array_equal(getattr(actual, field), getattr(expected, field), equal_nan=True), f"Round trip changed {field}")

    return actual


def _reference_counts(summary, reference):
    standard = summary[0]

    prior = {
        "origins"                 : 784,
        "total_demand"            : reference["total_recorded_cases"                        ],
        "existing"                : reference["municipal_treatment_volume"]["municipalities"],
        "total_existing_capacity" : reference["total_recorded_cases"                        ],

        **{
            f"{key}_candidates" : reference["scenarios"][key]["candidate_municipalities"]
            for key in SCENARIOS
        },
    }

    current = {
        **{
            key : standard[key]
            for key in ("origins", "total_demand", "existing", "total_existing_capacity")
        },

        **{
            f"{row['scenario']}_candidates" : row["candidates"]
            for row in summary
        },
    }

    return {
        key : {
            "previous"   : prior[key],
            "current"    : value     ,
            "difference" : value - prior[key],
        }
        for key, value in current.items()
    }


def build_instances(root: Path, *, source_path: Path | None = None) -> BuildResult:
    """Build from the pinned routing source and record any unresolved pairs"""

    root = Path(root)

    inputs = {
        key : root / value
        for key, value in INPUTS.items()
    }

    demands, capacities, observed = _load_activity(inputs)

    candidates_csv = read_candidate_municipalities_csv(inputs["cnes_candidates"])

    cnes = json.loads(inputs["cnes_metadata"].read_text(encoding="utf-8"))

    _check(cnes["competence"] == "202606", "CCPMP 2026H1 expects June 2026 CNES candidates")

    reference = json.loads(inputs["reference_scenario_metadata"].read_text(encoding="utf-8"))

    origins, existing = tuple(demands.index), tuple(capacities.index)

    candidates = {
        key : tuple(sorted(candidates_csv.loc[candidates_csv.scenario.eq(key), "ibge_municipality_code"]))
        for key in SCENARIOS
    }

    destinations = tuple(sorted(set(existing) | set(candidates["standard"])))

    routes = extend_routes(
        observed    ,
        origins     ,
        destinations,
        root        ,

        source_path=source_path,
    )

    for matrix in (routes.distances_km, routes.statuses):
        _check(
            (
                tuple(matrix.index  ) == origins      and
                tuple(matrix.columns) == destinations
            ),
            "Common matrix axes differ from the origin and geographic destination codes"
        )

    observed_distances = observed.pivot(index=PAIR[0], columns=PAIR[1], values="distance_km")

    old             = observed_distances .loc[list(origins), list(existing)].to_numpy()
    common_existing = routes.distances_km.loc[:            , list(existing)].to_numpy()

    _check(np.array_equal(old, common_existing), "Common matrix changed an observed OD distance")

    observed_statuses = observed.pivot(index=PAIR[0], columns=PAIR[1], values="route_status")

    _check(
        np.array_equal(
            observed_statuses.loc[list(origins), list(existing)],
            routes.statuses  .loc[:            , list(existing)]
        ),
        "Common matrix changed an observed OD status"
    )

    instances = {
        key : Instance(
            origins                    ,
            tuple(map(int, demands   )),
            existing                   ,
            tuple(map(int, capacities)),
            codes                      ,
            common_existing            ,
            routes.distances_km.loc[:, list(codes)].to_numpy(),
        )
        for key, codes in candidates.items()
    }

    _validate_shared(instances)

    summary = [
        {
            "scenario" : key,

            "origins"                 : len(origins         ),
            "total_demand"            : int(demands   .sum()),
            "existing"                : len(existing        ),
            "total_existing_capacity" : int(capacities.sum()),
            "candidates"              : len(codes           ),
            "overlap"                 : len(set(existing).intersection(codes)),

            **_route_summary(routes.statuses, existing, codes),
        }
        for key, codes in candidates.items()
    ]

    paths = {
        key : root / f"data/ccpmp_{key}_2026H1.txt"
        for key in SCENARIOS
    }

    metadata_path = root / "metadata/ccpmp_instances_2026H1.json"

    checks = [
        {
            "check"  : label,
            "passed" : True ,
        } for label in (
            "Seven-digit unique codes and nonnegative integer demand/capacity"                        ,
            "SIH admissions, observed OD flow and municipal demand/supply agree by municipality"      ,
            "Identical origins, demands, providers and capacities; nested candidate sets"             ,
            "Aligned matrix axes and unchanged shared distances, including observed OD distances"     ,
            "Every available distance is finite and nonnegative; missing pairs have explicit statuses",
            "Round-trip validation preserves both distance representations and all instance data"     ,
        )
    ]

    checks.append(
        {
            "check"  : "Full geographic route coverage in both scenarios",
            "passed" : all(row["complete"] for row in summary)           ,
        }
    )

    reference_counts = _reference_counts(summary, reference)

    metadata = {
        "schema_version"  : 1,
        "instance_format" : {
            "identifier"    : "CCPMP"       ,
            "version"       : FORMAT_VERSION,
            "counts_line"   : "Three integers in order: origins, existing providers, candidates.",
            "distance_cell" : "precise_km|integer_km"                                            ,
        },

        "admission_period" : PERIOD            ,
        "cnes_competence"  : cnes["competence"],
        "cnes_rules"       : {
            "standard"   : "Broad candidates with GESPRG6E=1 or GESPRG6M=1 (high-complexity inpatient care).",
            "restricted" : "Standard candidates meeting all observable ST/LT/SR criteria."                   ,
        },

        "model_assumptions": {
            "origins"             : "Municipalities with demand > 0; demand is the demand column."    ,
            "existing"            : "Municipalities with observed_supply > 0, kept in every scenario.",
            "existing_capacity"   : "Observed production (observed_supply) stands in for capacity in the reference scenario."         ,
            "candidates"          : "A municipality may be an existing provider and a candidate. Installing its station adds capacity",
            "observed_flows"      : "Only used for data validation. Optimization may redistribute them."                              ,
            "external_parameters" : "p (number of new stations) and Q (procedures per station per semester) are experiment inputs."   ,
        },

        "distance": {
            "unit"              : DISTANCE_UNIT                                    ,
            "rounding"          : "Nearest integer with ties to even (numpy.rint).",
            "proxies"           : routes.provenance["proxies"          ],
            "specific_estimate" : routes.provenance["specific_estimate"],
        },

        "scenarios" : {
            row["scenario"] : {
                **row,

                "path" : str(paths[row["scenario"]].relative_to(root)),
            }
            for row in summary
        },
    }

    with ExitStack() as stack:
        staged = {
            key : stack.enter_context(staged_path(path))
            for key, path in paths.items()
        }

        for key, instance in instances.items():
            write_instance(staged[key], instance, allow_incomplete=True)

        _validate_shared(
            {key: _verify_export(staged[key], instance) for key, instance in instances.items()}
        )

        _check(
            all(
                instances[row["scenario"]].complete == row["complete"]
                for row in summary
            ),
            "Export status disagrees with the common route coverage"
        )

        for key, temporary in staged.items():
            metadata["scenarios"][key]["sha256"] = sha256(temporary)

        manifest = stack.enter_context(staged_path(metadata_path))

        manifest.write_text(
            json.dumps(
                metadata,

                indent      =2    ,
                ensure_ascii=False,
            ) + "\n",

            encoding="utf-8",
        )

        for key, temporary in staged.items():
            temporary.replace(paths[key])

        manifest.replace(metadata_path)

    return BuildResult(summary, checks, paths, metadata_path, reference_counts)
