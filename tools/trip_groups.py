#!/usr/bin/env python3
"""Рейс -> groupid Citus (шард seat_inventory) у JSON для обробки E6. Лише метадані coordinator-а.

    tools/trip_groups.py <COORD host:port> <ROUTER host:port>    список рейсів з router /routes
"""
import json
import sys
import urllib.request

import psycopg

coord, router = sys.argv[1], sys.argv[2]
ids = [int(t) for t in json.load(urllib.request.urlopen(f"http://{router}/routes", timeout=5))["routes"]]
h, p = coord.rsplit(":", 1)
with psycopg.connect(host=h, port=p, user="uz", password="uz", dbname="uz", connect_timeout=5) as c:
    rows = c.execute("SELECT t, (SELECT groupid FROM pg_dist_placement p WHERE p.shardid = "
                     "get_shard_id_for_distribution_column('seat_inventory', t) LIMIT 1) "
                     "FROM unnest(%s::int[]) t", (ids,)).fetchall()
print(json.dumps({str(t): g for t, g in rows}))
