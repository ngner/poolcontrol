"""SQLite control state and observation storage. No GPIO."""

import sqlite3

from control_store import (
    ensure_control_table,
    ensure_observation_tables,
    ensure_reading_columns,
    insert_observation,
    load_control_row,
    save_control_state,
    seed_control_state,
)


def memory_db():
    conn = sqlite3.connect(":memory:")
    conn.execute(
        """
        CREATE TABLE readings (
            Epoch INTEGER PRIMARY KEY,
            roofTemp REAL NOT NULL,
            poolTemp REAL NOT NULL,
            pumpNeed INTEGER NOT NULL,
            pumpState INTEGER NOT NULL
        )
        """
    )
    return conn


def test_seed_writes_one_row_and_does_not_replace_it():
    conn = memory_db()
    ensure_control_table(conn)
    schedule = {"timezone": "Australia/Melbourne", "version": 1}
    manual = {"circulation": {"mode": "schedule"}}
    assert seed_control_state(conn, schedule, manual, 100) is True
    assert seed_control_state(conn, {"version": 2}, manual, 200) is False
    loaded = load_control_row(conn)
    assert loaded[0]["version"] == 1
    assert loaded[2] == 100


def test_reading_columns_are_added_to_an_existing_table():
    conn = memory_db()
    ensure_reading_columns(conn)
    names = [row[1] for row in conn.execute("PRAGMA table_info(readings)")]
    for column in ("circulation", "chlorinator", "circulationSource", "chlorinatorSource", "scheduleVersion"):
        assert column in names
    ensure_reading_columns(conn)


def test_water_test_and_cover_insert_once():
    conn = memory_db()
    ensure_observation_tables(conn)
    assert insert_observation(conn, {"type": "water-test", "id": "a", "epoch": 10, "ph": 7.4, "chlorinePpm": 2})
    assert insert_observation(conn, {"type": "water-test", "id": "a", "epoch": 11, "ph": 9}) is False
    assert insert_observation(conn, {"type": "cover", "id": "b", "epoch": 12, "state": "covered"})
    assert insert_observation(conn, {"type": "cover", "id": "c", "epoch": 13, "state": "open"}) is False
    assert conn.execute("SELECT ph, chlorine_ppm FROM water_tests").fetchone() == (7.4, 2)
    assert conn.execute("SELECT state FROM cover_events").fetchone()[0] == "covered"


def test_save_replaces_the_single_control_row():
    conn = memory_db()
    ensure_control_table(conn)
    save_control_state(conn, {"version": 1}, {"circulation": {"mode": "off"}}, 5)
    save_control_state(conn, {"version": 2}, {"circulation": {"mode": "on", "speed": "medium"}}, 6)
    loaded = load_control_row(conn)
    assert loaded[0]["version"] == 2
    assert loaded[1]["circulation"]["mode"] == "on"
    assert loaded[2] == 6
    assert conn.execute("SELECT COUNT(*) FROM control_state").fetchone()[0] == 1
