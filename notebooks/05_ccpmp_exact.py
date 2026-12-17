import marimo

__generated_with = "0.26.1"
app = marimo.App(width="full")


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # EXACT CONDITIONAL CAPACITATED P-MEDIAN
    """)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    **Brazil · January–June 2026 SUS admissions · June 2026 CNES**

    How much travel could patients avoid by redistributing procedures across existing services? How much more could they save with new shared telesurgery stations? We minimize total travel for oncological prostatectomy over the semester and measure these two effects separately.
    """)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## MATHEMATICAL MODEL
    """)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    Each origin \(i\in I\) has demand \(D_i\). Every existing provider \(j\in J\) stays open with capacity \(U_j\) equal to its observed production. We choose \(p\) distinct candidate municipalities \(k\in K\), each adding capacity \(Q\). A municipality in both sets retains two separate capacity limits.

    The nonnegative integer flows \(x_{ij}\) and \(w_{ik}\) count procedures assigned to existing providers and new stations. Demand may split across destinations. Binary \(y_k\) records an installation. For either type of destination, \(d\) is the integer route length in km and \(\delta\) equals one when the first two IBGE digits differ and zero otherwise. \(L\) counts observed interstate procedures.

    \[
    \begin{aligned}
    \min\quad Z &= \sum_{i\in I}\sum_{j\in J} d_{ij}x_{ij} + \sum_{i\in I}\sum_{k\in K} d_{ik}w_{ik}\\
    \sum_{j\in J}x_{ij} + \sum_{k\in K}w_{ik} &= D_i && i\in I\\
    \sum_{i\in I} x_{ij} &\le U_j && j\in J\\
    \sum_{i\in I} w_{ik} &\le Qy_k && k\in K\\
    \sum_{k\in K} y_k &= p\\
    \sum_{i\in I}\sum_{j\in J}\delta_{ij}x_{ij} + \sum_{i\in I}\sum_{k\in K}\delta_{ik}w_{ik} &\le L\\
    x_{ij}, w_{ik} &\in \mathbb Z_{\ge 0},\quad y_k\in\{0,1\}.
    \end{aligned}
    \]
    """)


@app.cell
def _():
    import os
    import sys

    from pathlib import Path

    import pandas as pd
    import marimo as mo


    root = Path(__file__).resolve().parents[1]

    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    os.environ.setdefault("MPLCONFIGDIR", str(root / ".cache" / "matplotlib"))
    os.environ.setdefault("MPLBACKEND"  , "Agg"                              )


    import matplotlib.pyplot as plt

    from src.ccpmp_mip         import TIME_LIMIT
    from src.visualization     import STYLE, load_geographic_meshes
    from src.ccpmp_experiments import (
        P_VALUES,

        observed_metrics,
        load_study      ,
        check_optima    ,
        read_exact      ,
    )


    study    = load_study      (root )
    observed = observed_metrics(study)
    return (
        P_VALUES,
        STYLE,
        TIME_LIMIT,
        check_optima,
        load_geographic_meshes,
        mo,
        observed,
        pd,
        plt,
        read_exact,
        root,
        study,
    )


@app.cell(hide_code=True)
def _(mo, pd, study):
    _table = pd.DataFrame([
        {
            "List" : name.title(),

            "Origins"           : len(data.origins   ),
            "Demand"            : sum(data.demands   ),
            "Providers"         : len(data.existing  ),
            "Existing capacity" : sum(data.capacities),

            "Candidates"     : len(    data.candidates                      ),
            "Also providers" : len(set(data.candidates) & set(data.existing)),
        }
        for name, data in study.instances.items()
    ])

    mo.vstack([
        mo.md("## INPUT VALIDATION AND EXPERIMENTS"),

        mo.Html(_table.to_html(index=False, border=0)),

        mo.md(f"""
        > Demand, existing production and provider distances match across both instances.
        Restricted is a subset of standard with identical shared distances.
        The interstate ceiling is **{study.interstate_limit} procedures** and existing capacity slack is **0%**.
        """),
    ])


