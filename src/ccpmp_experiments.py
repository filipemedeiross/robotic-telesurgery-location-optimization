"""Load the 2026H1 CCpMP study and compute experiment results"""

import json

from pathlib     import Path
from dataclasses import dataclass

import numpy  as np
import pandas as pd

from .utils import staged_path, write_json

from .ccpmp_pipeline import INPUTS    , PAIR
from .ccpmp_format   import Instance  , read_instance
from .ccpmp_mip      import Allocation, interstate, solve
from .cnes_selection import nonnegative_integers  , read_candidate_municipalities_csv


P_VALUES = (0, 1, 2, 3, 4, 5, 10, 15)

INSTANCE_NAMES = (
    "shared"    ,
    "standard"  ,
    "restricted",
)
FACILITY_TYPES = {
    "e" : "existing",
    "s" : "station" ,
}
EXACT_DECIMALS = (
    "mean_distance_km"         ,
    "reduction_vs_observed_pct",
    "reduction_vs_p0_pct"      ,
    "mip_gap"                  ,
    "model_build_seconds"      ,
    "solve_seconds"            ,
)

KEY = [
    "instance"        ,
    "p"               ,
    "station_capacity",
]

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Study:
    instances : dict[str, Instance]
    capacities: dict[str, int     ]

    observed        : np.ndarray
    interstate_limit: int
    municipalities  : pd.DataFrame


def load_study(root: Path = ROOT) -> Study:
    """Check the common network and align observed counts to the instance axes"""

    parameters = json.loads(
        (root / INPUTS["reference_scenario_metadata"]).read_text()
    )

    capacities = {
        row["utilization_assumption"] : row["prostatectomies_per_six_months_shared"]
        for row in parameters["station_capacity"]["estimates"]
    }

    instances = {
        name : read_instance(
            root / f"data/ccpmp_{name}_2026H1.txt"
        )
        for name in ("restricted", "standard")
    }

    r, s = instances.values()

    for field in (
        "origins"              ,
        "demands"              ,
        "existing"             ,
        "capacities"           ,
        "distances_existing_km",
    ):
        if not np.array_equal(getattr(r, field), getattr(s, field)):
            raise ValueError(f"Instances differ in {field}")

    subset = (
        pd
        .Index      (s.candidates)
        .get_indexer(r.candidates)
    )

    if (subset < 0).any() or not np.array_equal(r.distances_candidates_km, s.distances_candidates_km[:, subset]):
        raise ValueError("Restricted must be a distance-preserving subset of Standard")

    od = pd.read_csv(
        root / INPUTS["observed_od"],

        usecols=[
            *PAIR          ,
            "observed_flow",
        ],
        dtype  ="string",
    )

    flows = od.set_index(PAIR)["observed_flow"].sort_index()

    if not flows.index.equals(pd.MultiIndex.from_product([s.origins, s.existing])):
        raise ValueError("Observed OD pairs must match the existing network")

    observed = (
        nonnegative_integers(
           flows          ,
           "observed_flow",
        )
        .to_numpy()
        .reshape (len(s.origins), -1)
    )

    if not (
        observed.sum() == parameters["total_recorded_cases"] and
        np.array_equal(observed.sum(axis=1), s.demands     ) and
        np.array_equal(observed.sum(axis=0), s.capacities  )
    ):
        raise ValueError("Observed flows disagree with demand or existing production")

    limit = int(
        observed[interstate(s.origins, s.existing)].sum()
    )

    cities = read_candidate_municipalities_csv(
        root / INPUTS["cnes_candidates"]
    )
    cities = cities[cities.scenario == "standard"].set_index("ibge_municipality_code")

    return Study(
        instances ,
        capacities,
        observed  ,
        limit     ,

        cities.loc[
            list(s.candidates),

            [
                "municipality",
                "state"       ,
            ]
        ],
    )


def positive_flows(
    data       : Instance  ,
    allocation : Allocation,
) -> pd.DataFrame:
    tables = []

    for kind, codes, matrix, distances in (
        ("e", data.existing  , allocation.existing, data.distances_existing_km  ),
        ("s", data.candidates, allocation.stations, data.distances_candidates_km),
    ):
        i, j = matrix.nonzero()

        tables.append(pd.DataFrame({
            "origin_code"      : np.array(data.origins)[i],
            "destination_code" : np.array(codes       )[j],
            "facility_type"    : kind,

            "distance_km" : distances[i, j].astype(int),
            "procedures"  : matrix   [i, j],
        }))

    return pd.concat(tables, ignore_index=True)


