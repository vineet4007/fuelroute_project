# Engineering decisions and trade-offs

**Project:** FuelRoute · **Scope:** Final assessment implementation

This document explains the design choices in the submitted code, the alternatives considered, and the evidence used to evaluate them. It separates guarantees under the mathematical model from limitations of real-world routing and data.

## 1. Decision summary

| Decision | Rationale | Accepted trade-off |
|---|---|---|
| Modular Django monolith + SQLite | Reproducible local setup and low operational overhead | Not designed for distributed writes or multi-worker cache coherence |
| Offline geocoding + OSRM | No account or API key; US long-distance routing | Approximate offline coordinates; public service dependency |
| Spatial candidate filtering | Avoid exhaustive route-point/station comparisons | Search corridor and sampling can exclude useful stations |
| Fuel-state DAG + continuous Greedy | Model detours while optimizing purchases efficiently | Discretized and corridor-limited search, not global optimum |
| Verify distinct candidates | Recompute costs using road-leg distances | Up to three external calls rather than always two |
| Process-local caching and lock striping | Avoid redundant work without Redis infrastructure | TTL staleness, per-process isolation and lock collisions |
| Compact routing payloads | Reduce dominant network/decoding costs | Simplified map geometry is not turn-by-turn navigation |
| Bounded I/O concurrency | Permit independent verification on suitable backends | Public service remains sequential and rate-limited |

## 2. Architecture and separation of concerns

A modular monolith is appropriate for a read-heavy assessment with one dataset and a single request workflow. Microservices, a message queue, Redis and a separate worker deployment would add failure modes and evaluator setup without solving the measured bottleneck. The request is synchronous because the caller needs its result immediately; optional verification concurrency is internal to that request.

The DRF view validates input and manages the response lifecycle. `service.py` coordinates the planning steps. `dag.py` and `optimizer.py` are independent of HTTP and database queries; their numerical behavior can be tested directly. `routing.py` owns external routing, geometry decoding, cache and call accounting. `geocode.py` handles endpoint resolution. `stations.py` materializes station data for reuse. The management command performs ingestion outside the request path. The Leaflet template consumes the same GeoJSON that the API returns, avoiding a second implementation of planning logic.

The application uses Django ORM and migrations, explicit request serializers and typed domain exceptions. The routing boundary returns a small normalized contract (coordinates, total miles, leg miles). This limits coupling to OSRM, although a fully pluggable provider interface was not implemented because no alternative provider was needed.

## 3. Data ingestion and geographic accuracy

The supplied CSV is the price authority. The importer groups observations by OPIS ID, rejects invalid and non-US rows, excludes IDs with conflicting city/state identities, and selects the highest supplied price when duplicate prices disagree. With no timestamps, choosing the lowest price could manufacture an optimistic historical quote; choosing the highest is a deliberately conservative policy, not a prediction of current retail prices. Decimal parsing preserves the source price precision before numerical calculations use floating-point values. Atomic deletion and bulk insertion protect against partial replacement; an empty import is rejected before existing data is deleted.

The dataset lacks exact coordinates. Offline city/ZIP matching avoids thousands of external geocoding requests, supports a reproducible installation and preserves the request call budget. Its downside is the most significant limitation of the submission: a waypoint may be miles from the named physical station. Optional station-level coordinates can be imported by OPIS ID; the precision label communicates which source was used. A road-verified waypoint is not proof that a station exists there. Production use would require independently verified station coordinates, updated prices and a suitable fuel reserve.

## 4. Spatial candidate discovery

The base OSRM route is decoded and resampled at approximately 0.5-mile intervals. Cumulative progress is scaled to OSRM's total reported road mileage and clamped to the valid route interval to avoid floating-point overshoot. Stations are represented as Cartesian points on a sphere, and a SciPy `cKDTree` over sampled route points finds nearby stations using chord-distance bounds. Station offsets are converted back to miles and candidates sorted by projected route progress.

This avoids the naive nested comparison of every route sample with every station. With M route samples and S imported stations, typical tree construction is O(M log M), and typical nearest-neighbor lookup is O(S log M); worst-case lookup is data-dependent and may degrade. Cached station arrays avoid rebuilding station representations from database rows on every request. The route-specific tree is built per planning operation, not globally cached as a station tree. Sampling and nearest-progress projection are approximations, especially around loops and parallel roads. A 10-mile corridor bounds the search but may exclude cheaper off-corridor stations.

## 5. Why Greedy alone was not sufficient

For a fixed, ordered path with known distances and prices, buying just enough to reach the next reachable strictly cheaper station (or filling only as much as needed if none exists) minimizes en-route purchases in the continuous model. A monotonic stack finds the next cheaper station in linear time; a second pass calculates quantities. The destination is treated as a zero-price sentinel, discouraging unnecessary leftover purchases. Starting fuel is treated as given, with no purchase at the origin unless a candidate station is there.

