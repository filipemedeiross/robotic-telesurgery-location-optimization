import marimo

__generated_with = "0.26.1"
app = marimo.App(width="full")


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # CONDITIONAL CAPACITATED P-MEDIAN INSTANCES
    """)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    **Brazil · January–June 2026 SUS admissions · June 2026 CNES**

    The two instances share the same demand for oncological prostatectomy, the same existing services and one common origin–destination matrix. The CNES eligibility list changes across the standard and restricted scenarios.

    Municipalities with positive demand are origins. Municipalities with positive observed production are existing providers. Their observed semester production serves as the reference scenario's capacity proxy.

    In the model, an eligible municipality with an existing service is both a provider and a candidate. The model allows up to one new station per candidate municipality and assumes the station adds capacity. Optimization can reassign observed flows. Each experiment supplies the number of new stations \(p\) and their semester capacity \(Q\).
    """)


@app.cell
def _():
    import sys

    from pathlib import Path

    import pandas as pd
    import marimo as mo


    root = Path(__file__).resolve().parents[1]

    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    from src.ccpmp_pipeline import build_instances


    scenarios = {
        "standard"   : "Standard"  ,
        "restricted" : "Restricted",
    }
    return build_instances, mo, pd, root, scenarios


@app.cell
def _(build_instances, root):
    result = build_instances(root)
    return (result,)


@app.cell(hide_code=True)
def _(mo, pd, result, scenarios):
    _labels = {
        "origins"                 : "Origin municipalities"                                            ,
        "total_demand"            : "Total demand (procedures)"                                        ,
        "existing"                : "Existing providers"                                               ,
        "total_existing_capacity" : "Total existing capacity (procedures)"                             ,
        "candidates"              : "Candidate municipalities"                                         ,
        "overlap"                 : "Municipalities with an existing service and candidate eligibility",
        "geographic_destinations" : "Distinct geographic destinations"                                 ,

        "routes_required"  : "Geographic routes required"           ,
        "routes_available" : "Geographic routes available"          ,
        "routes_estimated" : "Available routes estimated or imputed",
        "routes_missing"   : "Geographic routes pending"            ,

        "coverage_pct" : "Route coverage",
        "complete"     : "Route status"  ,
    }

    _summary = (
        pd.DataFrame(result.summary  )
        .set_index  ("scenario"      )
        .loc        [list (scenarios)]
        .rename     (index=scenarios)
    )

    _summary["coverage_pct"] = _summary["coverage_pct"].map(lambda value: f"{value:.2f}%")
    _summary["complete"    ] = _summary["complete"    ].map(
        {
            True  : "Complete"      ,
            False : "Pending routes",
        }
    )

    _table = (
        _summary[list(   _labels)]
        .rename (columns=_labels)
        .T
        .rename_axis("Metric")
        .reset_index()
    )

    mo.vstack([
        mo.md("## SCENARIO COMPARISON"),

        mo.Html(_table.to_html(index=False, border=0)),

        mo.md(
            "Route counts refer to distinct origin–destination pairs. "
            "A provider and candidate in the same municipality share one geographic route."
        ),
    ])


