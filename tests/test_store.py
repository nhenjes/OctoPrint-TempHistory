"""Tests for the history database and the recorder. Plain Python, no OctoPrint needed."""
import os
import shutil
import sys
import tempfile
import unittest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(_ROOT, "octoprint_temphistory"))

import store as st  # noqa: E402  (imported directly so OctoPrint isn't required)


class NotADict(object):
    """A read-only mapping that isn't a dict subclass, like the compiled frozendict
    OctoPrint uses on some installs."""

    def __init__(self, **values):
        self._values = values

    def __getitem__(self, key):
        return self._values[key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def get(self, key, default=None):
        return self._values.get(key, default)

    def items(self):
        return self._values.items()

    def keys(self):
        return self._values.keys()

    def values(self):
        return self._values.values()


from collections.abc import Mapping  # noqa: E402
Mapping.register(NotADict)


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = st.Store(os.path.join(self.dir, "h.sqlite3"))

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.dir)


class RecorderTests(StoreTestCase):
    def reading(self, ts, nozzle, bed=None, target=205):
        data = {"time": ts, "tool0": {"actual": nozzle, "target": target}}
        if bed is not None:
            data["bed"] = {"actual": bed, "target": 60}
        return data

    def test_readings_that_are_not_dict_subclasses_are_recorded(self):
        rec = st.Recorder(self.store, interval=10)
        rec.add(NotADict(time=1000, tool0=NotADict(actual=200.0, target=205.0),
                         bed=NotADict(actual=60.0, target=60.0)))
        rec.flush(include_current=True)
        self.assertEqual(sorted(r[1] for r in self.store.samples(0, 2000)), ["bed", "tool0"])

    def test_marlin_wait_countdown_is_not_a_temperature(self):
        rec = st.Recorder(self.store, interval=10)
        rec.add({"time": 1000, "tool0": {"actual": 200.0, "target": 240.0},
                 "W": {"actual": 5.0, "target": None}})
        rec.flush(include_current=True)
        self.assertEqual([r[1] for r in self.store.samples(0, 2000)], ["tool0"])

    def test_wait_countdown_recorded_by_earlier_versions_is_hidden(self):
        self.store.add_samples([(1000, "W", 5.0, None), (1000, "tool0", 200.0, 240.0)])
        self.assertEqual(list(self.store.series(0, 2000)["sensors"]), ["tool0"])
        self.assertEqual([r[1] for r in self.store.samples(0, 2000)], ["tool0"])

    def test_readings_are_averaged_per_interval(self):
        rec = st.Recorder(self.store, interval=10)
        for ts, value in ((1000, 200), (1002, 202), (1009, 204), (1010, 210)):
            rec.add(self.reading(ts, value))
        rec.flush()
        rows = self.store.samples(0, 2000)
        self.assertEqual(rows, [(1000, "tool0", 202.0, 205)], "only the finished bucket is written")
        rec.flush(include_current=True)
        self.assertEqual(self.store.samples(0, 2000)[-1], (1010, "tool0", 210.0, 205))

    def test_nothing_is_written_until_flush(self):
        rec = st.Recorder(self.store, interval=10)
        for ts in range(1000, 1100):
            rec.add(self.reading(ts, 200))
        self.assertEqual(self.store.samples(0, 5000), [])
        self.assertEqual(rec.flush(), 9)

    def test_each_sensor_gets_its_own_row(self):
        rec = st.Recorder(self.store, interval=10)
        rec.add(self.reading(1000, 200, bed=59.5))
        rec.flush(include_current=True)
        self.assertEqual(self.store.samples(0, 2000),
                         [(1000, "bed", 59.5, 60), (1000, "tool0", 200.0, 205)])

    def test_missing_or_bad_values_are_skipped(self):
        rec = st.Recorder(self.store, interval=10)
        rec.add({"time": 1000, "tool0": {"actual": None, "target": 0}, "bed": "junk",
                 "chamber": {"actual": 30.0, "target": None}})
        rec.flush(include_current=True)
        self.assertEqual(self.store.samples(0, 2000), [(1000, "chamber", 30.0, None)])

    def test_interval_is_clamped(self):
        self.assertEqual(st.clamp_interval(0), st.INTERVAL_MIN)
        self.assertEqual(st.clamp_interval(99999), st.INTERVAL_MAX)
        self.assertEqual(st.clamp_interval("abc"), st.INTERVAL_DEFAULT)
        self.assertEqual(st.clamp_retention(-5), st.RETENTION_MIN)
        self.assertEqual(st.clamp_points(None), st.POINTS_DEFAULT)

    def test_unwritten_rows_are_kept_but_capped(self):
        class Broken(object):
            def add_samples(self, rows):
                raise RuntimeError("disk full")
        rec = st.Recorder(Broken(), interval=2)
        for ts in range(0, (st.PENDING_MAX + 500) * 2, 2):
            rec.add(self.reading(ts, 200))
            if ts % 2000 == 0:
                with self.assertRaises(RuntimeError):
                    rec.flush()
        with self.assertRaises(RuntimeError):
            rec.flush(include_current=True)
        self.assertLessEqual(len(rec._pending), st.PENDING_MAX)


