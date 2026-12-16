# coding=utf-8
"""Temperature samples and print runs, kept in a small SQLite database.

Plain Python with no OctoPrint imports, so it can be tested on its own.
"""
from __future__ import absolute_import

import math
import sqlite3
import threading
from collections.abc import Mapping
import time

OUTCOME_PRINTING = "printing"
OUTCOME_FINISHED = "finished"
OUTCOME_CANCELLED = "cancelled"
OUTCOME_FAILED = "failed"
# OctoPrint stopped while a print was running, so its real end is unknown.
OUTCOME_INTERRUPTED = "interrupted"

INTERVAL_DEFAULT = 10
INTERVAL_MIN = 2
INTERVAL_MAX = 300
RETENTION_DEFAULT = 30
RETENTION_MIN = 1
RETENTION_MAX = 3650
POINTS_DEFAULT = 600
POINTS_MIN = 10
POINTS_MAX = 3000
PENDING_MAX = 30000

# Values OctoPrint reports alongside temperatures that aren't temperatures. Marlin's
# "W:" is the seconds left while it waits for the nozzle to settle (M109). Readings
# under these names aren't recorded, and older ones aren't shown or exported.
NOT_TEMPERATURES = ("W",)
_NOT_TEMPERATURES_SQL = " AND sensor NOT IN ({})".format(", ".join("?" * len(NOT_TEMPERATURES)))

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS samples ("
    " ts INTEGER NOT NULL, sensor TEXT NOT NULL, actual REAL, target REAL)",
    "CREATE INDEX IF NOT EXISTS samples_ts ON samples (ts)",
    "CREATE TABLE IF NOT EXISTS prints ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, path TEXT, origin TEXT,"
    " started INTEGER NOT NULL, ended INTEGER, outcome TEXT NOT NULL, detail TEXT)",
    "CREATE INDEX IF NOT EXISTS prints_started ON prints (started)",
    "CREATE TABLE IF NOT EXISTS pauses ("
    " print_id INTEGER NOT NULL, started INTEGER NOT NULL, ended INTEGER)",
)


def _clamp_int(value, default, low, high):
    try:
        value = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def clamp_interval(value):
    return _clamp_int(value, INTERVAL_DEFAULT, INTERVAL_MIN, INTERVAL_MAX)


def clamp_retention(value):
    return _clamp_int(value, RETENTION_DEFAULT, RETENTION_MIN, RETENTION_MAX)


def clamp_points(value):
    return _clamp_int(value, POINTS_DEFAULT, POINTS_MIN, POINTS_MAX)


