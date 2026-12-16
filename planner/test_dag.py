import itertools
import math
import random
import unittest

from .dag import select_stations
from .optimizer import InfeasibleRoute


def exhaustive(total, candidates, capacity, mpg, initial, bins):
    """Independent subset enumeration + explicit fuel-purchase enumeration."""
    step=capacity/bins
    best=math.inf
    for count in range(len(candidates)+1):
        for seq in itertools.combinations(candidates,count):
            nodes=[(0,0,0,-1),*seq,(total,0,0,-1)]
            costs={math.floor(initial/step+1e-10):0.}
            for i,(a,price,off,_) in enumerate(nodes[:-1]):
                b,_,off2,_=nodes[i+1]
                need=math.ceil((b-a+1.5*(off+off2))/step-1e-10)
                nxt={}
                for fuel,cost in costs.items():
                    for dep in range(fuel,(bins if i else fuel)+1):
                        if dep>=need:
                            rem=dep-need
                            nxt[rem]=min(nxt.get(rem,math.inf),cost+(dep-fuel)*step/mpg*price)
                costs=nxt
            best=min(best,min(costs.values(),default=math.inf))
    return best


class DagTests(unittest.TestCase):
    def test_skips_cheap_but_expensive_detour(self):
        candidates=[(250,3.,0.,0),(300,2.99,10.,1)]
        result=select_stations(700,candidates,500,10,500)
        self.assertEqual(result.indices,(0,))
        self.assertAlmostEqual(result.estimated_purchase_cost,60)

    def test_infeasible(self):
        with self.assertRaises(InfeasibleRoute):
            select_stations(1200,[(100,3,0,0)],500,10,500)

    def test_short(self):
        self.assertEqual(select_stations(100,[],500,10,500).indices,())

    def test_random_exhaustive(self):
        rng=random.Random(32)
        feasible=0
        for _ in range(200):
            total=rng.randint(10,35)*10
            pos=sorted(rng.sample(range(0,total,10),min(5,total//10)))
            c=[(p,rng.randint(20,50)/10,rng.choice([0,2,5]),i) for i,p in enumerate(pos)]
            initial=rng.choice([50,100]); expected=exhaustive(total,c,100,10,initial,10)
            if math.isinf(expected):
                with self.assertRaises(InfeasibleRoute): select_stations(total,c,100,10,initial,bins=10)
            else:
                result=select_stations(total,c,100,10,initial,bins=10)
                self.assertAlmostEqual(result.estimated_purchase_cost,expected,places=6)
                selected=[c[i] for i in result.indices]
                self.assertAlmostEqual(exhaustive(total,selected,100,10,initial,10),expected,places=6)
                feasible+=1
        self.assertGreater(feasible,0)
