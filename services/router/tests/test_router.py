"""Router: чисті функції (без БД) і, якщо задано COORD_ADDR, запит до метаданих Citus."""
import os

import psycopg
import pytest

from app import main as r

ENV = {
    "DCS": "dc-a,dc-b,dc-c",
    "DC_A_EDGE_ADDR": "h:18080", "DC_A_PG_SHARD_PRIMARY_ADDR": "h:15433", "DC_A_PG_SHARD_STANDBY_ADDR": "h:15434",
    "DC_B_EDGE_ADDR": "h:28080", "DC_B_PG_SHARD_PRIMARY_ADDR": "h:25433", "DC_B_PG_SHARD_STANDBY_ADDR": "h:25434",
    "DC_C_EDGE_ADDR": "h:38080", "DC_C_PG_COORD_ADDR": "h:35432",
    "COORD_ADDR": "h:35432",   # не DC_<X>_: у індекс не потрапляє
}


def test_addr_index_and_edges():
    idx = r.addr_index(ENV)
    assert idx["h:15434"] == "dc-a" and idx["h:25433"] == "dc-b" and idx["h:35432"] == "dc-c"
    assert r.edge_addrs(ENV) == {"dc-a": "h:18080", "dc-b": "h:28080", "dc-c": "h:38080"}


def test_build_table_failover_and_unknown():
    idx = r.addr_index(ENV)
    rows = [(129, "h", 25433), (229, "h", 15433), (329, "x", 1)]
    table, unknown = r.build_table(rows, idx)
    assert table == {129: "dc-b", 229: "dc-a"} and unknown == {"x:1"}
    # після failover шарда 2 його primary = standby у dc-a
    table, _ = r.build_table([(129, "h", 15434)], idx)
    assert table == {129: "dc-a"}


def test_render():
    assert r.render_map({229: "dc-a", 129: "dc-b"}).splitlines()[1:] == ["129 dc-b;", "229 dc-a;"]
    up = r.render_upstreams(r.edge_addrs(ENV), own="dc-a")
    assert "edge_dc-a" not in up and "upstream edge_dc-b {" in up and "server h:38080" in up


def test_write_if_changed(tmp_path):
    p = tmp_path / "trips.map"
    assert r.write_if_changed(p, "a")
    assert not r.write_if_changed(p, "a")
    assert r.write_if_changed(p, "b") and p.read_text() == "b"
    assert sorted(x.name for x in tmp_path.iterdir()) == ["trips.map"]


@pytest.mark.skipif(not os.environ.get("COORD_ADDR"), reason="COORD_ADDR не задано")
def test_select_routes_against_citus():
    with psycopg.connect(r.conninfo(os.environ["COORD_ADDR"])) as conn:
        trips = [x[0] for x in conn.execute(r.SELECT_TRIPS).fetchall()]
        rows = conn.execute(r.SELECT_ROUTES, (trips,)).fetchall()
        nodes = {f"{h}:{p}" for h, p in conn.execute(
            "SELECT nodename, nodeport FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0").fetchall()}
    assert len(trips) > 0 and len(rows) == len(trips)
    assert {f"{h}:{p}" for _, h, p in rows} <= nodes
