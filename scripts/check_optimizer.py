"""Reproducible independent randomized oracle; run from project root."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from scipy.optimize import linprog
from planner.optimizer import plan_stops, InfeasibleRoute

rng = np.random.default_rng(17)
feasible = infeasible = 0
for _ in range(500):
    n = int(rng.integers(1, 15))
    total = float(rng.integers(100, 2000))
    positions = sorted(rng.uniform(0, total, n))
    prices = rng.uniform(2, 5, n)
    capacity = 500.
    initial = float(rng.uniform(0, capacity))
    A, b = [], []
    for i, point in enumerate([*positions, total]):
        row = np.zeros(n); row[:i] = 1
        A.append(-row); b.append(initial - point)
        if i < n:
            row = row.copy(); row[i] = 1
            A.append(row); b.append(capacity - initial + point)
    result = linprog(prices / 10, A_ub=A, b_ub=b, bounds=(0, None), method='highs')
    try:
        plan = plan_stops(total, positions, prices, capacity, 10, initial)
    except InfeasibleRoute:
        assert result.status == 2, result.message
        infeasible += 1
        continue
    assert result.success and abs(sum(p.cost for p in plan) - result.fun) < 1e-6
    feasible += 1
print(f'500 randomized LP comparisons passed: {feasible} feasible, {infeasible} infeasible')
