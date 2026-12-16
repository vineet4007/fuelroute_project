"""Forward-only fuel-state DAG on estimated out-and-back station detours.

Fuel is discretized conservatively in miles of range. Road legs are rounded
up, starting fuel down. Final purchases are recomputed continuously.
"""
from dataclasses import dataclass
from math import ceil, floor, isfinite

import numpy as np

from .optimizer import InfeasibleRoute


@dataclass(frozen=True)
class DagResult:
    indices: tuple[int, ...]
    estimated_purchase_cost: float
    grid_miles: float


def select_stations(total, candidates, capacity, mpg, initial, *, bins=200):
    """Candidates: (route mile, price/gallon, one-way offset miles, row id).

    Nodes are stations ordered by route progress, plus origin/destination.
    State is arrival fuel. At each station a prefix minimum evaluates every
    possible purchase quantity, then forward edges consume rounded-up fuel.
    O(E*K + N*K) time and O(N*K) space; K is the number of fuel bins.
    """
    if not all(isfinite(x) for x in (total, capacity, mpg, initial)) or not (total >= 0 and capacity > 0 and mpg > 0 and 0 <= initial <= capacity and bins >= 1):
        raise ValueError('Invalid DAG parameters')
    if total <= initial:
        return DagResult((), 0., capacity/bins)
    if any(not (0 <= p <= total and price > 0 and off >= 0 and all(isfinite(x) for x in (p,price,off))) for p,price,off,_ in candidates):
        raise ValueError('Invalid DAG candidate')
    if any(a[0] > b[0] for a,b in zip(candidates,candidates[1:])):
        raise ValueError('Candidates must be sorted')
    K = bins
    step = capacity/K
    nodes = [(0., 0., 0., -1), *candidates, (total, 0., 0., -1)]
    n = len(nodes)
    costs = np.full((n,K+1), np.inf)
    prev_node = np.full((n,K+1), -1, dtype=np.int32)
    prev_fuel = np.full((n,K+1), -1, dtype=np.int32)
    grid = np.arange(K+1)
    start = min(K, floor(initial/step + 1e-10))
    costs[0,start] = 0.
    # Tiny tie-break favours fewer waypoints without materially affecting USD.
    tie = 1e-9
    for i,(pos,price,off,_) in enumerate(nodes[:-1]):
        row = costs[i]
        if not np.isfinite(row).any():
            continue
        if i == 0:
            depart = row
            arrival = grid
        else:
            unit = price*step/mpg
            adjusted = row-grid*unit
            prefix = np.minimum.accumulate(adjusted)
            # On ties prefer using more existing fuel (less purchase).
            arrival = np.maximum.accumulate(np.where(adjusted <= prefix, grid, 0))
            depart = prefix + grid*unit
        for j in range(i+1,n):
            dest,_,other_off,_ = nodes[j]
            if dest-pos > capacity+1e-9:
                break
            leg = dest-pos + 1.5*(off+other_off)
            used = max(0, ceil(leg/step-1e-10))
            if used > K:
                continue
            values = depart[used:] + (tie if j < n-1 else 0.)
            target = costs[j,:K+1-used]
            mask = values < target
            target[mask] = values[mask]
            prev_node[j,:K+1-used][mask] = i
            prev_fuel[j,:K+1-used][mask] = arrival[used:][mask]
    f = int(np.argmin(costs[-1]))
    if not np.isfinite(costs[-1,f]):
        raise InfeasibleRoute('No feasible path on the conservative fuel grid.')
    cost = float(costs[-1,f]); chosen=[]; j=n-1
    while j:
        i = int(prev_node[j,f]); f = int(prev_fuel[j,f])
        if i < 0 or f < 0:
            raise RuntimeError('Broken DAG predecessor')
        if i:
            chosen.append(i-1)
        j=i
    chosen.reverse()
    return DagResult(tuple(chosen), cost-tie*len(chosen), step)
