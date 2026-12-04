import marimo

__generated_with = "0.26.1"
app = marimo.App(width="full")


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # WHERE ARE PROSTATECTOMIES PERFORMED?
    """)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    We compare candidate municipalities in Brazil's June 2026 health facility registry (CNES) with SUS admissions for **oncological prostatectomy** from January through June 2026.

    The **broad** scenario includes municipalities with a general or specialized hospital. The **standard** scenario requires at least one such hospital registered for high-complexity inpatient care. The **restricted** scenario also requires surgical facilities, adult ICU beds and inpatient imaging, laboratory and hemotherapy services.

    > **Obs**.: A candidate hospital and the hospital that performed the surgery may be different facilities in the same municipality.
    """)


@app.cell
def _():
    import sys
    import json

    from pathlib import Path

    import pandas            as pd
    import marimo            as mo
    import matplotlib.pyplot as plt


    root = Path(__file__).resolve().parents[1]

    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


    from src.visualization  import load_geographic_meshes
    from src.cnes_selection import read_candidate_municipalities_csv

    data = root / "data"
    return (
        data,
        json,
        load_geographic_meshes,
        mo,
        pd,
        plt,
        read_candidate_municipalities_csv,
    )


@app.cell
def _(data, pd, read_candidate_municipalities_csv):
    source_paths = {
        "candidates"         : data / "cnes_telesurgery_candidate_municipalities_brazil_202606.csv",
        "municipal_activity" : data / "municipal_data_2026_first_half.csv"                         ,
    }

    _cnes = read_candidate_municipalities_csv(source_paths["candidates"])

    scenarios = {
        "broad"      : "Broad"     ,
        "standard"   : "Standard"  ,
        "restricted" : "Restricted",
    }

    _hospitals = _cnes.pivot(
        index  =[
            "ibge_municipality_code",
            "municipality"          ,
            "state"                 ,
        ],

        columns="scenario"                ,
        values ="candidate_establishments",
    ).reset_index(["municipality", "state"])

    _activity = pd.read_csv(
        source_paths["municipal_activity"],

        dtype={"municipality_code": "string"},
    ).set_index("municipality_code")

    cities = _hospitals.combine_first(
        _activity[
            [
                "municipality"   ,
                "state"          ,
                "demand"         ,
                "observed_supply",
            ]
        ]
    )

    _counts = [
        *scenarios,

        "demand"         ,
        "observed_supply",
    ]

    cities[_counts] = cities[_counts].fillna(0).astype(int)

    performs = cities.observed_supply.gt(0)

    total_cases = int(cities.observed_supply.sum())
    return cities, performs, scenarios, total_cases


@app.cell
def _(cities, performs, scenarios):
    scenario_groups = {}

    for _key in scenarios:
        _candidate = cities[_key].gt(0)

        scenario_groups[_key] = {
            "Candidates with surgery"     :  _candidate &  performs,
            "Candidates without surgery"  :  _candidate & ~performs,
            "Non-candidates with surgery" : ~_candidate &  performs,
        }
    return (scenario_groups,)


@app.cell
def _(cities, mo, pd, performs, scenario_groups, scenarios):
    scenario_results = {}

    _providers = int(performs.sum())
    for _key in scenarios:
        _inside = cities.loc[cities[_key].gt(0)]

        _counts = {
            label : int(mask.sum())
            for label, mask in scenario_groups[_key].items()
        }

        _performed = int(_inside.observed_supply.sum())
        _resident  = int(_inside.demand         .sum())

        scenario_results[_key] = {
            "candidate_municipalities" : len(_inside),

            "candidates_with_surgery"     : _counts["Candidates with surgery"    ],
            "candidates_without_surgery"  : _counts["Candidates without surgery" ],
            "non_candidates_with_surgery" : _counts["Non-candidates with surgery"],

            "performing_municipalities_covered_pct" : round(100 * _counts["Candidates with surgery"] / _providers , 1),
        }

    _columns = {
        "candidate_municipalities"              : "Candidate municipalities"   ,
        "candidates_with_surgery"               : "Candidates with surgery"    ,
        "candidates_without_surgery"            : "Candidates without surgery" ,
        "non_candidates_with_surgery"           : "Non-candidates with surgery",
        "performing_municipalities_covered_pct" : "Coverage of performing municipalities (%)",
    }

    _overlap = (
        pd.DataFrame.from_dict(
            scenario_results,

            orient="index",
        )[list(_columns)]

        .rename     (index=scenarios, columns=_columns)
        .rename_axis("Scenario")
        .reset_index()
    )

    mo.vstack([
        mo.md(
            f"## CANDIDATE COVERAGE OF THE {_providers} MUNICIPALITIES PERFORMING SURGERY"
        ),

        mo.ui.table(_overlap, selection=None),
    ])
    return (scenario_results,)


