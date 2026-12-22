#!/usr/bin/env python3
import argparse
import sqlite3
import time
from datetime import datetime

SELECT_COLS = """
    Epoch, roofTemp, poolTemp, pumpNeed, pumpState,
    circulation, chlorinator, circulationSource, chlorinatorSource
"""


def open_readonly(db_path):
    """Snapshot open: no journal/WAL-shm writes, so non-owners can read a live DB."""
    return sqlite3.connect(
        f"file:{db_path}?mode=ro&immutable=1", uri=True, timeout=10
    )


def fetch_rows(db_path, sql, params=()):
    conn = open_readonly(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def tail_database(db_path, follow=False, lines=20):
    if not follow:
        rows = fetch_rows(
            db_path,
            f"""
            SELECT {SELECT_COLS}
            FROM readings
            ORDER BY Epoch DESC
            LIMIT ?
            """,
            (lines,),
        )
        for row in reversed(rows):
            print(format_row(row))
        return

    last_epoch = 0
    while True:
        try:
            rows = fetch_rows(
                db_path,
                f"""
                SELECT {SELECT_COLS}
                FROM readings
                WHERE Epoch > ?
                ORDER BY Epoch
                """,
                (last_epoch,),
            )
            for row in rows:
                print(format_row(row))
                last_epoch = row[0]
        except sqlite3.OperationalError as exc:
            print(f"sqlite error: {exc}", flush=True)
        time.sleep(1)


def format_row(row):
    epoch, roof, pool, need, state, circ, chlor, circ_src, chlor_src = row
    state_map = {-1: "fail", 0: "off", 1: "on"}
    time_str = datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")
    circ = circ if circ is not None else ""
    chlor = "" if chlor is None else chlor
    circ_src = circ_src or ""
    chlor_src = chlor_src or ""
    return (
        f"{time_str},{roof:.2f},{pool:.2f},{need},{state_map.get(state, state)},"
        f"{circ},{chlor},{circ_src},{chlor_src}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Tail pool control database")
    parser.add_argument(
        "database",
        nargs="?",
        default="/var/lib/poolcontrol/poolcontrol.db",
        help="Database file path",
    )
    parser.add_argument(
        "-f",
        "--follow",
        action="store_true",
        help="Follow mode (like tail -f)",
    )
    parser.add_argument(
        "-n",
        "--lines",
        type=int,
        default=20,
        help="Number of lines to show (default: 20)",
    )

    args = parser.parse_args()
    tail_database(args.database, args.follow, args.lines)