@app.cell
def _(P_VALUES, TIME_LIMIT, mo, study):
    _capacities = ", ".join(
        f"{l.lower()} {q}"
        for l, q in study.capacities.items()
    )

    mo.vstack([
        mo.md(f"""
        **Station counts** {", ".join(map(str, P_VALUES))}.

        **Six-month capacity** {_capacities}.

        **HiGHS via highspy** · {TIME_LIMIT} seconds per run · 0% requested relative gap.
        The search branches on station openings and adds routes using reduced costs.
        Integer subproblems resolve fractional flows when openings are fixed.
        A time-limited incumbent retains a lower bound from the root relaxation.
        """),
    ])


@app.cell
def _(check_optima, mo, pd, read_exact, root):
    _path = root / "metrics"

    summary = read_exact(_path)

    mo.stop(
        summary.empty, mo.md("Run the pilot to populate the results.")
    )

    locations = pd.read_csv(
        _path / "ccpmp_locations.csv",

        dtype={
            "municipality_code" : str,
        },
    )

    summary["total_seconds"          ] =       summary.model_build_seconds        +              summary.solve_seconds
    summary["station_utilization_pct"] = 100 * summary.procedures_at_new_stations / (summary.p * summary.station_capacity)

    check_optima(summary)

    baseline  = summary[summary.p == 0].iloc[0]
    scenarios = summary[summary.p >  0].sort_values(
        [
            "p"               ,
            "instance"        ,
            "station_capacity",
        ]
    )
    return baseline, locations, scenarios, summary


@app.cell(hide_code=True)
def _(baseline, mo, observed, pd):
    _labels = {
        "objective_value"  : "Total (km)"  ,
        "mean_distance_km" : "Mean (km)"   ,
        "p95_distance_km"  : "P95 (km)"    ,
        "max_distance_km"  : "Maximum (km)",

        "interstate_procedures" : "Interstate procedures",
    }

    _table = pd.DataFrame(
        [
            observed          ,
            baseline.to_dict(),
        ],

        index=[
            "Observed"                    ,
            "Reoptimized existing network",
        ]
    )

    _table = _table[list(_labels)].rename(columns=_labels).round(2)

    _saved = observed["objective_value"] - baseline.objective_value

    mo.vstack([
        mo.md("## TWO REFERENCE SCENARIOS"),

        mo.Html(
            _table
            .rename_axis("Reference")
            .reset_index()
            .to_html    (
                index =False,
                border=0    ,
            )
        ),

        mo.md(f"""
        Reassigning demand across existing providers saves **{_saved:,} km
        ({baseline.reduction_vs_observed_pct:.2f}%)** without adding stations.
        The single shared optimum at **p = 0** isolates the additional benefit of new capacity.
        """),
    ])


@app.cell(hide_code=True)
def _(P_VALUES, locations, mo, study, summary):
    _count = 1 + (len(P_VALUES) - 1) * len(study.capacities) * len(study.instances)

    _labels = {
        "instance"         : "List",
        "p"                : "p"   ,
        "station_capacity" : "Q"   ,

        "objective_value"  : "Total (km)",
        "mean_distance_km" : "Mean (km)" ,
        "p95_distance_km"  : "P95 (km)"  ,
        "max_distance_km"  : "Max (km)"  ,

        "interstate_procedures"      : "Interstate" ,
        "procedures_at_new_stations" : "At stations",

        "best_bound"    : "Bound (km)",
        "total_seconds" : "Time (s)"  ,
        "mip_gap"       : "Gap (%)"   ,

        "status" : "Status",
    }

    _table = summary[list(_labels)].copy()

    _table.instance  = _table.instance.str.title()
    _table.mip_gap  *= 100

    _pilot = locations[locations.p == 1]

    if (
        len(_pilot                           ) == len(study.capacities) * len(study.instances) and
            _pilot.municipality_code.nunique() == 1
    ):
        _site = _pilot.iloc[0]


    mo.vstack([
        mo.md(f"""
        ## COMPUTATIONAL RESULTS

        **{len(summary)} of {_count} runs saved** · **{(summary.status == "optimal").sum()} proven optimal**.
        Station utilization ranges from {_pilot.utilization_pct.min():.2f}% to {_pilot.utilization_pct.max():.2f}%.
        """),

        mo.ui.table(
            _table.rename(columns=_labels).round(3),

            selection=None,
            page_size=10  ,
        ),
    ])


