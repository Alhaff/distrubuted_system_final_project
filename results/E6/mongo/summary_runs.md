# E6 mongo: 5 повторів

| повтор | target | requests | errors | timeouts_30s | search_errors | last_search_error_ms | new_primary_ms | old_rejoin | projector_errors_rate_max | projector_lag_p95_max_s | pg_replication_lag_max_s | checker_fail | lost_tickets |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| run1 | 100.104.24.26:37017 dc-c | 21588 | 0 | 0 | 0 | - | 2716 | SECONDARY 4198 мс | 0.0 | 9.625 | 0.018 | 0 | 0 |
| run2 | 100.98.93.120:17017 dc-a | 21647 | 0 | 0 | 0 | - | 4523 | SECONDARY 4184 мс | 0.0 | 9.288 | 0.031 | 0 | 0 |
| run3 | 100.119.205.67:27017 dc-b | 21628 | 0 | 0 | 0 | - | 14618 | SECONDARY 1699 мс | 0.078 | 25.45 | 0.045 | 0 | 0 |
| run4 | 100.104.24.26:37017 dc-c | 21607 | 0 | 0 | 0 | - | 2819 | SECONDARY 4202 мс | 0.0 | 9.052 | 0.072 | 0 | 0 |
| run5 | 100.98.93.120:17017 dc-a | 21615 | 0 | 0 | 0 | - | 14477 | SECONDARY 4193 мс | 0.04 | 26.301 | 0.065 | 0 | 0 |
| медіана | - | 21615 | 0 | 0 | 0 | - | 4523 | - | 0.0 | 9.625 | 0.045 | 0 | 0 |
