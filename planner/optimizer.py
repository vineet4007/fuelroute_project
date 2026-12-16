"""Continuous-fuel greedy optimizer for a fixed ordered path (not global detour optimization)."""
from dataclasses import dataclass
from math import isfinite

class InfeasibleRoute(Exception):
    pass

@dataclass
class Purchase:
    idx: int
    miles_from_start: float
    gallons: float
    price: float

    @property
    def cost(self):
        return self.gallons * self.price


def plan_stops(total_miles, positions, prices, range_miles=500.0, mpg=10.0, start_fuel_miles=None):
    """O(n) time/space after sorting; start fuel is sunk cost, no purchases at origin unless a station exists there."""
    pos = [0.0, *map(float, positions), float(total_miles)]
    pri = [float('inf'), *map(float, prices), 0.0]
    fuel = range_miles if start_fuel_miles is None else float(start_fuel_miles)
    if len(pos) != len(pri) or not all(isfinite(x) for x in pos) or any(b < a for a,b in zip(pos,pos[1:])) or not all(isfinite(x) and x > 0 for x in pri[1:-1]) or not (0 <= fuel <= range_miles) or not (isfinite(mpg) and mpg > 0 and isfinite(range_miles) and range_miles > 0):
        raise ValueError('Invalid fuel optimization inputs')
    if total_miles <= fuel:
        return []
    if pos[1] > fuel + 1e-8:
        raise InfeasibleRoute('First station is beyond initial fuel range.')
    # Nearest strictly cheaper station, including destination, using monotonic stack.
    cheaper = [None] * len(pos)
    stack = []
    for i in range(len(pos)-1, 0, -1):
        while stack and pri[stack[-1]] >= pri[i]:
            stack.pop()
        cheaper[i] = stack[-1] if stack else None
        stack.append(i)
    fuel -= pos[1]
    purchases = []
    for i in range(1, len(pos)-1):
        j = cheaper[i]
        target = min(range_miles, total_miles-pos[i])
        if j is not None and pos[j]-pos[i] <= range_miles:
            target = pos[j]-pos[i]
        buy = max(0.0, target-fuel)
        if buy > 1e-8:
            purchases.append(Purchase(i-1,pos[i],buy/mpg,pri[i]))
        fuel += buy - (pos[i+1]-pos[i])
        if fuel < -1e-7:
            raise InfeasibleRoute(f'No reachable station or destination after mile {pos[i]:.1f}.')
        fuel = max(0.0, fuel)
    return purchases