@app.cell(hide_code=True)
def _(STYLE, baseline, mo, plt, scenarios):
    mo.stop(scenarios.empty)

    _plots = {
        "mean_distance_km"               : "Mean distance (km)"                   ,
        "marginal_distance_reduction_km" : "Total km saved per additional station",
        "station_utilization_pct"        : "New capacity used (%)"                ,
        "procedures_at_new_stations"     : "Procedures at new stations"           ,
        "total_seconds"                  : "Build and solve time (s)"             ,
        "mip_gap"                        : "Optimality gap (%)"                   ,
    }

    _series = scenarios.assign(mip_gap=100 * scenarios.mip_gap)

    _colors = {
        37 : "#087f5b",
        64 : "#0072B2",
        93 : "#D97706",
    }

    _groups = [
        (
            _list,
            _q   ,
            _series[
                (_series.station_capacity == _q   ) &
                (_series.instance         == _list)
            ],
        )
        for _q    in _colors
        for _list in (
            "restricted",
            "standard"  ,
        )
    ]

    _ticks = sorted(_series.p.unique())

    with plt.rc_context(STYLE):
        _fig, _axes = plt.subplots(3, 2, figsize=(12, 8), layout="constrained")

        for _ax, (_field, _title) in zip(_axes.flat, _plots.items()):
            _shared = _field not in (
                "marginal_distance_reduction_km",
                "station_utilization_pct"       ,
            )

            if _shared:
                _ax.scatter(
                    0               ,
                    baseline[_field],

                    s     =26       ,
                    zorder=4        ,
                    color ="#172534",
                )

            for _list, _q, _frame in _groups:
                _restricted = _list == "restricted"

                _offset = (
                    (list(_colors).index(_q) - 1) * 0.12 + (-0.025 if _restricted else 0.025)
                )

                _x = list(_frame.p + _offset)
                _y = list(_frame[_field]    )

                if _x and _shared and _field not in ("total_seconds", "mip_gap"):
                    _ax.plot(
                        [0               , _x[0]],
                        [baseline[_field], _y[0]],

                        lw   =1          ,
                        alpha=0.55       ,
                        color=_colors[_q],
                    )

                _ax.plot(
                    _x,
                    _y,

                    "o-" if _restricted else "s--",

                    ms   =5          ,
                    lw   =1.3        ,
                    color=_colors[_q],
                    label=f"Q = {_q} · {_list.title()}",
                )

            _ax.set_title(
                _title,

                loc       ="left",
                fontweight="bold",
            )
            _ax.set_xticks(([0] if _shared else []) + _ticks)

            _ax.grid(
                axis ="y"      ,
                color="#DFE5EA",
            )
            _ax.spines[
                [
                    "top"  ,
                    "right",
                    "left" ,
                ]
            ].set_visible(False)

            _ax.tick_params(length=0, pad=5)

            if _field in ("station_utilization_pct", "total_seconds"):
                _ax.set_ylim(bottom=0)

            if _field == "mip_gap" and not _series.mip_gap.any():
                _ax.set(ylim=(-0.05, 1), yticks=[0, 0.5, 1])

        _fig.legend(
            *_axes[0, 0].get_legend_handles_labels(),

            ncol   =3    ,
            frameon=False,
            loc    ="outside upper center",
        )

        _fig.supxlabel("Number of new stations (p)", fontsize=10)

        plt.close(_fig)


    mo.vstack([
        mo.md(r"""
        ## EFFECT OF STATION COUNT, CAPACITY AND ELIGIBILITY

        The dark point at zero is shared. Markers at each positive station count are offset
        horizontally for readability. Marginal savings equal the decrease in total km divided
        by the number of stations added since the previous count. Utilization is the share of
        \(p*Q\) assigned to new stations.
        """),

        _fig,
    ])