The original Greedy station selector used projected route progress and did not fully account for access detours. Its $863.39 cross-country estimate was therefore not directly comparable with later road-verified results. Route and price handling also changed. A cheap station may require enough extra driving to offset its price advantage. This motivated separating station-sequence selection from exact purchase calculation.

## 6. Fuel-state DAG and dynamic programming

Station nodes are ordered by route progress, with origin and destination as endpoints. Edges move forward only. Estimated edge mileage is progress difference plus 1.5 times the sum of endpoint offsets, representing an approximate access detour. Edges exceeding the 500-mile range are excluded. Backtracking and arbitrary alternative highways are outside the model.

Fuel is represented in miles of remaining range. At the default capacity, 200 bins produce 201 states (0–500 miles in 2.5-mile increments, equivalent to 0.25 gallons). Initial fuel is rounded down and edge consumption rounded up, subject to numerical tolerance. This is conservative within the estimated-distance graph, but does not replace actual road verification.

Let `A[i,f]` be the minimum accumulated purchase cost upon arrival at station `i` with `f` fuel bins. Let `u[i]` be the price of one bin in dollars. Departure with `q` bins is:

```text
D[i,q] = min over 0 <= f <= q of (A[i,f] + (q-f)*u[i])
       = q*u[i] + min over 0 <= f <= q of (A[i,f] - f*u[i])
```

The prefix minimum computes all departures in O(K), rather than O(K²) purchase enumeration. For an edge consuming `c` bins, update `A[j,q-c]` with `D[i,q]` plus the negligible waypoint tie-break. The origin cannot buy fuel in this recurrence. Backpointers reconstruct the selected path. A forward scan stops once progress difference exceeds capacity. NumPy vectorizes state transitions.

For N candidates, E forward pairs examined within the range window and K fuel bins, complexity is O((N+E)K) time and O(NK) memory, plus O(N log N) candidate sorting. E may reach O(N²) for dense stations; the complete optimizer is not O(N). The continuous fixed-path Greedy calculation is O(N) time and space after ordering. A finer fuel grid increases resolution but also time/memory; conservative rounding can exclude feasible continuous paths. The Greedy selector remains a baseline and fallback. The DAG minimizes modeled purchased fuel cost with a negligible tie-break on this graph, not the global road-network objective.

## 7. Road verification and cost accounting

DAG and Greedy candidate sequences are scored locally using continuous purchases on estimated legs. Distinct sequences are verified through OSRM within the call budget. The application checks the returned leg count, finite nonnegative distances and consistency with the reported total. Continuous purchase quantities are recomputed on verified road distances, and the cheaper feasible evaluated plan is selected. A final simulation checks arrival fuel, capacity and destination reachability. Fuel costs are accumulated before rounding response fields.

Total cost is purchased fuel plus starting fuel consumed valued at the dataset mean (or supplied starting price). This makes short routes report consumed fuel cost even when there are no purchases. The starting tank is assumed full by default; a partial tank is supported. Arrivals at exactly zero fuel are allowed by the assessment model. Because the fixed-path Greedy treats initial fuel as given, its mathematical guarantee concerns purchase cost under that model, not every possible accounting objective or real-world reserve policy.

A route with no stops uses the base route directly. Identical waypoint sequences share verification; cached verified paths need no repeat request. Distinct candidates are not skipped on the basis of a speculative cost advantage: estimated costs are not certified bounds. If only one verification call remains, the best estimated candidate is verified, and comparison completeness is exposed. If no verification budget remains for a long route, the API returns a clear 400 rather than silently returning estimated stops. Infeasible plans are rejected. This favors correctness over unconditional success.

## 8. Provider choice and measured optimization

Public OSRM requires no registration and successfully routed Los Angeles–New York. A tested public Valhalla instance rejected that route because its maximum distance was 1,500,000 meters. Switching engines was therefore not justified. Self-hosting nationwide road data would remove public-server restrictions but add provisioning and preprocessing burdens. The OSRM URL is configurable for a private deployment.

Profiling identified routing and geocoding, not the DAG, as the main cold-latency costs. V3 measured 2,919.74 ms for verification/evaluation, 1,357.24 ms for base routing, 931.27 ms for geocoding and 96.14 ms for selection. An experimental DAG rewrite did not consistently improve synthetic timings, so it was not retained. V5 measured 1,233.85 ms for verification/evaluation (local evaluation only 0.34 ms), 1,148.90 ms for base routing, 0.33 ms for geocoding and 94.87 ms for selection. Startup preloading shifts geographic initialization cost out of the first request, rather than eliminating it.

The final adapter requests full Polyline6 for the base route and simplified Polyline6 for waypoint verification; both disable steps, alternatives and annotations. OSRM's reported total and leg distances are authoritative for calculation. Encoded geometry is decoded in O(P) time for P encoded characters, and Requests negotiates compression. Persistent thread-local HTTP sessions reuse connections without sharing a mutable session among worker threads. Map geometry is downsampled separately from calculation distances.

