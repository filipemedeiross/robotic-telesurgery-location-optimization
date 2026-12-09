"""Read and write the versioned text format for conditional capacitated p-median instances"""

from __future__ import annotations

import re
import math

from pathlib     import Path
from typing      import TextIO
from numbers     import Integral
from dataclasses import dataclass

import numpy as np

from .utils import staged_path


FORMAT_VERSION    = 1
DISTANCE_UNIT     = "km"
MISSING_DISTANCE  = "NA"
DISTANCE_ROUNDING = "nearest integer kilometre, ties to even"

_IBGE_CODE = re.compile(r"[0-9]{7}")


@dataclass(frozen=True, eq=False)
class Instance:
    """One scenario, with existing and candidate roles indexed independently"""

    origins   : tuple[str, ...]
    demands   : tuple[int, ...]
    existing  : tuple[str, ...]
    capacities: tuple[int, ...]
    candidates: tuple[str, ...]

    distances_existing_km  : np.ndarray
    distances_candidates_km: np.ndarray

    @property
    def complete(self) -> bool:
        return bool(
            np.isfinite(self.distances_existing_km  ).all() and
            np.isfinite(self.distances_candidates_km).all()
        )

    @property
    def distances_existing_rounded_km(self) -> np.ndarray:
        """Integer kilometres, with missing entries masked in an incomplete instance"""

        return _round_distances(self.distances_existing_km)

    @property
    def distances_candidates_rounded_km(self) -> np.ndarray:
        """Integer kilometres, with missing entries masked in an incomplete instance"""

        return _round_distances(self.distances_candidates_km)


def _round_distances(matrix: np.ndarray) -> np.ndarray:
    missing   = np.isnan(matrix   )
    distances = np.where(missing  , -1.0, matrix   )
    rounded   = np.rint (distances).astype(np.int64)

    return np.ma.array(rounded, mask=missing) if missing.any() else rounded


def validate_instance(instance: Instance, *, allow_incomplete: bool = False) -> None:
    """Check the dimensions, codes, quantities and distances of one instance"""

    for label, codes in (
        ("ORIGINS"   , instance.origins   ),
        ("EXISTING"  , instance.existing  ),
        ("CANDIDATES", instance.candidates),
    ):
        if any(not isinstance(code, str) or not _IBGE_CODE.fullmatch(code) for code in codes):
            raise ValueError(f"{label} must contain seven-digit IBGE codes")

        if len(set(codes)) != len(codes) or tuple(sorted(codes)) != tuple(codes):
            raise ValueError(f"{label} must contain unique codes sorted in ascending order")

    for label, codes, values in (
        ("ORIGINS demand"   , instance.origins , instance.demands   ),
        ("EXISTING capacity", instance.existing, instance.capacities),
    ):
        if len(codes) != len(values) or any(
                isinstance(value, bool    ) or
            not isinstance(value, Integral) or
                value < 0
            for value in values
        ):
            raise ValueError(f"{label} must contain one nonnegative integer per code")

    for label, destinations, matrix in (
        ("DISTANCES_EXISTING"  , instance.existing  , instance.distances_existing_km  ),
        ("DISTANCES_CANDIDATES", instance.candidates, instance.distances_candidates_km),
    ):
        shape = (len(instance.origins), len(destinations))

        if matrix.shape != shape:
            raise ValueError(f"{label} has shape {matrix.shape}, expected {shape}")

        if matrix.dtype.kind not in "fiu" or not np.can_cast(matrix.dtype, np.float64):
            raise ValueError(f"{label} must contain real numbers compatible with float64")

        if np.isinf(matrix).any() or (matrix < 0).any() or (matrix >= float(2**63)).any():
            raise ValueError(f"{label} must contain finite, nonnegative distances within int64 range")

        if matrix.dtype.kind in "iu" and (matrix > 2**53).any():
            raise ValueError(f"{label} contains integer inputs too large for an exact float64 round trip")

        if not allow_incomplete and np.isnan(matrix).any():
            raise ValueError(f"{label} contains missing routes; use allow_incomplete=True to inspect")


def write_instance(path: Path | str, instance: Instance, *, allow_incomplete: bool = False) -> None:
    """Write an instance atomically in a canonical and deterministic representation"""

    validate_instance(instance, allow_incomplete=allow_incomplete)

    with staged_path(path) as temporary:
        with temporary.open("w", encoding="ascii", newline="\n") as stream:
            stream.write(
                f"CCPMP {FORMAT_VERSION}\n"
                f"{len(instance.origins)} {len(instance.existing)} {len(instance.candidates)}\n"
                "ORIGINS\n"
            )
            stream.writelines(f"{code} {value}\n" for code, value in zip(instance.origins, instance.demands))

            stream.write     ("EXISTING\n")
            stream.writelines(f"{code} {value}\n" for code, value in zip(instance.existing, instance.capacities))

            stream.write     ("CANDIDATES\n")
            stream.writelines(f"{code}\n" for code in instance.candidates)

            stream.write ("DISTANCES_EXISTING\n")
            _write_matrix(stream, instance.origins, instance.distances_existing_km)

            stream.write ("DISTANCES_CANDIDATES\n")
            _write_matrix(stream, instance.origins, instance.distances_candidates_km)

        temporary.replace(path)


