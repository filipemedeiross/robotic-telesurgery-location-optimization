"""Exact conditional capacitated p-median with integer, splittable demand"""

from math        import ceil
from dataclasses import dataclass
from time        import perf_counter

import numpy   as np
import highspy as hs

from .ccpmp_format import Instance


TIME_LIMIT = 600
TOLERANCE  = 1e-6


@dataclass(frozen=True)
class Allocation:
    existing : np.ndarray
    stations : np.ndarray
    installed: np.ndarray

    @classmethod
    def observed(cls, data, counts, p=0):
        return cls(
            counts,

             np.zeros_like(    data.distances_candidates_km,  dtype=int),
            (np.arange    (len(data.candidates       )) < p).astype(int),
        )


@dataclass(frozen=True)
class Result:
    allocation: Allocation

    objective_value: int
    best_bound     : int
    mip_gap        : float

    model_build_seconds: float
    solve_seconds      : float
    total_seconds      : float

    status: str


def interstate(origins, destinations):
    return (
        np.array(origins     , dtype="U2")[:, None] !=
        np.array(destinations, dtype="U2")
    )


def validate_solution(
    data    : Instance  ,
    solution: Allocation,

    p        ,
    capacity ,
    limit    ,
    objective,
):
    x = solution.existing
    w = solution.stations
    y = solution.installed

    if (
        x.shape !=      data.distances_existing_km  .shape or
        w.shape !=      data.distances_candidates_km.shape or
        y.shape != (len(data.candidates),)
    ):
        raise ValueError("Allocation dimensions disagree with the instance")

    if any(
        a.dtype.kind not in "iu" or (a < 0).any()
        for a in (x, w, y)
    ):
        raise ValueError("Flows and installations must be nonnegative integers")

    if (y > 1).any() or y.sum() != p:
        raise ValueError("Expected exactly p distinct stations")

    if not np.array_equal(
        x.sum(axis=1) + w.sum(axis=1),
        data.demands                 ,
    ):
        raise ValueError("Unbalanced demand")

    if (
        (x.sum(axis=0) > data.capacities).any() or
        (w.sum(axis=0) > capacity * y   ).any()
    ):
        raise ValueError("Capacity exceeded or flow to a closed station")

    cross = (
        x[interstate(data.origins, data.existing  )].sum() +
        w[interstate(data.origins, data.candidates)].sum()
    )

    if cross > limit:
        raise ValueError("Interstate limit exceeded")

    value = (
        (x * data.distances_existing_km  ).sum() +
        (w * data.distances_candidates_km).sum()
    )

    if abs(value - objective) > TOLERANCE:
        raise ValueError(f"Recomputed distance {value} disagrees with solver objective {objective}")


def _solver():
    solver = hs.Highs()

    solver.setOptionValue("output_flag", False)
    solver.setOptionValue("mip_rel_gap", 0.0  )
    solver.setOptionValue("mip_abs_gap", 0.0  )

    return solver


class _Model:
    """Keep the station columns first, then append priced x and w columns"""

    def __init__(
        self,

        data    ,
        p       ,
        capacity,
        limit   ,
        observed,
    ):
        self.data   =          data
        self.demand = np.array(data.demands)

        self.n, self.m =     data.distances_existing_km.shape
        self.k         = len(data.candidates                 ) if p else 0

        self.distance = np.column_stack(
            (
                data.distances_existing_km              ,
                data.distances_candidates_km[:, :self.k],
            )
        )
        self.cross = interstate(
            data.origins                            ,
            data.existing + data.candidates[:self.k],
        )

        self.columns = np.full(self.distance.shape, -1, dtype=np.int32)

        n = self.n
        m = self.m
        k = self.k

        self.rows = n + m + k + 2
        self.lp   = lp = _solver()

        lp.setOptionValue("presolve"        , "off")
        lp.setOptionValue("solve_relaxation", True )

        lower = np.r_[self.demand, np.full(m + k, -np.inf),              p, -np.inf]
        upper = np.r_[self.demand, data.capacities        , np.zeros(k), p,   limit]

        lp.addRows(self.rows, lower, upper, 0, [], [], [])

        if k:
            rows = np.column_stack(
                (
                    n + m + np.arange(k)     ,
                    np.full(k, self.rows - 2),
                )
            )

            lp.addCols(
                k,
                np.zeros(k),
                np.zeros(k),
                np.ones (k),

                2*k,
                2*np.arange(k),
                rows.ravel ( ),
                np  .tile  ([-capacity, 1.0], k),
            )

            lp.changeColsIntegrality(
                k,

                np.arange(k                ),
                np.ones  (k, dtype=np.uint8),
            )

        self.add_arcs(np.nonzero(observed))

    def add_arcs(self, indices):
        i, j = indices

        count = len(i)
        start = self.lp.getNumCol()

        self.columns[i, j] = start + np.arange(count)

        offsets = np.r_[0, (2 + self.cross[i, j]).cumsum()]

        rows = np.full(
            offsets[-1]  ,
            self.rows - 1,

            dtype=np.int32,
        )

        rows[offsets[:-1]    ] = i
        rows[offsets[:-1] + 1] = self.n + j

        self.lp.addCols(
            count              ,
            self.distance[i, j],

            np.zeros(count),
            np.full (count , np.inf),

            len(rows),
            offsets  ,
            rows     ,
            np.ones(len(rows)),
        )

        self.lp.changeColsIntegrality(count, self.columns[i, j], np.ones(count, dtype=np.uint8))

        w = j >= self.m
        if w.any():
            size = w.sum()

            columns = np.column_stack((j[w] - self.m     , self.columns[i[w], j[w]]))
            values  = np.column_stack((-self.demand[i[w]], np.ones(size)           ))

            self.lp.addRows(
                size,
                np.full (size, -np.inf),
                np.zeros(size         ),

                2*size,
                2*np   .arange(size),
                columns.ravel (    ),
                values .ravel (    ),
            )

    def extract(self, values):
        rounded = np.rint(values)

        if np.max(np.abs(values - rounded)) > TOLERANCE:
            raise ValueError("Nonintegral solver solution")

        active = self.columns >= 0

        flows = np.zeros(
            self.distance.shape, dtype=np.int64
        )
        flows[active] = rounded[self.columns[active]]

        w = np.zeros_like(    self.data.distances_candidates_km, dtype=np.int64)
        y = np.zeros     (len(self.data.candidates            ), dtype=np.int64)

        w[:, :self.k] = flows  [:, self.m:      ]
        y[   :self.k] = rounded[         :self.k]

        return Allocation(flows[:, :self.m], w, y)