The cross-country cold response decreased from 5.369 s (V3) to 2.501 s (final), while verified fuel cost remained $881.47. Relative to revised road-verified Greedy, DAG saved $11.47, reduced fuel stops by 50% and reduced detours by 70.4%. The original unverified $863.39 figure is not a valid baseline. The final ten-route mean was 1,300.68 ms cold and 3.21 ms cached, with 1.8 outbound calls per cold request. These measurements are from local testing, not a controlled load test or a claim of causality for each individual change.

## 9. Caching and concurrency

| Layer | Key / lifetime | Reason |
|---|---|---|
| City/ZIP indexes | Process-local memoization | Offline lookup without repeated initialization |
| Station snapshot | Dataset generation + SQLite file metadata | Reuse rows/arrays and invalidate after dataset change |
| Fallback geocoding | Location lookup; 24 hours | Avoid repeat provider requests |
| Base and verified routes | Provider URL and ordered coordinates; 24 hours | Reuse road geometry and distances |
| Full successful plan | Validated payload, dataset version, defaults and provider URLs; 1 hour | Bypass routing and optimization entirely |

The cache namespace distinguishes the implementation version. Cached response metadata is regenerated for the current request while original phase timings remain available. A complete cache lookup is average O(1) in key count, but key construction, copying/serialization and network delivery still incur payload-dependent cost. Cache TTLs trade freshness for latency and provider load; the supplied CSV is static. Dataset versioning uses a process-local generation plus SQLite file metadata, not a distributed revision protocol.

A bounded array of 64 locks serializes identical concurrent cache misses within one process, avoiding duplicate full plans; unrelated keys may collide. Cache and throttling state are process-local. `ThreadPoolExecutor(max_workers=2)` enables independent waypoint verification only when explicitly configured on a permitted non-public backend. Context-local external call counters are aggregated from worker results. Public OSRM uses sequential verification with at least one second between request starts per process. No unbounded fan-out, distributed locks, global rate limiter or background job queue is used. Deployment beyond the assessment would require shared cache/rate-limit coordination and an appropriate routing service.

## 10. Coding practices and reliability

- **Separation of concerns:** Numerical algorithms, persistence, external I/O, API validation and presentation are separated so a change in one does not require rewriting the others.
- **Explicit contracts:** DRF serializers validate ranges, finite values and location shapes; routing adapters normalize units and validate response structure; domain exceptions distinguish invalid input, infeasibility and provider failure.
- **Boundary checks:** Tank capacity, first-leg reachability, fuel balances, final arrival, finite prices and floating-point endpoint clamping are checked. Chicago–Denver passed after the numerical boundary hotfix.
- **Reproducibility:** Original CSV retained, migrations and import command included, dependencies declared and Postman examples provided. Dependency ranges are not a fully locked reproducible environment.
- **Resource control:** Explicit network timeouts, bounded API calls, bounded worker count, caching and no per-station network requests. Failures do not become successful cached plans.
- **Observability:** Phase timings, actual outbound call counters, cache-hit status, candidate comparison and coordinate precision are surfaced in response metadata.
- **Security and provider hygiene:** Debug disabled by default, configurable secret and hosts, origin-only cross-site referrer on the map and attribution. This is an assessment API, not a hardened authenticated production service.
- **Pragmatism:** Retain tested code rather than optimize speculatively. Some compact numerical code favors brevity; a larger team could further improve typing, formatting, logging and dependency locking without changing behavior.

## 11. Validation evidence and regression strategy

Final local execution on the Mac: 31 Django tests passed in 0.745 seconds; 500 independent randomized continuous linear-programming comparisons passed (300 feasible, 200 infeasible); 200 randomized DAG cases were compared with exhaustive search on the same discretized grid. These tests validate separate properties, not 731 independent end-to-end cases.

The suite covers exact capacity, partial initial tanks, unreachable gaps, cheaper-station purchasing, discretized path selection, malformed geometry, endpoint rounding, encoded road legs, cache metadata, duplicate verification, public concurrency restrictions and exhausted call budgets. The ten-route live script checks ranges, fuel balance, costs, comparison consistency, call limits, caching and map data. All ten cases and the map HTML check passed. Visual browser inspection confirmed route and tile rendering after correcting the referrer policy. These results do not replace load, security, accessibility or exact-coordinate validation.

## 12. Deferred work and final decision

The final implementation is intentionally frozen after successful regression tests. Further improvements would be justified by requirements or measured defects, not by arbitrary latency goals: independently verified station coordinates and fuel freshness; configurable safety reserve; stronger alternative-road search; certified cost bounds for safely skipping distinct verification; production-grade shared cache, rate limits and observability; locked dependencies and repeatable load testing.

The submission balances cost quality, fuel feasibility, provider constraints, response time and simple evaluator setup. Its strongest claim is a tested, road-verified comparison of candidate routes under explicit assumptions, not globally optimal navigation or a guaranteed latency SLA.