def metrics(flows):
    distance = flows.distance_km
    counts   = flows.procedures
    cross    = flows.origin_code.str[:2] != flows.destination_code.str[:2]

    total = int(distance @ counts)

    return {
        "objective_value"  : total               ,
        "mean_distance_km" : total / counts.sum(),

        "interstate_procedures" : int(counts[cross].sum()),
        "p95_distance_km"       : int(np.percentile(distance, 95, weights=counts, method="inverted_cdf")),
        "max_distance_km"       : int(distance     .max()),
    }


def observed_metrics(study):
    data = study.instances["restricted"]

    return metrics(
        positive_flows(
            data, Allocation.observed(data, study.observed)
        )
    )


def check_optima(summary):
    """Dominance only applies to certified optima with nested feasible sets"""

    optimal = summary[summary.status == "optimal"]

    for row in optimal.itertuples():
        dominated = optimal[
            (optimal.p == 0) | (
                (optimal.p                <= row.p               ) &
                (optimal.station_capacity <= row.station_capacity) &
                (
                    (optimal.instance == row.instance) |
                    (row    .instance == "standard"  )
                )
            )
        ]

        if (dominated.objective_value < row.objective_value).any():
            raise ValueError(f"Optimal distance increased for {row.instance}, p={row.p}, Q={row.station_capacity}")


def _tables(study, name, p, q, summary, observed):
    data = study.instances[name if p else "restricted"]

    result = solve(
        data,
        p   ,
        q   ,
        study.interstate_limit,
        study.observed        ,
    )

    allocation = result.allocation

    key = dict(
        instance=name,
        p       =p   ,

        station_capacity=q if p else pd.NA,
    )

    flows = positive_flows(data, allocation)

    codes = np.array(data.candidates)[allocation.installed == 1]

    locations = (
        study
        .municipalities
        .loc        [codes              ]
        .rename_axis("municipality_code")
        .reset_index()
    )

    locations["is_existing_provider"] = locations .municipality_code.isin(data.existing)
    locations["allocated_procedures"] = allocation.stations         .sum (axis=0       )[allocation.installed == 1]

    locations["utilization_pct"] = 100 * locations.allocated_procedures / q if p else np.nan

    value    = result.objective_value
    baseline = value
    marginal = np.nan

    if p:
        baseline = summary.loc[
            summary.p == 0   ,
            "objective_value",
        ].item()

        prior = P_VALUES[P_VALUES.index(p) - 1]

        previous = baseline if not prior else summary.loc[
            (summary.instance         == name ) &
            (summary.station_capacity == q    ) &
            (summary.p                == prior),

            "objective_value",
        ].item()

        marginal = (previous - value) / (p - prior)

    new = int(locations.allocated_procedures.sum())

    row = {
        **key           ,
        **metrics(flows),

        "reduction_vs_observed_pct"      : 100 * (observed - value) / observed,
        "reduction_vs_p0_pct"            : 100 * (baseline - value) / baseline,
        "marginal_distance_reduction_km" : marginal,
        "procedures_at_new_stations"     : new     ,

        "best_bound"          : result.best_bound         ,
        "mip_gap"             : result.mip_gap            ,
        "model_build_seconds" : result.model_build_seconds,
        "solve_seconds"       : result.solve_seconds      ,
        "status"              : result.status             ,
    }

    return (
        pd.DataFrame([row]),

        locations.assign(**key),
        flows    .assign(**key),
    )


def _read_csv(path):
    return pd.read_csv(
        path,

        float_precision="round_trip",
        dtype          ={
            "station_capacity"  : "Int64",
            "municipality_code" : str,
            "origin_code"       : str,
            "destination_code"  : str,
    })


def read_exact(metrics_dir: Path) -> pd.DataFrame:
    """Read the saved scenarios, including an incomplete experiment grid"""

    parts = []

    for name in INSTANCE_NAMES:
        path = metrics_dir / f"ccpmp_exact_{name}.csv"

        if path.exists():
            parts.append(_read_csv(path))

    if not parts:
        return pd.DataFrame()

    return pd.concat(parts, ignore_index=True).sort_values(
        [
            "p"               ,
            "instance"        ,
            "station_capacity",
        ],

        ignore_index=True,
    )


def _write_csv(path, table):
    columns = KEY + [c for c in table if c not in KEY]

    with staged_path(path) as temp:
        table.to_csv(
            temp,

            index  =False  ,
            columns=columns,
        )

        temp.replace(path)


def _save_tables(output, metrics_dir, tables, names):
    summary, locations, flows = tables

    for name in names:
        _write_csv(output / f"ccpmp_flows_{name}.csv", flows[flows.instance == name])

    _write_csv(metrics_dir / "ccpmp_locations.csv", locations)

    for name in names:
        part = summary[summary.instance == name].copy()

        for column in EXACT_DECIMALS:
            part[column] = part[column].map("{:.3f}".format, na_action="ignore")

        _write_csv(metrics_dir / f"ccpmp_exact_{name}.csv", part)


