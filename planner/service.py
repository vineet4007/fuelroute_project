from time import perf_counter
import numpy as np
from django.conf import settings
from scipy.spatial import cKDTree
from .geo import miles_to_chord, resample, to_xyz, scale_route_progress
from .optimizer import plan_stops, InfeasibleRoute
from .dag import select_stations
from .stations import get_index
from .routing import RoutingError, verify_many


def estimated_legs(total, selected):
    legs=[]; prev=0.; outbound=0.
    for pos,price,off,ci in selected:
        inbound=1.5*off
        legs.append(pos-prev+outbound+inbound)
        prev=pos; outbound=inbound
    legs.append(total-prev+outbound)
    return legs


def evaluate_legs(legs, selected, R, mpg, initial, avg):
    total=sum(legs)
    positions=np.cumsum(legs)[:-1].tolist()
    purchases=plan_stops(total,positions,[x[1] for x in selected],R,mpg,initial)
    cost=sum(p.cost for p in purchases)
    bought=sum(p.gallons for p in purchases)
    initial_cost=min(initial/mpg,max(0.,total/mpg-bought))*avg
    return cost+initial_cost,positions,purchases


def build_plan(route_coords, osrm_miles, range_miles=None, mpg=None, corridor_miles=None, start_fuel_pct=100.0,
               start_price=None, verify=None, compare_verified=False):
    started = perf_counter()
    R = range_miles or settings.VEHICLE_RANGE_MILES
    mpg = mpg or settings.VEHICLE_MPG
    corridor = corridor_miles or settings.CORRIDOR_MILES
    idx = get_index()
    arr = np.asarray(route_coords)
    lats,lons,cum = resample(arr[:,0],arr[:,1],step_miles=0.5)
    base_total = float(osrm_miles)
    cum = scale_route_progress(cum, base_total)
    initial = R*start_fuel_pct/100
    avg=idx.avg_price if start_price is None else start_price
    if base_total > initial and not len(idx.rows):
        raise InfeasibleRoute('No imported stations. Run import_stations first.')
    candidates = []
    if len(idx.rows) and base_total > initial:
        tree = cKDTree(to_xyz(lats,lons))
        chord, nearest = tree.query(idx.xyz,distance_upper_bound=miles_to_chord(corridor))
        for ci in np.flatnonzero(np.isfinite(chord)):
            off = float(2*3958.7613*np.arcsin(chord[ci]/2))
            candidates.append((float(cum[nearest[ci]]),float(idx.price[ci]),off,int(ci)))
        candidates.sort()
    candidate_ms = (perf_counter()-started)*1000
    phase = perf_counter()
    options=[]; diagnostics={'candidate_count':len(candidates),'fuel_grid_miles':None,'estimated_costs_usd':{},'verified_costs_usd':{}}
    def add_option(name, selected):
        # Deduplicate routes; estimated score uses continuous fuel on the same path.
        try:
            score,_,_=evaluate_legs(estimated_legs(base_total,selected),selected,R,mpg,initial,avg)
        except InfeasibleRoute:
            score=float('inf')
        diagnostics['estimated_costs_usd'][name]=round(score,2) if np.isfinite(score) else None
        if not any(selected==o[2] for o in options):
            options.append((score,name,selected))
    if base_total <= initial:
        add_option('no_stops',[])
    else:
        try:
            dag=select_stations(base_total,candidates,R,mpg,initial)
            diagnostics['fuel_grid_miles']=dag.grid_miles
            add_option('dag',[candidates[i] for i in dag.indices])
        except InfeasibleRoute:
            diagnostics['dag_status']='conservative_grid_infeasible'
        # Preserve the prior greedy selector as a comparable fallback.
        for margin in (min(R*0.15,3*corridor),0):
            try:
                p=plan_stops(base_total,[x[0] for x in candidates],[x[1] for x in candidates],R-margin,mpg,min(initial,R-margin))
                add_option('greedy_baseline',[candidates[x.idx] for x in p])
                break
            except InfeasibleRoute:
                continue
    if not options:
        raise InfeasibleRoute('No feasible candidate sequence found; station coverage may be incomplete.')
    options.sort(key=lambda o:(o[0],len(o[2]),o[1]))
    selection_ms = (perf_counter()-phase)*1000
    phase = perf_counter()
    evaluated=[]; errors=[]
    # At most two verification attempts (base route + two = three calls).
    # The caller only enables the second attempt if its external budget permits.
    chosen = options[:2 if compare_verified and verify else 1]
    paths = [[(idx.rows[x[3]][6],idx.rows[x[3]][7]) for x in selected]
             for _,_,selected in chosen if selected and verify is not None]
    network_started = perf_counter()
    results = iter(verify_many(verify, paths)) if paths else iter(())
    network_ms = (perf_counter()-network_started)*1000
    for score,name,selected in chosen:
        if selected and verify is not None:
            try:
                result = next(results)
                if isinstance(result, RoutingError):
                    raise result
                coords,total,legs=result
                if len(legs)!=len(selected)+1 or not np.isfinite([total,*legs]).all() or any(x<0 for x in legs) or abs(sum(legs)-total)>0.05:
                    raise RoutingError('Inconsistent route leg distances.')
                verification='road_distances_to_selected_waypoints'
            except RoutingError as e:
                errors.append(e); continue
        else:
            coords=route_coords; legs=estimated_legs(base_total,selected)
            verification='estimated_detours_not_road_verified' if selected else 'base_route_no_stops'
        try:
            actual,positions,purchases=evaluate_legs(legs,selected,R,mpg,initial,avg)
        except InfeasibleRoute as e:
            errors.append(e); continue
        if verification!='estimated_detours_not_road_verified':
            diagnostics['verified_costs_usd'][name]=round(actual,2)
        evaluated.append((actual,len(selected),name,selected,coords,legs,verification,positions,purchases))
    if not evaluated:
        raise errors[0] if errors else InfeasibleRoute('No feasible evaluated route.')
    _,_,name,selected,coords,legs,verification,positions,purchases=min(evaluated,key=lambda x:x[:3])
    diagnostics['selected_algorithm']=name
    diagnostics['comparison_complete'] = len(evaluated) == len(options)
    diagnostics['distinct_candidate_paths'] = len(options)
    diagnostics['original_phase_ms']={'candidate_search':round(candidate_ms,2),'selection':round(selection_ms,2),'verification_and_evaluation':round((perf_counter()-phase)*1000,2),'verification_fetch_ms':round(network_ms,2),'evaluation_ms':round((perf_counter()-phase)*1000-network_ms,2)}
    total=sum(legs)
    if coords is not route_coords:
        arr=np.asarray(coords)
        lats,lons,_=resample(arr[:,0],arr[:,1],step_miles=0.5)
    by_index={p.idx:p for p in purchases}
    fuel=initial/mpg; previous=0.; stops=[]; bought=0.; cost=0.; waypoints=[]
    for i,(position,item) in enumerate(zip(positions,selected)):
        fuel-=(position-previous)/mpg
        if fuel < -1e-7: raise InfeasibleRoute('Selected waypoint is not reachable with remaining fuel.')
        p=by_index.get(i); ci=item[3]
        sid,name,address,city,state,price,la,lo,accuracy=idx.rows[ci]
        arrival=max(0.,fuel); gallons=p.gallons if p else 0.; fuel=arrival+gallons
        if fuel > R/mpg+1e-7: raise InfeasibleRoute('Tank capacity exceeded.')
        st={'station_id':sid,'name':name,'address':address,'city':city,'state':state,'latitude':la,'longitude':lo,
            'coordinate_accuracy':accuracy,'price_per_gallon':float(price),'miles_from_start':round(position,2),
            'miles_off_route':round(item[2],2),'gallons_purchased':round(gallons,3),'cost':round(gallons*float(price),2),
            'arrival_gallons':round(arrival,3),'departure_gallons':round(fuel,3)}
        waypoints.append(st)
        if p: stops.append(st); bought+=gallons; cost+=p.cost
        previous=position
    fuel-=(total-previous)/mpg
    if fuel < -1e-7: raise InfeasibleRoute('Destination is not reachable with remaining fuel.')
    initial_used=min(initial/mpg,max(0.,total/mpg-bought)); initial_cost=initial_used*avg
    return {'lats':lats,'lons':lons,'total_miles':total,'osrm_miles':base_total,'stops':stops,'waypoints':waypoints,
        'summary':{'distance_miles':round(total,2),'base_route_miles':round(base_total,2),'detour_distance_miles':round(total-base_total,2),'fuel_stops':len(stops),
        'total_gallons':round(total/mpg,3),'total_fuel_cost_usd':round(cost+initial_cost,2),
        'cost_of_fuel_bought_en_route_usd':round(cost,2),'cost_of_starting_tank_usd':round(initial_cost,2),
        'remaining_gallons':round(max(0.,fuel),3),'route_verification':verification,'optimization':diagnostics,
        'assumptions':{'range_miles':R,'mpg':mpg,'corridor_miles':corridor,'start_tank_percent':start_fuel_pct,
        'starting_tank_priced_at_usd_per_gal':round(avg,3),'note':'City/ZIP centroid coordinates are approximate. DAG uses rounded fuel states and estimated detours; final greedy purchases are optimal for the chosen fixed path, not globally optimal across roads.'}}}