@app.cell(hide_code=True)
def _(mo):
    mo.md("""
    ## CANDIDATE STATUS AND RECORDED SURGERY BY MUNICIPALITY
    """)


@app.cell
def _(data, load_geographic_meshes, plt, scenario_groups, scenarios):
    from src.visualization import STYLE       as _map_style
    from src.utils         import staged_path as _staged_path


    _boundaries, _states, _ = load_geographic_meshes(data.parent)

    _centroids                 = _boundaries.geometry.centroid
    _xmin, _ymin, _xmax, _ymax = _states    .total_bounds

    _margin = 0.025 * max(_xmax - _xmin, _ymax - _ymin)

    def _plot_and_save_scenario(scenario_key, path):
        groups = scenario_groups[scenario_key]

        colors = (
            "#087f5b",
            "#0072B2",
            "#D55E00",
        )

        with plt.rc_context(_map_style):
            figure, axes = plt.subplots(
                1,
                3,

                figsize=(13.5, 4.7),

                sharex=True,
                sharey=True,
                layout="constrained",
            )

            title = (
                f"{scenarios[scenario_key]} scenario · January–June 2026"
            )

            figure.suptitle(title, fontsize=14, fontweight="bold")

            for axis, (group_label, mask), color in zip(axes, groups.items(), colors, strict=True):
                points = _centroids.loc[mask.index[mask]]

                _states.plot(
                    ax=axis,

                    linewidth=0.45,
                    facecolor="#F4F6F8",
                    edgecolor="#B0B9C1",
                )

                if points.empty:
                    axis.text(
                        0.5,
                        0.5,

                        "No municipalities in this group",

                        transform=axis.transAxes,
                        ha       ="center",
                        va       ="center",

                        bbox={
                            "facecolor" : "white",
                            "edgecolor" : "none" ,
                            "alpha"     : 0.9    ,
                        },
                    )
                else:
                    axis.scatter(
                        points.x,
                        points.y,

                        s         =10 ,
                        zorder    =3  ,
                        alpha     =0.8,
                        linewidths=0.2,
                        color     =color  ,
                        edgecolors="white",
                    )

                axis.set(
                    title =f"{group_label}\n{len(points):,} municipalities",
                    aspect="equal",

                    xlim=(_xmin - _margin, _xmax + _margin),
                    ylim=(_ymin - _margin, _ymax + _margin),
                )

                axis.set_axis_off()

            with _staged_path(path) as staged:
                figure.savefig(
                    staged,

                    format     ="pdf"  ,
                    bbox_inches="tight",

                    metadata={
                        "Title"        : title,
                        "CreationDate" : None ,
                        "ModDate"      : None ,
                    },
                )

                staged.replace(path)

            plt.close(figure)

        return figure

    scenario_map_paths = {
        key : (
            data.parent / "docs" / f"candidate_overlap_{key}_brazil_2026_first_half.pdf"
        )
        for key in scenarios
    }

    scenario_figures = {
        key : _plot_and_save_scenario(key, path)
        for key, path in scenario_map_paths.items()
    }
    return scenario_figures, scenario_map_paths


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### BROAD SCENARIO
    """)


@app.cell(hide_code=True)
def _(scenario_figures):
    scenario_figures["broad"]


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### STANDARD SCENARIO
    """)


@app.cell(hide_code=True)
def _(scenario_figures):
    scenario_figures["standard"]


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### RESTRICTED SCENARIO
    """)


@app.cell(hide_code=True)
def _(scenario_figures):
    scenario_figures["restricted"]


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## DISTRIBUTION OF SURGICAL VOLUME BY MUNICIPALITY OF TREATMENT
    """)


