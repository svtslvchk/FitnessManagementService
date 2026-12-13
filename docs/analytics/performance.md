# Stage 3 — measured analytics optimization

PostgreSQL 17.12, dedicated `fitness_perf_demo`, 98,060 rows in the seven main
benchmark categories (10,000 clients, 20,000 memberships, 20,000 payments,
890 sessions, 17,800 bookings, 13,350 visits and 16,020 usage rows).
Measurements use SQL EXPLAIN (ANALYZE, BUFFERS) as fitness_app, three runs per
query, medians of Execution Time in milliseconds; HTTP overhead excluded.
Wide range: 2026-01-01 to 2026-07-01 exclusive. Narrow: 2026-03-01 to
2026-04-01 exclusive. Current-state endpoints ignore those ranges where
appropriate. The two batches are sequential, not randomized; no concurrency
or write-throughput measurement. Small timing differences may be noise.

| Query | Wide before | Wide after | Narrow before | Narrow after |
|---|---:|---:|---:|---:|
| `finance/summary` | 26.172 | 27.084 | 13.509 | 15.527 |
| `finance/monthly` | 11.513 | 11.468 | 4.915 | 5.066 |
| `finance/by-plan` | 10.473 | 10.292 | 4.495 | 5.068 |
| `finance/monthly-snapshot` | 0.098 | 0.101 | 0.081 | 0.090 |
| `clients/summary` | 80.465 | 6.641 | 83.800 | 7.378 |
| `clients/registrations` | 0.948 | 0.528 | 0.540 | 0.515 |
| `memberships/statuses` | 107.977 | 5.159 | 93.132 | 4.998 |
| `memberships/expiring` | 1.273 | 0.129 | 1.248 | 0.177 |
| `plans/price-history` | 0.108 | 0.085 | 0.100 | 0.110 |
| `memberships/repeat-purchases` | 27.459 | 22.330 | 27.372 | 22.532 |
| `attendance/summary` | 14.766 | 14.233 | 6.280 | 5.912 |
| `attendance/timeline` | 22.967 | 15.851 | 5.633 | 5.004 |
| `attendance/by-client` | 15.613 | 15.625 | 6.833 | 6.533 |
| `attendance/popular-slots` | 14.097 | 13.472 | 4.990 | 4.604 |
| `attendance/by-class-type` | 14.938 | 14.261 | 6.618 | 5.836 |
| `trainers/summary` | 16.345 | 16.648 | 7.767 | 6.828 |
| `rooms/summary` | 13.809 | 14.573 | 6.134 | 6.116 |
| `schedule/slots` | 13.741 | 15.125 | 6.017 | 5.730 |
| `schedule/session-fill` | 14.875 | 14.437 | 6.104 | 5.698 |
| `bookings/summary` | 5.905 | 5.934 | 1.955 | 1.303 |
| `bookings/timeline` | 10.097 | 10.393 | 2.762 | 2.074 |
| `bookings/outcomes-timeline` | 4.675 | 3.791 | 2.205 | 1.201 |
| `usage/summary` | 13.337 | 14.699 | 4.917 | 4.471 |

Sum of query medians (not end-to-end workload latency): wide 441.651 -> 252.859
ms (-42.7%), narrow 297.407 -> 122.771 ms (-58.7%).
Membership statuses: 107.977 -> 5.159 ms wide (~20.9x).
Client summary: 80.465 -> 6.641 ms wide (~12.1x).
The monthly snapshot prior to optimization took 0.098 ms vs 11.513 ms for
live aggregation (wide); one refresh took 38.364 ms. Snapshot freshness
requires explicit refresh. Refresh was not measured again after the trial.

The optimized view duplicates the canonical status CASE and period
predicates to let the planner see them. Business functions remain untouched.
The experiment checked equivalence for all 20,000 benchmark memberships;
regression tests add active, expired, frozen, cancelled, exhausted, future
and freeze timing cases. Any future change to canonical status semantics
must update the view and parity tests together.

All five indexes appeared in actual post-trial plans:
- expires_at: expiring memberships and clients summary. Empty expiring
  result on benchmark date; do not generalize its speedup to large results.
- booked_at: narrow booking summary/timeline.
- cancelled_at (partial index for cancellation statuses): outcomes timeline.
- checked_in_at: narrow attendance timeline/by-client/popular-slots.
- membership_usage.created_at: narrow usage summary.
Some wide queries still use sequential scans, as expected. Indexes add
storage and write overhead; write impact not measured. No existing indexes
removed. The trial and final migration use the same DDL.

Audit: 89 constraints, 43 -> 48 valid indexes, 18/18 critical objects,
17/17 integrity checks, 34/34 permission checks. These are checks on the
standalone C branch, not the integrated project. Final migration execution,
regression tests and integration with A/B remain to be verified.
