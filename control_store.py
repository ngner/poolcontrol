"""Shared SQLite tables for schedule state, readings, and manual logs."""

import json
import sqlite3

EXTRA_READING_COLUMNS = (
    ("circulation", "TEXT"),
    ("chlorinator", "INTEGER"),
    ("circulationSource", "TEXT"),
    ("chlorinatorSource", "TEXT"),
    ("scheduleVersion", "INTEGER"),
)


def ensure_control_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS control_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            schedule_json TEXT NOT NULL,
            manual_json TEXT NOT NULL,
            updated_epoch INTEGER NOT NULL
        )
        """
    )
    conn.commit()


def seed_control_state(conn, schedule_doc, manual_doc, updated_epoch):
    """Insert the factory schedule only when the Pi has never stored one."""
    ensure_control_table(conn)
    existing = conn.execute("SELECT id FROM control_state WHERE id = 1").fetchone()
    if existing is not None:
        return False
    save_control_state(conn, schedule_doc, manual_doc, updated_epoch)
    return True


def save_control_state(conn, schedule_doc, manual_doc, updated_epoch):
    ensure_control_table(conn)
    conn.execute(
        """
        INSERT INTO control_state (id, schedule_json, manual_json, updated_epoch)
        VALUES (1, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            schedule_json = excluded.schedule_json,
            manual_json = excluded.manual_json,
            updated_epoch = excluded.updated_epoch
        """,
        (json.dumps(schedule_doc), json.dumps(manual_doc), int(updated_epoch)),
    )
    conn.commit()


def load_control_row(conn):
    ensure_control_table(conn)
    row = conn.execute(
        "SELECT schedule_json, manual_json, updated_epoch FROM control_state WHERE id = 1"
    ).fetchone()
    if row is None:
        return None
    return json.loads(row[0]), json.loads(row[1]), row[2]


def ensure_reading_columns(conn):
    existing = {column[1] for column in conn.execute("PRAGMA table_info(readings)")}
    if not existing:
        return
    for name, kind in EXTRA_READING_COLUMNS:
        if name not in existing:
            conn.execute("ALTER TABLE readings ADD COLUMN {0} {1}".format(name, kind))
    conn.commit()


def ensure_observation_tables(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS water_tests (
            id TEXT PRIMARY KEY,
            epoch INTEGER NOT NULL,
            ph REAL,
            chlorine_ppm REAL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cover_events (
            id TEXT PRIMARY KEY,
            epoch INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('covered', 'removed'))
        )
        """
    )
    conn.commit()


def insert_observation(conn, message):
    """Store a water test or cover event. A repeated id is ignored."""
    if not isinstance(message, dict):
        return False
    ensure_observation_tables(conn)
    kind = message.get("type")
    record_id = message.get("id")
    epoch = message.get("epoch")
    if not isinstance(record_id, str) or not record_id:
        return False
    if isinstance(epoch, bool) or not isinstance(epoch, int):
        return False
    before = conn.total_changes
    if kind == "water-test":
        ph = message.get("ph")
        chlorine = message.get("chlorinePpm")
        if ph is None and chlorine is None:
            return False
        conn.execute(
            "INSERT OR IGNORE INTO water_tests (id, epoch, ph, chlorine_ppm) VALUES (?, ?, ?, ?)",
            (record_id, epoch, ph, chlorine),
        )
    elif kind == "cover":
        state = message.get("state")
        if state not in ("covered", "removed"):
            return False
        conn.execute(
            "INSERT OR IGNORE INTO cover_events (id, epoch, state) VALUES (?, ?, ?)",
            (record_id, epoch, state),
        )
    else:
        return False
    conn.commit()
    return conn.total_changes > before
