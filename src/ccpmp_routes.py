"""Extend the observed OD matrix using the same May 2024 routing source"""

from pathlib        import Path
from urllib.request import urlopen
from dataclasses    import dataclass
from shutil         import copyfileobj
from hashlib        import file_digest, sha256

import duckdb
import pandas as pd

from src.utils import staged_path


SOURCE_URL      = "https://zenodo.org/records/11400243"
SOURCE_DOWNLOAD = f"{SOURCE_URL}/files/dist_brasil.parquet?download=1"

SOURCE_MD5     = "dfd2d64bc045d0d0bb57d698dbec7ae1"
POLICY_VERSION = "saldanha_2024_proxies_v1"

PROXIES = {
    "1504752": "1506807",
    "1304203": "1300029",
    "1300300": "1301100",
    "4220000": "4207007",
}

SPECIFIC_ROUTE = {
    "origin_code"      : "1504752",
    "destination_code" : "1506807",
    "distance_km"      : 33.3 ,
    "travel_time_min"  : 30.0 ,
    "mode"             : "car",

    "accessed_on" : "2026-10-22",
    "source"      : "https://www.rome2rio.com/s/Moju%C3%AD-dos-Campos/Santar%C3%A9m",
}

KEYS   = ["origin_code", "destination_code"]
FIELDS = ["distance_km", "route_status"    ]


@dataclass(frozen=True)
class RouteMatrix:
    distances_km: pd.DataFrame
    statuses    : pd.DataFrame
    provenance  : dict


def _check_source(path):
    with path.open("rb") as stream:
        digest = file_digest(stream, "md5").hexdigest()

    if digest != SOURCE_MD5:
        raise ValueError(f"Saldanha Parquet checksum mismatch in {path}: {digest}")


def _source_path(root, source_path):
    if source_path is not None:
        path = Path(source_path)

        _check_source(path)

        return path

    path = root / ".cache/saldanha/dist_brasil.parquet"

    if path.is_file():
        _check_source(path)
    else:
        with staged_path(path) as temporary:
            with (
                urlopen(SOURCE_DOWNLOAD, timeout=120) as response,
                temporary.open("wb")                  as stream  ,
            ):
                copyfileobj(response, stream)

            _check_source(temporary)

            temporary.replace(path)

    return path


def _query_routes(connection, requests):
    connection.register("requests", requests)

    return connection.sql("""
        WITH pairs AS (
            SELECT *, CAST(origin_code AS DOUBLE) AS o, CAST(destination_code AS DOUBLE) AS d
            FROM requests
        )
        SELECT origin_code, destination_code,
            CASE WHEN o = d THEN 0.0
                 WHEN route.dist > 0 AND isfinite(route.dist) THEN route.dist / 1000.0
            END AS distance_km,
            CASE WHEN o = d THEN 'intramunicipal'
                 WHEN origin.code IS NULL OR destination.code IS NULL THEN 'municipality_missing'
                 WHEN route.orig IS NULL THEN 'pair_missing'
                 WHEN route.dist > 0 AND isfinite(route.dist) THEN 'ok'
                 ELSE 'estimate_missing'
            END AS route_status
        FROM pairs
        LEFT JOIN municipalities AS origin ON origin.code = o
        LEFT JOIN municipalities AS destination ON destination.code = d
        LEFT JOIN saldanha AS route ON route.orig = least(o, d) AND route.dest = greatest(o, d)
    """).df().set_index(KEYS, verify_integrity=True)