class Store(object):
    """Thread-safe access to the history database (one shared connection)."""

    def __init__(self, path):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        with self._lock:
            # WAL keeps reads (the web UI) from blocking writes (the recorder).
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            for statement in _SCHEMA:
                self._conn.execute(statement)

    def close(self):
        with self._lock:
            self._conn.close()

    def _write(self, fn):
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                result = fn(self._conn)
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")
            return result

    # ---- writing ----

    def add_samples(self, rows):
        """rows: iterable of (ts, sensor, actual, target)."""
        rows = list(rows)
        if rows:
            self._write(lambda c: c.executemany(
                "INSERT INTO samples (ts, sensor, actual, target) VALUES (?, ?, ?, ?)", rows))
        return len(rows)

    def start_print(self, ts, name, path, origin):
        def fn(c):
            cur = c.execute(
                "INSERT INTO prints (name, path, origin, started, outcome) VALUES (?, ?, ?, ?, ?)",
                (name, path, origin, int(ts), OUTCOME_PRINTING))
            return cur.lastrowid
        return self._write(fn)

    def end_print(self, print_id, ts, outcome, detail=None):
        def fn(c):
            c.execute("UPDATE pauses SET ended = ? WHERE print_id = ? AND ended IS NULL",
                      (int(ts), print_id))
            c.execute("UPDATE prints SET ended = ?, outcome = ?, detail = ? WHERE id = ?",
                      (int(ts), outcome, detail, print_id))
        self._write(fn)

    def pause(self, print_id, ts):
        self._write(lambda c: c.execute(
            "INSERT INTO pauses (print_id, started) VALUES (?, ?)", (print_id, int(ts))))

    def resume(self, print_id, ts):
        self._write(lambda c: c.execute(
            "UPDATE pauses SET ended = ? WHERE print_id = ? AND ended IS NULL",
            (int(ts), print_id)))

    def close_open_prints(self):
        """Mark prints left open by a restart or crash as interrupted.

        Their end is set to the last sample recorded during them, or their start.
        Returns how many were closed.
        """
        def fn(c):
            open_prints = c.execute(
                "SELECT id, started FROM prints WHERE ended IS NULL").fetchall()
            for print_id, started in open_prints:
                last = c.execute("SELECT MAX(ts) FROM samples WHERE ts >= ?", (started,)).fetchone()[0]
                ended = max(started, last or started)
                c.execute("UPDATE pauses SET ended = ? WHERE print_id = ? AND ended IS NULL",
                          (ended, print_id))
                c.execute("UPDATE prints SET ended = ?, outcome = ? WHERE id = ?",
                          (ended, OUTCOME_INTERRUPTED, print_id))
            return len(open_prints)
        return self._write(fn)

    def prune(self, before_ts):
        """Delete samples and finished prints older than before_ts."""
        before_ts = int(before_ts)

        def fn(c):
            removed = c.execute("DELETE FROM samples WHERE ts < ?", (before_ts,)).rowcount
            c.execute("DELETE FROM pauses WHERE print_id IN "
                      "(SELECT id FROM prints WHERE ended IS NOT NULL AND ended < ?)", (before_ts,))
            c.execute("DELETE FROM prints WHERE ended IS NOT NULL AND ended < ?", (before_ts,))
            return removed
        return self._write(fn)

    # ---- reading ----

    def series(self, start, end, points=POINTS_DEFAULT):
        """Averaged samples between start and end, about `points` per sensor.

        Temperatures are averaged per bucket. Targets aren't: the average of "off" and
        75 °C is a target nobody set, so each bucket has the highest target in it.

        Returns {"bucket": seconds, "sensors": {sensor: [[ts, actual, target], ...]}}.
        """
        start, end = int(start), int(end)
        bucket = max(1, int(math.ceil((end - start) / float(clamp_points(points)))))
        with self._lock:
            rows = self._conn.execute(
                "SELECT (ts / ?) * ? AS t, sensor, ROUND(AVG(actual), 1), MAX(target)"
                " FROM samples WHERE ts BETWEEN ? AND ?" + _NOT_TEMPERATURES_SQL +
                " GROUP BY t, sensor ORDER BY t, sensor",
                (bucket, bucket, start, end) + NOT_TEMPERATURES).fetchall()
        sensors = {}
        for t, sensor, actual, target in rows:
            sensors.setdefault(sensor, []).append([t, actual, target])
        return {"bucket": bucket, "sensors": sensors}

    def prints(self, start, end):
        """Prints that overlap [start, end], oldest first, each with its pauses."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, path, origin, started, ended, outcome, detail FROM prints"
                " WHERE started <= ? AND (ended IS NULL OR ended >= ?) ORDER BY started",
                (int(end), int(start))).fetchall()
            result = []
            for row in rows:
                pauses = self._conn.execute(
                    "SELECT started, ended FROM pauses WHERE print_id = ? ORDER BY started",
                    (row[0],)).fetchall()
                result.append(dict(
                    id=row[0], name=row[1], path=row[2], origin=row[3], started=row[4],
                    ended=row[5], outcome=row[6], detail=row[7],
                    pauses=[dict(started=p[0], ended=p[1]) for p in pauses]))
        return result

    def samples(self, start, end):
        """Every stored sample between start and end, oldest first (for export)."""
        with self._lock:
            return self._conn.execute(
                "SELECT ts, sensor, actual, target FROM samples WHERE ts BETWEEN ? AND ?" +
                _NOT_TEMPERATURES_SQL + " ORDER BY ts, sensor",
                (int(start), int(end)) + NOT_TEMPERATURES).fetchall()


class Recorder(object):
    """Averages incoming readings into fixed buckets and writes them in batches.

    OctoPrint reports temperatures every second or two. Storing one averaged row per
    sensor per `interval` seconds, and writing only on flush(), keeps the database
    small and spares the Raspberry Pi's SD card from constant small writes.
    """

    def __init__(self, store, interval=INTERVAL_DEFAULT, clock=time.time):
        self._store = store
        self._clock = clock
        self._lock = threading.Lock()
        self._interval = clamp_interval(interval)
        self._bucket = None
        self._acc = {}
        self._pending = []

    def set_interval(self, interval):
        with self._lock:
            self._close_bucket()
            self._interval = clamp_interval(interval)

    def add(self, data):
        """data: one reading from OctoPrint, e.g. {"time": ..., "tool0": {"actual": 205.1, "target": 205}}."""
        try:
            ts = float(data.get("time") or self._clock())
        except (TypeError, ValueError):
            ts = self._clock()
        with self._lock:
            bucket = int(ts // self._interval) * self._interval
            if bucket != self._bucket:
                self._close_bucket()
                self._bucket = bucket
            for sensor, value in data.items():
                # Mapping, not dict: OctoPrint passes readings as frozendicts, and the
                # compiled frozendict (e.g. Python 3.10 installs) isn't a dict subclass.
                if sensor == "time" or sensor in NOT_TEMPERATURES or not isinstance(value, Mapping):
                    continue
                actual = value.get("actual")
                if not isinstance(actual, (int, float)):
                    continue
                target = value.get("target")
                target = target if isinstance(target, (int, float)) else None
                acc = self._acc.setdefault(sensor, [0.0, 0, None])
                acc[0] += actual
                acc[1] += 1
                acc[2] = target

    def _close_bucket(self):
        for sensor, (total, count, target) in sorted(self._acc.items()):
            if count:
                self._pending.append((self._bucket, sensor, round(total / count, 2), target))
        self._acc = {}

    def flush(self, include_current=False):
        """Write finished buckets (and the current, partial one if asked). Returns rows written."""
        with self._lock:
            if include_current:
                self._close_bucket()
            rows, self._pending = self._pending, []
        try:
            return self._store.add_samples(rows)
        except Exception:
            with self._lock:
                # Keep unwritten rows for the next try, but never let them grow without
                # bound if the database stays unwritable (about a day at 10 s, 3 sensors).
                self._pending = (rows + self._pending)[-PENDING_MAX:]
            raise