@app.cell
def _(result, root, scenarios):
    import os as _os

    _os.environ.setdefault("MPLCONFIGDIR", str(root / ".cache" / "matplotlib"))
    _os.environ.setdefault("MPLBACKEND"  , "Agg"                              )

    import matplotlib.pyplot as _plt

    from src.ccpmp_format  import read_instance          as _read_instance
    from src.visualization import STYLE                  as _map_style
    from src.visualization import load_geographic_meshes as _load_geographic_meshes


    _boundaries, _states, _ = _load_geographic_meshes(root)

    _centroids                 = _boundaries.geometry.centroid
    _xmin, _ymin, _xmax, _ymax = _states    .total_bounds

    _margin = 0.025 * max(_xmax - _xmin, _ymax - _ymin)

    with _plt.rc_context(_map_style):
        instance_maps, _axes = _plt.subplots(
            2,
            3,

            figsize=(13.5, 9.2),

            sharex=True,
            sharey=True,
            layout="constrained",
        )

        for _row, _key in enumerate(("restricted", "standard")):
            _instance = _read_instance(result   .paths[_key], allow_incomplete=True)
            _existing = set           (_instance.existing   )

            _new_candidates = [
                code
                for code     in _instance.candidates
                if  code not in _existing
            ]

            _columns = (
                ("Demand"                             , _instance.origins  , "#0072B2"),
                ("Existing providers"                 , _instance.existing , "#D55E00"),
                ("Candidates without existing service", _new_candidates    , "#087f5b"),
            )

            for _axis, (_label, _codes, _color) in zip(_axes[_row], _columns, strict=True):
                _points = _centroids.loc[list(_codes)]

                _states.plot(
                    ax=_axis,

                    linewidth=0.45,
                    facecolor="#F4F6F8",
                    edgecolor="#B0B9C1",
                )

                _axis.scatter(
                    _points.x,
                    _points.y,

                    s         =10 ,
                    zorder    =3  ,
                    alpha     =0.8,
                    linewidths=0.2,
                    color     =_color ,
                    edgecolors="white",
                )

                _axis.set(
                    title =f"{scenarios[_key]} · {_label}\n{len(_points):,} municipalities",
                    aspect="equal",

                    xlim=(_xmin - _margin, _xmax + _margin),
                    ylim=(_ymin - _margin, _ymax + _margin),
                )

                _axis.set_axis_off()

        _plt.close(instance_maps)
    return (instance_maps,)


@app.cell(hide_code=True)
def _(instance_maps, mo):
    mo.vstack([
        mo.md("## GEOGRAPHIC DISTRIBUTION BY SCENARIO"),

        instance_maps,
    ])


@app.cell(hide_code=True)
def _(mo, pd, result, scenarios):
    _labels = {
        "ok"                   : "Road estimate from the source matrix"   ,
        "intramunicipal"       : "Within the same municipality"           ,
        "proxy_imputed"        : "Origin proxy imputation"                ,
        "specific_estimate"    : "Documented individual estimate"         ,
        "municipality_missing" : "Municipality missing from the source"   ,
        "pair_missing"         : "Pair missing from the source"           ,
        "estimate_missing"     : "Road estimate unavailable in the source",
        "proxy_self_pending"   : "Origin proxy matches the destination"   ,
    }

    _table = (
        pd.DataFrame(
            {
                row["scenario"] : row["route_status_counts"]
                for row in result.summary
            }
        )
        .loc        [:, list(scenarios)]
        .fillna     (0  )
        .astype     (int)
        .rename     (index=_labels, columns=scenarios)
        .rename_axis("Route status"                  )
        .reset_index()
    )

    mo.vstack([
        mo.md("## ROUTE STATUS COUNTS"),

        mo.Html(_table.to_html(index=False, border=0)),
    ])


@app.cell(hide_code=True)
def _(mo, pd, result):
    _table = pd.DataFrame(
        result.checks
    ).rename(
        columns={
            "check"  : "Validation",
            "passed" : "Passed"    ,
        }
    )

    mo.vstack([
        mo.md("## VALIDATION"),

        mo.Html(_table.to_html(index=False, border=0)),
    ])


@app.cell(hide_code=True)
def _(mo, result, root):
    _paths = [
        *result.paths.values(),
         result.metadata_path ,
    ]

    _files = "\n".join(f"- `{path.relative_to(root)}`" for path in _paths)

    mo.vstack([
        mo.md("## EXPORTED FILES"),

        mo.md(_files),

        mo.md(
            "Each matrix follows the IBGE code order of its origin and destination sections. "
            "The first line identifies the format version. The second line contains the numbers "
            "of origins, existing providers and candidates. The matrices store whole kilometres, "
            "with NA for unavailable distances. "
            "The metadata records the model rules, distance unit, rounding, origin proxies, "
            "specific route estimate and scenario coverage."
        ),
    ])


if __name__ == "__main__":
    app.run()
