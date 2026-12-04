import marimo

__generated_with = "0.25.2"
app = marimo.App(width="full")


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # WHERE ARE PROSTATECTOMIES PERFORMED?
    """)
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    We compare candidate municipalities in Brazil's June 2026 health facility registry (CNES) with SUS admissions for **oncological prostatectomy** from January through June 2026.

    The **broad** scenario includes municipalities with a general or specialized hospital. The **standard** scenario requires at least one such hospital registered for high-complexity inpatient care. The **restricted** scenario also requires surgical facilities, adult ICU beds and inpatient imaging, laboratory and hemotherapy services.

    > **Obs**.: A candidate hospital and the hospital that performed the surgery may be different facilities in the same municipality.
    """)
    return


@app.cell
def _():
    import sys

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
        load_geographic_meshes,
        mo,
        pd,
        plt,
        read_candidate_municipalities_csv,
    )


@app.cell
def _(data, pd, read_candidate_municipalities_csv):
    _cnes = read_candidate_municipalities_csv(
        data / "cnes_telesurgery_candidate_municipalities_brazil_202606.csv"
    )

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
        data / "municipal_data_2026_first_half.csv",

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
def _(cities, mo, pd, performs, scenario_groups, scenarios, total_cases):
    _overlap = []
    _volumes = []

    _providers = performs.sum()

    for _key, _label in scenarios.items():
        _inside = cities.loc[cities[_key].gt(0)]

        _counts = {
            label : mask.sum()
            for label, mask in scenario_groups[_key].items()
        }

        _performed = int(_inside.observed_supply.sum())
        _resident  = int(_inside.demand         .sum())

        _overlap.append({
            "Scenario"                 :     _label  ,
            "Candidate municipalities" : len(_inside),

            **_counts,

            "Coverage of performing municipalities (%)" : round(
                100 * _counts["Candidates with surgery"] / _providers, 1
            ),
        })

        _volumes.append({
            "Scenario" : _label,

            "Cases treated in candidate municipalities"         : _performed              ,
            "Cases treated elsewhere"                           : total_cases - _performed,
            "Cases among residents of candidate municipalities" : _resident               ,

            "Share by place of treatment (%)" : round(100 * _performed / total_cases, 1),
            "Share by place of residence (%)" : round(100 * _resident  / total_cases, 1),
        })

    mo.vstack([
        mo.md(
            f"## CANDIDATE COVERAGE OF THE {_providers} MUNICIPALITIES PERFORMING SURGERY"
        ),

        mo.ui.table(pd.DataFrame(_overlap), selection=None),
    ])
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md("""
    ## CANDIDATE STATUS AND RECORDED SURGERY BY MUNICIPALITY
    """)
    return


@app.cell
def _(data, load_geographic_meshes, plt, scenario_groups):
    from src.visualization import STYLE as _map_style


    _boundaries, _states, _ = load_geographic_meshes(data.parent)

    _centroids                 = _boundaries.geometry.centroid
    _xmin, _ymin, _xmax, _ymax = _states    .total_bounds

    _margin = 0.025 * max(_xmax - _xmin, _ymax - _ymin)

    def plot_scenario_groups(scenario_key):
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

            for axis, (title, mask), color in zip(axes, groups.items(), colors, strict=True):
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
                    title =f"{title}\n{len(points):,} municipalities",
                    aspect="equal",

                    xlim=(_xmin - _margin, _xmax + _margin),
                    ylim=(_ymin - _margin, _ymax + _margin),
                )

                axis.set_axis_off()

        return figure

    return (plot_scenario_groups,)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### BROAD SCENARIO
    """)
    return


@app.cell(hide_code=True)
def _(plot_scenario_groups):
    plot_scenario_groups("broad")
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### STANDARD SCENARIO
    """)
    return


@app.cell(hide_code=True)
def _(plot_scenario_groups):
    plot_scenario_groups("standard")
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### RESTRICTED SCENARIO
    """)
    return


@app.cell(hide_code=True)
def _(plot_scenario_groups):
    plot_scenario_groups("restricted")
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## DISTRIBUTION OF SURGICAL VOLUME BY MUNICIPALITY OF TREATMENT
    """)
    return


@app.cell
def _(cities, mo, performs):
    _cases      =  cities.loc     [performs, "observed_supply"]
    _statistics = _cases .describe(percentiles=[0.10, 0.25, 0.50, 0.75, 0.90, 0.95])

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
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## STATION CAPACITY OVER SIX MONTHS
    """)
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    In Conitec's report on robot-assisted radical prostatectomy, the applicant reported an average of **260 robotic surgeries per system per year** at hospitals serving SUS. After excluding predominantly private hospitals, **129 of the 260** were prostatectomies. Using 2024 hospital prostatectomy volumes, the applicant estimated a feasible range of **150 to 375 surgeries per system per year**. We apply these bounds to total annual robotic volume in the low and high utilization scenarios [[Conitec report 1030](https://www.gov.br/conitec/pt-br/midias/relatorios/2025/relatorio-final-1030-prostatectomia-robotica-72#page=105)].

    For planning purposes, we use robotic surgery volumes to estimate telesurgery capacity. Each station represents one robot at the patient's hospital, handling one case at a time. Assuming equal throughput in both halves of the year, we multiply annual volume by the share of prostatectomies, divide by two and round down. The dedicated station estimate assumes the same annual throughput when all slots go to prostatectomy.
    """)
    return


@app.cell
def _(cities, mo, pd):
    _prostatectomy_share = 129 / 260

    _rows = []
    for _level, _annual in [
        ("Low"      , 150),
        ("Reference", 260),
        ("High"     , 375),
    ]:
        _shared = int(_annual * _prostatectomy_share / 2)

        _rows.append({
            "Utilization assumption"                    : _level ,
            "Prostatectomies in six months (shared)"    : _shared,
            "Prostatectomies in six months (dedicated)" : _annual // 2,

            "Municipalities above shared capacity" : cities.observed_supply.gt(_shared).sum(),
        })

    mo.vstack([
        mo.ui.table(pd.DataFrame(_rows), selection=None),
    ])
    return


if __name__ == "__main__":
    app.run()