def _read_legacy(paths, limit):
    summary, locations, flows = map(_read_csv, paths)

    if not (
        summary.existing_capacity_slack_pct.eq(0    ).all() and
        summary.interstate_limit           .eq(limit).all()
    ):
        raise ValueError("Saved runs disagree with the fixed experiment parameters")

    if not summary.instance.isin(INSTANCE_NAMES).all():
        raise ValueError("Unknown instance in saved runs")

    summary = summary.drop(columns=[
        "existing_capacity_slack_pct",
        "interstate_limit"           ,
        "station_utilization_pct"    ,
        "total_seconds"              ,
    ])

    flows["facility_type"] = flows.facility_type.map(
        {
            label : code
            for code, label in FACILITY_TYPES.items()
        }
    )

    if flows.facility_type.isna().any():
        raise ValueError("Unknown facility type in saved flows")

    return [summary, locations, flows]


def run_experiments(
    output: Path = ROOT / "results",

    *,

    full  : bool = False,
):
    study    = load_study      ()
    observed = observed_metrics(study)["objective_value"]

    output = Path(output).resolve()

    base        = ROOT if output == ROOT / "results" else output
    metrics_dir =                   base / "metrics"

    write_json(
        {
            "facility_type" : FACILITY_TYPES,

            "description" : "Flows to an existing provider (e) and to a newly installed station (s) use separate capacities.",

            "fixed_parameters" : {
                "existing_capacity_slack_pct" : 0                     ,
                "interstate_limit"            : study.interstate_limit,
            },
        },

        base / "metadata" / "ccpmp_experiments.json",
    )

    legacy_paths = [
        output / f"ccpmp_{kind}.csv"
        for kind in (
            "exact"    ,
            "locations",
            "flows"    ,
        )
    ]

    migrating = (
             legacy_paths[0]                        .exists() and
        not (metrics_dir / "ccpmp_exact_shared.csv").exists()
    )

    done = set()

    if migrating:
        tables  = _read_legacy(legacy_paths, study.interstate_limit)
    else:
        summary =  read_exact (metrics_dir )

        if summary.empty:
            tables = [summary, pd.DataFrame(), pd.DataFrame()]
        else:
            tables = [
                summary,

                _read_csv(metrics_dir / "ccpmp_locations.csv"),

                pd.concat(
                    [
                        _read_csv(
                            output / f"ccpmp_flows_{name}.csv"
                        )
                        for name in summary.instance.unique()
                    ],

                    ignore_index=True
                ),
            ]

    if not tables[0].empty:
        summary = tables[0]

        if summary.loc[summary.p == 0, "status"].item() != "optimal":
            raise ValueError("The shared reference must be optimal")

        check_optima(summary)

        done = set(
            summary[KEY]
            .fillna    ({"station_capacity" : 0})
            .itertuples(index=False  , name=None)
        )

        for i in (1, 2):
            tables[i] = tables[i].merge(
                summary[KEY],

                on      =KEY          ,
                validate="many_to_one",
            )

        if migrating:
            names = [
                name
                for name in reversed(INSTANCE_NAMES)
                if  name in summary.instance.values
            ]

            _save_tables(output, metrics_dir, tables, names)

            for path in legacy_paths:
                path.unlink()

    grid = [("shared", 0, 0)] + [
        (name, p, q)
        for p    in (P_VALUES[1:] if full else (1,))
        for name in study.instances
        for q    in study.capacities.values()
    ]

    for name, p, q in grid:
        if (name, p, q) in done:
            continue

        print(f"Solving {name}, p={p}, Q={q or 'N/A'}", flush=True)

        rows = _tables(
            study    ,
            name     ,
            p        ,
            q        ,
            tables[0],
            observed ,
        )

        if not p and rows[0].status.item() != "optimal":
            raise RuntimeError("An optimal shared reference is required before proceeding")

        for i, new in enumerate(rows):
            new["station_capacity"] = new.station_capacity.astype("Int64")

            tables[i] = pd.concat(
                [
                    tables[i],
                    new      ,
                ],

                ignore_index=True,
            )

        check_optima(tables[0])

        _save_tables(
            output     ,
            metrics_dir,
            tables     ,
            [name]     ,
        )

        print(
            rows[0][
                [
                    "status"         ,
                    "objective_value",
                    "mip_gap"        ,
                    "solve_seconds"  ,
                ]
            ].to_string(index=False),

            flush=True,
        )