def _download_or_query(root, source_path, missing, cache):
    with duckdb.connect() as connection:
        connection.read_parquet(str(_source_path(root, source_path))).create_view("saldanha")

        connection.sql("""
            CREATE TEMP TABLE municipalities AS
                SELECT orig AS code FROM saldanha UNION SELECT dest AS code FROM saldanha
        """)

        routes = _query_routes(connection, missing.to_frame(index=False))
        if len(routes) != len(missing):
            raise ValueError("Saldanha query returned an unexpected number of routes")

        pending = routes .loc[routes ["distance_km"].isna(       )      ].reset_index()
        pending = pending.loc[pending["origin_code"].isin(PROXIES), KEYS]

        proxy_pairs = pending.assign(origin_code=pending["origin_code"].map(PROXIES))

        if not proxy_pairs.empty:
            proxy_routes = _query_routes(connection, proxy_pairs.drop_duplicates())

            proxy_routes = proxy_routes.reindex(pd.MultiIndex.from_frame(proxy_pairs))

            proxy_routes.index = pd.MultiIndex.from_frame(pending)

            usable = proxy_routes.loc[
                proxy_routes["route_status"].eq("ok"), "distance_km"
            ]

            routes.loc[usable.index, "distance_km" ] = usable
            routes.loc[usable.index, "route_status"] = "proxy_imputed"

            proxy_diagonal = proxy_routes.index[proxy_routes["route_status"].eq("intramunicipal")]

            routes.loc[proxy_diagonal, "route_status"] = "proxy_self_pending"

        specific = tuple(SPECIFIC_ROUTE[key] for key in KEYS)
        if specific in routes.index and pd.isna(routes.at[specific, "distance_km"]):
            routes.loc[specific, FIELDS] = [SPECIFIC_ROUTE["distance_km"], "specific_estimate"]

        with staged_path(cache) as temporary:
            connection.from_df(routes.reset_index()).write_parquet(str(temporary))
            temporary .replace(cache)

    return routes


def extend_routes(observed, origins, destinations, root, source_path=None):
    """Build the common matrix, leaving unavailable routes as NaN with a reason"""

    root = Path(root)

    observed = observed.set_index(KEYS, verify_integrity=True)[FIELDS]

    pairs = pd.MultiIndex.from_product([origins, destinations], names=KEYS)
    if not observed.index.isin(pairs).all():
        raise ValueError("Observed OD contains pairs outside the reference network")

    missing = pairs.difference(observed.index, sort=False)
    routes  = observed

    if len(missing):
        digest = sha256(f"{SOURCE_MD5}:{POLICY_VERSION}:1".encode())

        digest.update(pd.util.hash_pandas_object(missing, index=False).to_numpy().tobytes())

        cache = root / ".cache/ccpmp" / f"saldanha_{digest.hexdigest()}.parquet"
        if cache.is_file():
            if source_path is not None:
                _check_source(Path(source_path))

            with duckdb.connect() as connection:
                additional = (
                    connection
                    .read_parquet(str(cache))
                    .df          ()
                    .set_index   (KEYS, verify_integrity=True)
                )

            if len(additional) != len(missing) or not additional.index.isin(missing).all():
                raise ValueError(f"Cached Saldanha routes do not match the required pairs: {cache}")
        else:
            additional = _download_or_query(root, source_path, missing, cache)

        routes = pd.concat([observed, additional])

    matrices   = [
        routes[field].unstack().reindex(index=origins, columns=destinations)
        for field in FIELDS
    ]

    provenance = {
        "source"      : SOURCE_URL,
        "dataset"     : "Saldanha, Road distances and trip duration matrix for Brazilian municipalities, v1",
        "methodology" : "https://rfsaldanha.github.io/data-projects/brazil_road_distances.html"             ,

        "license"          : "CC BY 4.0"   ,
        "network"          : "OSRM 2024-05",
        "reference_points" : "Municipal seats from IBGE (2010), distributed by geobr.",

        "parquet_download" : SOURCE_DOWNLOAD,
        "parquet_md5"      : SOURCE_MD5     ,
        "policy"           : POLICY_VERSION ,

        "observed_od"   : "Retained as supplied, including its route statuses and unrounded kilometers.",
        "direct_routes" : (
            "Distance of the fastest route from the OSRM Table service (car profile), "
            "using symmetric source pairs and converting meters to kilometers. "
            "The road network may be disconnected for some pairs."
        ),

        "proxies"           : dict(PROXIES       ),
        "proxy_scope"       : "Unavailable original estimates, with origin substitution only.",
        "specific_estimate" : dict(SPECIFIC_ROUTE),

        "statuses": {
            "ok"                   : "Road estimate from the Saldanha matrix."                                    ,
            "intramunicipal"       : "Original origin and destination codes coincide."                            ,
            "proxy_imputed"        : "Road estimate from the documented origin proxy to the original destination.",
            "specific_estimate"    : "Documented source for an individual route."                                 ,
            "municipality_missing" : "An endpoint is absent from the Saldanha matrix."                            ,
            "pair_missing"         : "Both endpoints are present but their pair is absent."                       ,
            "estimate_missing"     : "Pair exists without a positive finite road distance."                       ,
            "proxy_self_pending"   : "Origin proxy matches the destination, so the route remains unavailable."    ,
        },
    }

    return RouteMatrix(*matrices, provenance)
