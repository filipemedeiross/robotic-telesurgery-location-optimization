"""Run the 2026H1 pilot or resume the complete CCpMP grid with --full"""

import json
import argparse

from pathlib     import Path
from dataclasses import dataclass

import numpy  as np
import pandas as pd

from .utils import staged_path

from .ccpmp_pipeline import INPUTS    , PAIR
from .ccpmp_format   import Instance  , read_instance
from .ccpmp_mip      import Allocation, interstate, solve
from .cnes_selection import nonnegative_integers  , read_candidate_municipalities_csv


P_VALUES = (0, 1, 2, 3, 4, 5, 10, 15)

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
        ("existing", data.existing  , allocation.existing, data.distances_existing_km  ),
        ("station" , data.candidates, allocation.stations, data.distances_candidates_km),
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
        **key,

        "existing_capacity_slack_pct" : 0                     ,
        "interstate_limit"            : study.interstate_limit,

        **metrics(flows),

        "reduction_vs_observed_pct"      : 100 * (observed - value) / observed,
        "reduction_vs_p0_pct"            : 100 * (baseline - value) / baseline,
        "marginal_distance_reduction_km" : marginal,
        "procedures_at_new_stations"     : new     ,
        "station_utilization_pct"        : 100 * new / (p * q) if p else np.nan,

        "best_bound"          : result.best_bound         ,
        "mip_gap"             : result.mip_gap            ,
        "model_build_seconds" : result.model_build_seconds,
        "solve_seconds"       : result.solve_seconds      ,
        "total_seconds"       : result.total_seconds      ,
        "status"              : result.status             ,
    }

    return (
        pd.DataFrame([row]),

        locations.assign(**key),
        flows    .assign(**key),
    )


def run_experiments(
    output: Path = ROOT / "results",

    *,

    full  : bool = False,
):
    study    = load_study      ()
    observed = observed_metrics(study)["objective_value"]

    paths  = [
        output / f"ccpmp_{name}.csv"
        for name in (
            "exact"    ,
            "locations",
            "flows"    ,
        )
    ]

    tables = [
        pd.DataFrame()
        for _ in paths
    ]

    done = set()

    if paths[0].exists():
        types = {
            "station_capacity"  : "Int64",
            "municipality_code" : str,
            "origin_code"       : str,
            "destination_code"  : str,
        }

        tables  = [
            pd.read_csv(path, dtype=types)
            for path in paths
        ]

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

        for path, table in zip(paths[::-1], tables[::-1]):
            with staged_path(path) as temp:
                table.to_csv(
                    temp,

                    index  =False,
                    columns=KEY + [
                        c
                        for c     in table
                        if  c not in KEY
                    ],
                )

                temp.replace(path)

        print(
            rows[0][
                [
                    "status"         ,
                    "objective_value",
                    "mip_gap"        ,
                    "total_seconds"  ,
                ]
            ].to_string(index=False),

            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument("--full"  , action="store_true",                           help="Run all station counts instead of just p=[0-1]")
    parser.add_argument("--output", type  =Path        , default=ROOT / "results", help="Directory for new or resumed results"          )

    args = parser.parse_args()

    run_experiments(args.output, full=args.full)
