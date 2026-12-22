#!/bin/bash
# Follow new readings. Opens the DB as an immutable snapshot each poll so a
# non-owner can read beside TempControl without WAL-shm / lock failures, and
# so a failed MAX(Epoch) cannot blank LAST_EPOCH (old bug: WHERE Epoch > ORDER BY).
DB_FILE="${1:-/var/lib/poolcontrol/poolcontrol.db}"
LAST_EPOCH=0
URI="file:${DB_FILE}?mode=ro&immutable=1"

sqlite_ro() {
    sqlite3 "$URI" "$@"
}

while true; do
    OUT=$(sqlite_ro -header -column \
        "SELECT datetime(Epoch, 'unixepoch', 'localtime') as Time,
                roofTemp, poolTemp, pumpNeed, pumpState,
                circulation, chlorinator, circulationSource, chlorinatorSource
         FROM readings
         WHERE Epoch > ${LAST_EPOCH}
         ORDER BY Epoch;" 2>/dev/null) || true

    if [ -n "$OUT" ]; then
        echo "$OUT"
        NEW_EPOCH=$(sqlite_ro "SELECT MAX(Epoch) FROM readings;" 2>/dev/null) || true
        if [ -n "$NEW_EPOCH" ] && [ "$NEW_EPOCH" -gt "$LAST_EPOCH" ] 2>/dev/null; then
            LAST_EPOCH=$NEW_EPOCH
        fi
    fi

    sleep 1
done