@app.cell
def _(cities, mo, performs):
    _cases      =  cities.loc     [performs, "observed_supply"]
    _statistics = _cases .describe(percentiles=[0.10, 0.25, 0.50, 0.75, 0.90, 0.95])

    municipal_volume_statistics = {
        "municipalities" : len(_cases),

        "mean"                      : float(_statistics["mean"]),
        "sample_standard_deviation" : float(_statistics["std" ]),
        "minimum"                   : int  (_statistics["min" ]),
        "median"                    : float(_statistics["50%" ]),
        "maximum"                   : int  (_statistics["max" ]),

        "percentiles" : {
            label.removesuffix("%") : round(value, 2)
            for label, value in _statistics.items()
            if  label.endswith("%")
        },
    }

    _table = (
        _statistics.drop("count")

        .rename(index={
            "mean" : "Mean"                       ,
            "std"  : "Standard deviation (sample)",
            "min"  : "Minimum"                    ,
            "10%"  : "10th percentile"            ,
            "25%"  : "25th percentile"            ,
            "50%"  : "Median (50th percentile)"   ,
            "75%"  : "75th percentile"            ,
            "90%"  : "90th percentile"            ,
            "95%"  : "95th percentile"            ,
            "max"  : "Maximum"                    ,
        })
        .round      (2)
        .rename_axis("Statistic")
        .reset_index(name="Cases per municipality")
    )

    mo.vstack([
        mo.md(f"""
        From January through June 2026, **{len(_cases)} municipalities** performed **{_cases.sum():,}
        oncological prostatectomies** recorded by SUS. Each municipality with at least one recorded
        case contributes one observation, regardless of candidate status.
        """),

        mo.ui.table(_table, selection=None),
    ])
    return (municipal_volume_statistics,)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## STATION CAPACITY OVER SIX MONTHS
    """)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    In Conitec's report on robot-assisted radical prostatectomy, the applicant reported an average of **260 robotic surgeries per system per year** at hospitals serving SUS. After excluding predominantly private hospitals, **129 of the 260** were prostatectomies. Using 2024 hospital prostatectomy volumes, the applicant estimated a feasible range of **150 to 375 surgeries per system per year**. We apply these bounds to total annual robotic volume in the low and high utilization scenarios [[Conitec report 1030](https://www.gov.br/conitec/pt-br/midias/relatorios/2025/relatorio-final-1030-prostatectomia-robotica-72#page=105)].

    For planning purposes, we use robotic surgery volumes to estimate telesurgery capacity. Each station represents one robot at the patient's hospital, handling one case at a time. Assuming equal throughput in both halves of the year, we multiply annual volume by the share of prostatectomies, divide by two and round down. The dedicated station estimate assumes the same annual throughput when all slots go to prostatectomy.
    """)


@app.cell
def _(cities, mo, pd):
    prostatectomy_share = 129 / 260

    station_capacity = []
    for _level, _annual in [
        ("Low"      , 150),
        ("Reference", 260),
        ("High"     , 375),
    ]:
        _shared = int(_annual * prostatectomy_share / 2)

        station_capacity.append({
            "utilization_assumption"                   : _level ,
            "prostatectomies_per_six_months_shared"    : _shared,
            "prostatectomies_per_six_months_dedicated" : _annual // 2,

            "municipalities_above_shared_capacity" : int(cities.observed_supply.gt(_shared).sum()),
        })

    _columns = {
        "utilization_assumption"                   : "Utilization assumption",
        "prostatectomies_per_six_months_shared"    : "Prostatectomies in six months (shared)"   ,
        "prostatectomies_per_six_months_dedicated" : "Prostatectomies in six months (dedicated)",
        "municipalities_above_shared_capacity"     : "Municipalities above shared capacity"     ,
    }

    _table = pd.DataFrame(station_capacity)[list(_columns)].rename(columns=_columns)

    mo.vstack([
        mo.ui.table(_table, selection=None),
    ])
    return prostatectomy_share, station_capacity


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## SAVE ARTIFACTS
    """)


@app.cell
def _(
    data,
    json,
    municipal_volume_statistics,
    prostatectomy_share,
    scenario_map_paths,
    scenario_results,
    station_capacity,
    total_cases,
):
    from src.utils import staged_path as _staged_path


    _root = data.parent

    _metadata = {
        "description" : "Municipal surgical activity and telesurgery station capacity scenarios in Brazil",

        "admission_period" : {
            "start" : "2026-01-01",
            "end"   : "2026-06-30",
        },

        "total_recorded_cases" : total_cases     ,
        "scenarios"            : scenario_results,

        "municipal_treatment_volume" : {
            **municipal_volume_statistics,
        },

        "station_capacity" : {
            "prostatectomy_share_at_shared_station" : prostatectomy_share,
            "estimates"                             : station_capacity   ,
        },

        "maps" : {
            scenario : path.relative_to(_root).as_posix()
            for scenario, path in scenario_map_paths.items()
        },
    }

    _path = _root / "metadata" / "scenario_parameters.json"

    with _staged_path(_path) as _temporary:
        _temporary.write_text(
            json.dumps(
                _metadata,

                indent      =2,
                ensure_ascii=False,
                allow_nan   =False,
            ) + "\n",

            encoding="utf-8",
        )

        _temporary.replace(_path)


if __name__ == "__main__":
    app.run()