def _write_matrix(stream: TextIO, origins: tuple[str, ...], matrix: np.ndarray) -> None:
    rounded = _round_distances(matrix)

    for code, exact_row, rounded_row in zip(origins, matrix, rounded):
        cells = [code]

        for exact, integer in zip(exact_row, rounded_row):
            distance = float(exact)

            cells.append(
                MISSING_DISTANCE
                if   math.isnan(distance)
                else f"{distance!r}|{integer}"
            )

        stream.write(" ".join(cells) + "\n")


def _read_fields(stream: TextIO, label: str, count: int) -> list[str]:
    fields = stream.readline().split()

    if len(fields) != count:
        raise ValueError(f"Expected {count} fields in {label}, found {len(fields)}")

    return fields


def _expect_line(stream: TextIO, expected: str) -> None:
    if stream.readline().rstrip("\r\n") != expected:
        raise ValueError(f"Expected {expected!r}")


def _read_quantities(stream: TextIO, label: str, count: int) -> tuple[tuple[str, ...], tuple[int, ...]]:
    _expect_line(stream, label)

    records = [
        _read_fields(stream, label, 2)
        for _ in range(count)
    ]

    return (
        tuple(    code   for code, _     in records),
        tuple(int(value) for _   , value in records),
    )


def _read_matrix(stream: TextIO, label: str, origins: tuple[str, ...], columns: int) -> np.ndarray:
    _expect_line(stream, label)

    matrix = np.empty((len(origins), columns), dtype=np.float64)

    for code, row in zip(origins, matrix):
        row_code, *cells = _read_fields(stream, label, columns + 1)

        if row_code != code:
            raise ValueError(f"Expected origin {code} in {label}, found {row_code}")

        for index, cell in enumerate(cells):
            if cell == MISSING_DISTANCE:
                row[index] = np.nan
                continue

            try:
                exact, integer = cell.split("|")

                distance = float(exact)
                if distance < 0 or int(integer) != round(distance):
                    raise ValueError

            except (ValueError, OverflowError) as error:
                raise ValueError(f"Invalid distance {cell!r} in {label}, origin {code}, column {index + 1}") from error

            row[index] = distance

    return matrix


def read_instance(path: Path | str, *, allow_incomplete: bool = False) -> Instance:
    """Read version 1 and validate the serialized integer distances"""

    with Path(path).open(encoding="ascii") as stream:
        identifier, version = _read_fields(stream, "format identifier and version", 2)

        if identifier != "CCPMP" or version not in {"1", str(FORMAT_VERSION)}:
            raise ValueError("Expected CCPMP format version 1 or 2")

        coverage = None
        if version == "1":
            _expect_line(stream, f"DISTANCE_UNIT {DISTANCE_UNIT}")

            label, coverage = _read_fields(stream, "COVERAGE", 2)

            if label != "COVERAGE" or coverage not in {"complete", "incomplete"}:
                raise ValueError("Expected a complete or incomplete COVERAGE declaration")

            label, *counts = _read_fields(stream, "COUNTS", 4)

            if label != "COUNTS":
                raise ValueError("Expected COUNTS declaration")
        else:
            counts = _read_fields(stream, "origin, existing and candidate counts", 3)

        num_origins, num_existing, num_candidates = map(int, counts)

        if min(num_origins, num_existing, num_candidates) < 0:
            raise ValueError("Expected nonnegative origin, existing and candidate counts")

        origins , demands    = _read_quantities(stream, "ORIGINS" , num_origins )
        existing, capacities = _read_quantities(stream, "EXISTING", num_existing)

        _expect_line(stream, "CANDIDATES")

        candidates = tuple(
            _read_fields(stream, "CANDIDATES", 1)[0]
            for _ in range(num_candidates)
        )

        instance = Instance(
            origins   ,
            demands   ,
            existing  ,
            capacities,
            candidates,

            _read_matrix(stream, "DISTANCES_EXISTING"  , origins, num_existing  ),
            _read_matrix(stream, "DISTANCES_CANDIDATES", origins, num_candidates),
        )

        if stream.read(1):
            raise ValueError("Unexpected content after DISTANCES_CANDIDATES")

    validate_instance(instance, allow_incomplete=allow_incomplete)

    if coverage is not None and instance.complete != (coverage == "complete"):
        raise ValueError("COVERAGE declaration does not agree with the distance matrices")

    return instance