@app.cell(hide_code=True)
def _(mo, scenarios, study):
    mo.stop(scenarios.empty)

    _options = {
        f"{row.instance.title()} · p = {row.p} · Q = {row.station_capacity}" : row.Index
        for row in scenarios.itertuples()
    }

    _default = f"Restricted · p = 1 · Q = {study.capacities['Reference']}"

    selected = mo.ui.dropdown(
        _options,

        label="Saved scenario"                                          ,
        value=_default if _default in _options else next(iter(_options)),
    )


    mo.vstack([
        mo.md("## SELECTED MUNICIPALITIES"),

        selected,

        mo.md("Use the live notebook to switch scenarios. The HTML export shows the default selection."),
    ])
    return (selected,)


@app.cell
def _(load_geographic_meshes, root):
    _boundaries, states, _ = load_geographic_meshes(root)

    centroids = _boundaries.geometry.centroid
    return centroids, states


@app.cell(hide_code=True)
def _(STYLE, centroids, locations, mo, plt, selected, states, summary):
    _run = summary.loc[selected.value]

    _sites = locations[
        (locations.instance         == _run.instance        ) &
        (locations.p                == _run.p               ) &
        (locations.station_capacity == _run.station_capacity)
    ].sort_values(
        "allocated_procedures",

        ascending=False,
    )

    with plt.rc_context(STYLE):
        _map, _ax = plt.subplots(figsize=(6, 5.7), layout="constrained")

        states.plot(
            ax=_ax,

            facecolor="#F4F6F8",
            edgecolor="#B0B9C1",
            linewidth=0.5,
        )

        for _existing, _group in _sites.groupby("is_existing_provider"):
            _points = centroids.loc[_group.municipality_code]

            _ax.scatter(
                _points.x,
                _points.y,

                s         =60     ,
                zorder    =3      ,
                edgecolors="white",

                color="#D55E00"                if _existing else "#087f5b"                  ,
                label="With existing provider" if _existing else "Without existing provider",
            )

            if len(_sites) <= 5:
                for _point, _name in zip(_points, _group.municipality):
                    _ax.annotate(_name, (_point.x, _point.y), xytext=(6, 5), textcoords="offset points")

        _ax.set_axis_off()

        _ax.legend(loc="lower left", frameon=False)

        plt.close(_map)

    _labels = {
        "municipality_code"    : "IBGE"        ,
        "municipality"         : "Municipality",
        "state"                : "State"       ,
        "is_existing_provider" : "Provider"    ,
        "utilization_pct"      : "Use (%)"     ,
    }

    _table = (
        _sites[list(_labels)]
        .rename    (columns=_labels)
        .set_index ("IBGE"         )
    )


    mo.vstack([
        mo.md(f"###{_run.instance.upper()} · p = {_run.p} · {_run.station_capacity} PROCEDURES PER STATION"),

        mo.hstack(
            [
                _map,

                mo.vstack([
                    mo.md(f"""
                    Total travel falls by **{_run.reduction_vs_observed_pct:.2f}%** relative to observed flows.
                    New stations handle **{_run.procedures_at_new_stations} procedures** ({_run.station_utilization_pct:.2f}%).
                    """),

                    mo.ui.table(_table.round(2), selection=None),
                ]),
            ],

            widths=[0.44, 0.56],
        ),
    ])


if __name__ == "__main__":
    app.run()