def solve(
    data            : Instance  ,
    p               : int       ,
    station_capacity: int       ,
    interstate_limit: int       ,
    observed        : np.ndarray,

    *,

    time_limit: float = TIME_LIMIT,
) -> Result:
    """Branch on openings and price all omitted routes at each relaxation.

    The observed allocation supplies a feasible incumbent even on a timeout.
    No geographic cutoff is imposed. A fractional transportation solution is
    resolved as an integer program, since the interstate row can break integrality.
    """

    start = perf_counter()

    if not 0 <= p <= len(data.candidates) or (p and station_capacity <= 0):
        raise ValueError("Invalid station count or capacity")

    solution = Allocation.observed(data, observed, p)

    best = int(
        (observed * data.distances_existing_km).sum()
    )

    validate_solution(
        data            ,
        solution        ,
        p               ,
        station_capacity,
        interstate_limit,
        best            ,
    )

    model = _Model(
        data            ,
        p               ,
        station_capacity,
        interstate_limit,
        observed        ,
    )

    lp = model.lp
    n  = model.n
    m  = model.m
    k  = model.k

    fixed = np.full(k, -1)
    bound = 0

    built = perf_counter()

    def run(solver):
        remaining = time_limit - (perf_counter() - built)

        if remaining <= 0:
            raise TimeoutError

        solver.setOptionValue(
            "time_limit"                   ,
            solver.getRunTime() + remaining,
        )

        solver.run()

        status = solver.getModelStatus()

        if status == hs.HighsModelStatus.kTimeLimit:
            raise TimeoutError

        if status != hs.HighsModelStatus.kOptimal  :
            raise RuntimeError(solver.modelStatusToString(status))

    def integer_flows():
        mip = _solver()

        mip.passModel(lp.getLp())

        run(mip)

        return (
            np.asarray(mip.getSolution      ().col_value),
                       mip.getObjectiveValue()           ,
        )

    def search():
        nonlocal best, solution, bound

        allowed = fixed == 1 if (fixed == 1).sum() == p else fixed != 0

        while True:
            run(lp)

            result = lp.getSolution()

            dual = np.asarray(result.row_dual)

            reduced  = model.distance - dual[:n      , None] - dual[None, n:n+m+k]
            reduced -= model.cross    * dual[model.rows - 1]

            reduced[model.columns >= 0             ] = np.inf
            reduced[:, m + np.flatnonzero(~allowed)] = np.inf

            worst = np.minimum(0, reduced.min(axis=1))
            lower = ceil      (
                lp.getObjectiveValue() + model.demand @ worst - TOLERANCE
            )

            if (fixed == -1).all():
                bound = max(bound, lower)

            if lower                >= best      :
                return
            if model.demand @ worst >= -TOLERANCE:
                break

            model.add_arcs(
                np.nonzero(
                    (reduced <  0                   ) &
                    (reduced <= 0.7 * worst[:, None])
                )
            )

        values   = np.asarray(result.col_value        )
        fraction = np.abs    (values - np.rint(values))

        objective = lp.getObjectiveValue()

        if fraction.max() > TOLERANCE:
            if allowed.sum() > p:
                priority = (
                         fraction[:k]
                    if   fraction[:k].max() > TOLERANCE
                    else values  [:k]
                )

                j = np.argmax(np.where(fixed < 0, priority, -1))

                del reduced

                for choice in (1, 0):
                    fixed[j] = choice

                    lp.changeColBounds(
                        j     ,
                        choice,
                        choice,
                    )

                    search()

                fixed[j] = -1

                lp.changeColBounds(j, 0, 1)

                return

            values, objective = integer_flows()

            gap   =    min    (best    , round(objective)) - lower
            extra = np.nonzero(reduced <= gap + TOLERANCE)

            if gap > 0 and len(extra[0]):
                model.add_arcs(extra)

                values, objective = integer_flows()

        if objective < best:
            solution = model.extract(values)

            validate_solution(
                data            ,
                solution        ,
                p               ,
                station_capacity,
                interstate_limit,
                objective       ,
            )

            best = round(objective)

    try:
        search()

        bound  = best
        status = "optimal"
    except TimeoutError:
        status = "time_limit_feasible"

    end = perf_counter()
    gap = (best - bound) / best if best else 0.0

    return Result(
        solution,
        best    ,
        bound   ,
        gap     ,

        built - start,
        end - built  ,
        end - start  ,

        status,
    )
