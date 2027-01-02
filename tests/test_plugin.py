"""Tests for the plugin inside real OctoPrint (skipped when OctoPrint isn't installed).

CI installs OctoPrint, so these always run there. They cover plugin loading, print
start/stop tracking from OctoPrint's events, and the history and CSV endpoints.
"""
import logging
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)

try:
    import octoprint.plugin  # noqa: F401
    HAVE_OCTOPRINT = True
except ImportError:
    HAVE_OCTOPRINT = False


class FakeSettings(object):
    def __init__(self, **values):
        self.values = values

    def get(self, path):
        return self.values.get(path[0])


class Clock(object):
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@unittest.skipUnless(HAVE_OCTOPRINT, "OctoPrint is not installed")
class PluginTests(unittest.TestCase):
    def setUp(self):
        import octoprint_temphistory as mod
        self.mod = mod
        self.dir = tempfile.mkdtemp()
        self.plugin = mod.TempHistoryPlugin()
        self.plugin._settings = FakeSettings(interval=10, retention_days=30)
        self.plugin._logger = logging.getLogger("test.temphistory")
        self.clock = Clock(1000000)
        self.plugin._clock = self.clock
        self.plugin._open(os.path.join(self.dir, "h.sqlite3"))

    def tearDown(self):
        self.plugin.on_shutdown()
        shutil.rmtree(self.dir)

    def at(self, ts, event, **payload):
        self.clock.now = ts
        self.plugin.on_event(event, payload)

    def prints(self):
        return self.plugin._store.prints(0, 2000000)

    # --- loading ---

    def test_plugin_class_is_a_valid_octoprint_plugin(self):
        import octoprint.plugin as op
        for kind in (op.StartupPlugin, op.ShutdownPlugin, op.SettingsPlugin, op.AssetPlugin,
                     op.TemplatePlugin, op.EventHandlerPlugin, op.BlueprintPlugin):
            self.assertIsInstance(self.plugin, kind)
        self.mod.__plugin_load__()
        self.assertIn("octoprint.plugin.softwareupdate.check_config", self.mod.__plugin_hooks__)

    def test_history_goes_in_the_temperature_tab_by_default(self):
        self.assertIs(self.plugin.get_settings_defaults()["own_tab"], False)

    def test_web_files_exist(self):
        pkg = os.path.join(_ROOT, "octoprint_temphistory")
        for path in self.plugin.get_assets()["js"]:
            self.assertTrue(os.path.isfile(os.path.join(pkg, "static", path)), path)
        for name in ("temphistory_tab.jinja2", "temphistory_settings.jinja2"):
            self.assertTrue(os.path.isfile(os.path.join(pkg, "templates", name)), name)
        js = open(os.path.join(pkg, "static", "js", "temphistory.js")).read()
        self.assertIn('"#tab_plugin_temphistory"', js)

    # --- print start and stop ---

    def test_print_start_and_finish_are_recorded(self):
        self.at(1000, "PrintStarted", name="cube.gcode", path="Calibration/cube.gcode", origin="local")
        self.at(1100, "PrintPaused", name="cube.gcode")
        self.at(1160, "PrintResumed", name="cube.gcode")
        self.at(2000, "PrintDone", name="cube.gcode", time=1000)
        p = self.prints()[0]
        self.assertEqual((p["name"], p["path"], p["started"], p["ended"], p["outcome"]),
                         ("cube.gcode", "Calibration/cube.gcode", 1000, 2000, "finished"))
        self.assertEqual(p["pauses"], [{"started": 1100, "ended": 1160}])

    def test_cancel_keeps_progress_and_ignores_the_failure_that_follows(self):
        self.at(1000, "PrintStarted", name="a.gcode", path="a.gcode", origin="local")
        self.at(1500, "PrintCancelled", name="a.gcode", progress=41, time=500)
        self.at(1505, "PrintFailed", name="a.gcode", reason="cancelled", time=500)
        p = self.prints()[0]
        self.assertEqual((p["outcome"], p["detail"], p["ended"]), ("cancelled", "at 41%", 1500))

    def test_failure_reason_is_kept(self):
        self.at(1000, "PrintStarted", name="a.gcode", path="a.gcode", origin="local")
        self.at(1200, "PrintFailed", name="a.gcode", reason="error", time=200)
        self.assertEqual((self.prints()[0]["outcome"], self.prints()[0]["detail"]), ("failed", "error"))

    def test_end_without_start_is_ignored(self):
        self.at(1000, "PrintDone", name="a.gcode")
        self.assertEqual(self.prints(), [])

    def test_new_start_closes_a_print_that_never_ended(self):
        self.at(1000, "PrintStarted", name="a.gcode", path="a.gcode", origin="local")
        self.at(1500, "PrintStarted", name="b.gcode", path="b.gcode", origin="local")
        a, b = self.prints()
        self.assertEqual((a["outcome"], a["ended"]), ("interrupted", 1500))
        self.assertEqual(b["outcome"], "printing")

    def test_events_are_ignored_before_startup(self):
        plugin = self.mod.TempHistoryPlugin()
        plugin.on_event("PrintStarted", {"name": "a"})  # no store yet: must not raise

    # --- endpoints ---

    def _client(self):
        import flask
        app = flask.Flask(__name__)
        app.add_url_rule("/history", "history", self.plugin.api_history)
        app.add_url_rule("/export.csv", "export", self.plugin.api_export)
        # Keep the app: with Flask 2.2 (Python 3.7) a response only holds a weak reference to it.
        self.app = app
        return app.test_client()

    def _allow(self, allowed=True):
        # The permission decorators check the request's identity through IdentityContext.
        return mock.patch("octoprint.vendor.flask_principal.IdentityContext.can", return_value=allowed)

    def test_history_returns_series_and_prints(self):
        self.at(1000000 - 600, "PrintStarted", name="a.gcode", path="a.gcode", origin="local")
        for ts in range(1000000 - 600, 1000000, 2):
            self.plugin._recorder.add({"time": ts, "tool0": {"actual": 205.0, "target": 205.0}})
        self.clock.now = 1000000
        with self._allow():
            r = self._client().get("/history?start=999000&end=1000000&points=100")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual((data["start"], data["end"], data["bucket"]), (999000, 1000000, 10))
        self.assertTrue(data["sensors"]["tool0"])
        self.assertEqual(data["prints"][0]["outcome"], "printing")

    def test_endpoints_need_the_status_permission(self):
        with self._allow(False):
            client = self._client()
            self.assertEqual(client.get("/history").status_code, 403)
            self.assertEqual(client.get("/export.csv").status_code, 403)

    def test_history_rejects_bad_ranges(self):
        with self._allow():
            client = self._client()
            self.assertEqual(client.get("/history?start=abc").status_code, 400)
            self.assertEqual(client.get("/history?start=10&end=5").status_code, 400)

    def test_csv_export_includes_the_running_print(self):
        self.at(1000000 - 100, "PrintStarted", name="=evil.gcode", path="=evil.gcode", origin="local")
        self.plugin._recorder.add({"time": 1000000 - 50, "bed": {"actual": 60.0, "target": 60.0}})
        self.clock.now = 1000000
        with self._allow():
            r = self._client().get("/export.csv?start=999000&end=1000000")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r.headers["Content-Disposition"])
        lines = r.get_data(as_text=True).strip().split("\r\n")
        self.assertEqual(lines[0], "time,sensor,actual,target,print,print_outcome")
        self.assertTrue(lines[1].endswith(",bed,60.0,60.0,'=evil.gcode,printing"), lines[1])


@unittest.skipUnless(HAVE_OCTOPRINT, "OctoPrint is not installed")
class CsvTests(unittest.TestCase):
    def test_fields_with_commas_and_quotes_are_quoted(self):
        from octoprint_temphistory import _csv_field
        self.assertEqual(_csv_field('a,"b"'), '"a,""b"""')
        self.assertEqual(_csv_field(-5.5), "-5.5")
        self.assertEqual(_csv_field("+cmd"), "'+cmd")
        self.assertEqual(_csv_field(None), "")


if __name__ == "__main__":
    unittest.main()