class PrintTests(StoreTestCase):
    def test_print_lifecycle_with_pause(self):
        pid = self.store.start_print(1000, "cube.gcode", "Calibration/cube.gcode", "local")
        self.store.pause(pid, 1500)
        self.store.resume(pid, 1600)
        self.store.end_print(pid, 2000, st.OUTCOME_FINISHED)
        p = self.store.prints(0, 5000)[0]
        self.assertEqual((p["name"], p["started"], p["ended"], p["outcome"]),
                         ("cube.gcode", 1000, 2000, "finished"))
        self.assertEqual(p["pauses"], [{"started": 1500, "ended": 1600}])

    def test_ending_a_print_closes_an_open_pause(self):
        pid = self.store.start_print(1000, "a", "a", "local")
        self.store.pause(pid, 1500)
        self.store.end_print(pid, 1700, st.OUTCOME_CANCELLED, "at 40%")
        p = self.store.prints(0, 5000)[0]
        self.assertEqual(p["pauses"], [{"started": 1500, "ended": 1700}])
        self.assertEqual(p["detail"], "at 40%")

    def test_only_overlapping_prints_are_returned(self):
        a = self.store.start_print(100, "a", "a", "local")
        self.store.end_print(a, 200, st.OUTCOME_FINISHED)
        b = self.store.start_print(500, "b", "b", "local")
        self.store.end_print(b, 900, st.OUTCOME_FINISHED)
        self.store.start_print(1500, "c", "c", "local")  # still running
        self.assertEqual([p["name"] for p in self.store.prints(150, 600)], ["a", "b"])
        self.assertEqual([p["name"] for p in self.store.prints(1000, 1200)], [])
        self.assertEqual([p["name"] for p in self.store.prints(2000, 3000)], ["c"])

    def test_restart_marks_open_print_interrupted_at_last_sample(self):
        pid = self.store.start_print(1000, "a", "a", "local")
        self.store.pause(pid, 1100)
        self.store.add_samples([(1050, "tool0", 200, 205), (1300, "tool0", 201, 205)])
        self.assertEqual(self.store.close_open_prints(), 1)
        p = self.store.prints(0, 5000)[0]
        self.assertEqual((p["ended"], p["outcome"]), (1300, st.OUTCOME_INTERRUPTED))
        self.assertEqual(p["pauses"][0]["ended"], 1300)
        self.assertEqual(self.store.close_open_prints(), 0)

    def test_prune_removes_old_samples_and_prints_only(self):
        old = self.store.start_print(100, "old", "old", "local")
        self.store.end_print(old, 200, st.OUTCOME_FINISHED)
        self.store.pause(old, 150)
        self.store.start_print(300, "running", "running", "local")
        self.store.add_samples([(150, "tool0", 1, 1), (5000, "tool0", 2, 2)])
        self.assertEqual(self.store.prune(1000), 1)
        self.assertEqual(self.store.samples(0, 10000), [(5000, "tool0", 2.0, 2.0)])
        self.assertEqual([p["name"] for p in self.store.prints(0, 10000)], ["running"])


class SeriesTests(StoreTestCase):
    def test_series_is_downsampled_to_the_requested_points(self):
        self.store.add_samples([(t, "tool0", 200 + (t % 20), 205) for t in range(0, 10000, 10)])
        result = self.store.series(0, 10000, points=100)
        self.assertEqual(result["bucket"], 100)
        self.assertLessEqual(len(result["sensors"]["tool0"]), 101)
        first = result["sensors"]["tool0"][0]
        self.assertEqual(first[0], 0)
        self.assertAlmostEqual(first[1], 205.0)  # readings alternate 200 and 210

    def test_series_target_is_the_highest_set_not_an_average(self):
        # heating starts halfway through the bucket: off, then 75
        self.store.add_samples([(t, "bed", 30.0, 0.0 if t < 50 else 75.0) for t in range(0, 100, 10)])
        result = self.store.series(0, 1000, points=10)  # 100-second buckets
        self.assertEqual(result["bucket"], 100)
        point = result["sensors"]["bed"][0]
        self.assertEqual(point[2], 75.0)

    def test_series_respects_the_range(self):
        self.store.add_samples([(t, "bed", 60, 60) for t in range(0, 1000, 10)])
        result = self.store.series(500, 600, points=600)
        times = [p[0] for p in result["sensors"]["bed"]]
        self.assertEqual((min(times), max(times)), (500, 600))


if __name__ == "__main__":
    unittest.main()
