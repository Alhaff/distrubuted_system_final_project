# run1: втрачено шард 2
lost_shard=2, requests=14393, errors=794, sync_off_start_s=0.0, sync_off_dur_s=23.1, sync_off_rc=1, failover_start_s=23.1, failover_dur_s=24.3, failover_rc=0, rejoin_start_s=66.4, rejoin_dur_s=36.3, rejoin_rc=0, sync_on_start_s=102.7, sync_on_dur_s=20.4, sync_on_rc=0, heal_s=3.1, full_state_s=123.1, shard1_hold_gap_s=1.2, shard1_gap_from_s=68.0, shard1_gap_to_s=69.2, shard2_hold_gap_s=68.8, shard2_gap_from_s=4.3, shard2_gap_to_s=73.1, dc-a_err_pct_partition=0.0, dc-a_ok_vs_before_pct=100.0, dc-b_err_pct_partition=0.0, dc-b_ok_vs_before_pct=100.0, dc-c_err_pct_partition=0.0, dc-c_ok_vs_before_pct=100.0, queue_join_err_pct_partition=0.0, search_err_pct_partition=0.0, checker_fail=0, lost_tickets=0

| вікно, с | запитів | hold шард 1 ok / помилок | hold шард 2 ok / помилок | dc-a: помилок, % | dc-b: помилок, % | dc-c: помилок, % | queue_join помилок |
|---|---|---|---|---|---|---|---|
| -30..-20 | 861 | 76 / 0 | 68 / 0 | 0 | 0 | 0 | 0 |
| -20..-10 | 896 | 70 / 0 | 77 / 0 | 0 | 0 | 0 | 0 |
| -10..+0 | 888 | 72 / 0 | 75 / 0 | 0 | 0 | 0 | 0 |
| +0..+10 | 680 | 67 / 1 | 32 / 18 | 3 | 10 | 5 | 3 |
| +10..+20 | 554 | 61 / 0 | 0 / 74 | 12 | 100 | 17 | 0 |
| +20..+30 | 605 | 65 / 0 | 0 / 93 | 11 | 0 | 20 | 0 |
| +30..+40 | 645 | 63 / 1 | 0 / 105 | 11 | 100 | 22 | 12 |
| +40..+50 | 653 | 69 / 0 | 0 / 87 | 6 | 100 | 23 | 26 |
| +50..+60 | 611 | 63 / 0 | 0 / 87 | 2 | 0 | 24 | 0 |
| +60..+70 | 678 | 53 / 0 | 0 / 122 | 8 | 30 | 26 | 16 |
| +70..+80 | 947 | 65 / 0 | 60 / 101 | 9 | 23 | 4 | 20 |
| +80..+90 | 882 | 72 / 0 | 75 / 0 | 0 | 0 | 0 | 0 |
| +90..+100 | 915 | 67 / 0 | 90 / 0 | 0 | 0 | 0 | 0 |
| +100..+110 | 899 | 57 / 0 | 91 / 0 | 0 | 0 | 0 | 0 |
| +110..+120 | 897 | 74 / 0 | 74 / 0 | 0 | 0 | 0 | 0 |
| +120..+130 | 902 | 72 / 0 | 78 / 0 | 0 | 0 | 0 | 0 |
| +130..+140 | 894 | 75 / 0 | 71 / 0 | 0 | 0 | 0 | 0 |
| +140..+150 | 800 | 60 / 0 | 75 / 0 | 0 | 0 | 0 | 0 |
