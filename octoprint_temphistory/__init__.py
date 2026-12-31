# coding=utf-8
from __future__ import absolute_import

__author__ = "Nate Henjes"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 Nate Henjes - Released under terms of the AGPLv3 License"

import datetime
import os
import time

import octoprint.plugin

from . import store as st

FLUSH_SECONDS = 60
PRUNE_SECONDS = 3600
MAX_RANGE_SECONDS = 400 * 86400
DAY = 86400

# A cancelled print can be followed by a PrintFailed event for the same print.
# Ignore a failure that arrives this soon after a cancel.
CANCEL_FAIL_WINDOW = 30

_END_EVENTS = {
    "PrintDone": st.OUTCOME_FINISHED,
    "PrintCancelled": st.OUTCOME_CANCELLED,
    "PrintFailed": st.OUTCOME_FAILED,
}


class TempHistoryPlugin(octoprint.plugin.StartupPlugin,
                        octoprint.plugin.ShutdownPlugin,
                        octoprint.plugin.SettingsPlugin,
                        octoprint.plugin.AssetPlugin,
                        octoprint.plugin.TemplatePlugin,
                        octoprint.plugin.EventHandlerPlugin,
                        octoprint.plugin.BlueprintPlugin):

    def __init__(self):
        self._store = None
        self._recorder = None
        self._callback = None
        self._timer = None
        self._current_print = None
        self._last_cancel = None  # (print_id, time)
        self._last_prune = 0
        self._clock = time.time

    # ---- lifecycle ----

    def get_settings_defaults(self):
        return dict(interval=st.INTERVAL_DEFAULT, retention_days=st.RETENTION_DEFAULT, own_tab=False)

    def get_settings_version(self):
        return 1

    def on_settings_migrate(self, target, current=None):
        pass

    def on_settings_save(self, data):
        octoprint.plugin.SettingsPlugin.on_settings_save(self, data)
        if self._recorder:
            self._recorder.set_interval(self._settings.get(["interval"]))
        self._last_prune = 0  # apply a shorter retention at the next tick

    def on_after_startup(self):
        path = os.path.join(self.get_plugin_data_folder(), "history.sqlite3")
        self._open(path)

        from octoprint.printer import PrinterCallback
        recorder = self._recorder

        class _Callback(PrinterCallback):
            def on_printer_add_temperature(self, data):
                recorder.add(data)

        self._callback = _Callback()
        self._printer.register_callback(self._callback)

        from octoprint.util import RepeatedTimer
        self._timer = RepeatedTimer(FLUSH_SECONDS, self._tick, daemon=True)
        self._timer.start()

    def _open(self, path):
        """Open the database and recover from an unclean stop. Separate for tests."""
        self._store = st.Store(path)
        self._recorder = st.Recorder(self._store, self._settings.get(["interval"]), clock=self._clock)
        closed = self._store.close_open_prints()
        if closed:
            self._logger.info("Marked {} print(s) left open by a restart as interrupted".format(closed))
        self._logger.info("Recording temperature history to {}".format(path))

    def on_shutdown(self):
        if self._timer:
            self._timer.cancel()
        if self._callback and self._printer:
            self._printer.unregister_callback(self._callback)
        if self._recorder:
            try:
                self._recorder.flush(include_current=True)
            except Exception:
                self._logger.exception("Could not save the last temperature readings")
        if self._store:
            self._store.close()
            self._store = None

    def _tick(self):
        try:
            self._recorder.flush()
            now = self._clock()
            if now - self._last_prune >= PRUNE_SECONDS:
                days = st.clamp_retention(self._settings.get(["retention_days"]))
                removed = self._store.prune(now - days * DAY)
                self._last_prune = now
                if removed:
                    self._logger.debug("Pruned {} samples older than {} days".format(removed, days))
        except Exception:
            self._logger.exception("Could not save temperature history")

    # ---- print start and stop ----

    def on_event(self, event, payload):
        if self._store is None:
            return
        payload = payload or {}
        now = self._clock()
        try:
            if event == "PrintStarted":
                if self._current_print is not None:
                    self._store.end_print(self._current_print, now, st.OUTCOME_INTERRUPTED)
                self._current_print = self._store.start_print(
                    now, payload.get("name"), payload.get("path"), payload.get("origin"))
            elif event == "PrintPaused" and self._current_print is not None:
                self._store.pause(self._current_print, now)
            elif event == "PrintResumed" and self._current_print is not None:
                self._store.resume(self._current_print, now)
            elif event in _END_EVENTS:
                self._end_print(event, payload, now)
        except Exception:
            self._logger.exception("Could not record {} in the temperature history".format(event))

    def _end_print(self, event, payload, now):
        outcome = _END_EVENTS[event]
        if self._current_print is None:
            return
        if outcome == st.OUTCOME_FAILED and self._last_cancel \
                and self._last_cancel[0] == self._current_print \
                and now - self._last_cancel[1] <= CANCEL_FAIL_WINDOW:
            return
        detail = None
        if outcome == st.OUTCOME_CANCELLED and payload.get("progress") is not None:
            detail = "at {}%".format(payload.get("progress"))
        elif outcome == st.OUTCOME_FAILED and payload.get("reason"):
            detail = str(payload.get("reason"))
        self._store.end_print(self._current_print, now, outcome, detail)
        if outcome == st.OUTCOME_CANCELLED:
            self._last_cancel = (self._current_print, now)
        self._current_print = None

    # ---- API: /plugin/temphistory/history and /export.csv ----

    def is_blueprint_csrf_protected(self):
        return True

    def _range(self):
        import flask
        now = int(self._clock())
        try:
            end = int(float(flask.request.args.get("end", now)))
            start = int(float(flask.request.args.get("start", end - DAY)))
        except ValueError:
            flask.abort(400, description="start and end must be Unix timestamps in seconds")
        if start >= end:
            flask.abort(400, description="start must be before end")
        start = max(start, end - MAX_RANGE_SECONDS)
        return start, end

    def _require_status(self):
        import flask
        from octoprint.access.permissions import Permissions
        if not Permissions.STATUS.can():
            flask.abort(403)
        if self._store is None:
            flask.abort(503, description="Temperature history is still starting up")

    @octoprint.plugin.BlueprintPlugin.route("/history", methods=["GET"])
    def api_history(self):
        import flask
        self._require_status()
        start, end = self._range()
        self._recorder.flush(include_current=True)
        points = st.clamp_points(flask.request.args.get("points"))
        series = self._store.series(start, end, points)
        return flask.jsonify(start=start, end=end, bucket=series["bucket"],
                             sensors=series["sensors"], prints=self._store.prints(start, end))

    @octoprint.plugin.BlueprintPlugin.route("/export.csv", methods=["GET"])
    def api_export(self):
        import flask
        self._require_status()
        start, end = self._range()
        self._recorder.flush(include_current=True)
        rows = self._store.samples(start, end)
        prints = self._store.prints(start, end)
        filename = "temperature-history-{}.csv".format(
            datetime.datetime.fromtimestamp(end).strftime("%Y%m%d-%H%M"))
        return flask.Response(
            csv_lines(rows, prints), mimetype="text/csv",
            headers={"Content-Disposition": 'attachment; filename="{}"'.format(filename)})

    # ---- UI ----

    def get_template_configs(self):
        return [
            dict(type="tab", name="Temps", custom_bindings=True),
            dict(type="settings", custom_bindings=False),
        ]

    def is_template_autoescaped(self):
        return True

    def get_assets(self):
        return dict(js=["js/temphistory.js"])

    # ---- Software update ----

    def get_update_information(self):
        return dict(
            temphistory=dict(
                displayName="Temperature History",
                displayVersion=self._plugin_version,
                type="github_release",
                user="nhenjes",
                repo="OctoPrint-TempHistory",
                current=self._plugin_version,
                pip="https://github.com/nhenjes/OctoPrint-TempHistory/archive/{target_version}.zip",
            )
        )


def _csv_field(value):
    """Quote a CSV field; neutralise leading = + - @ so spreadsheets don't run it as a formula."""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@") and not _is_number(text):
        text = "'" + text
    if any(ch in text for ch in (",", '"', "\n", "\r")):
        text = '"' + text.replace('"', '""') + '"'
    return text


def _is_number(text):
    try:
        float(text)
        return True
    except ValueError:
        return False


def csv_lines(rows, prints):
    """CSV text, one line per sample, with the print that was running (if any)."""
    yield "time,sensor,actual,target,print,print_outcome\r\n"
    spans = [(p["started"], p["ended"], p["name"], p["outcome"]) for p in prints]
    for ts, sensor, actual, target in rows:
        name = outcome = None
        for started, ended, pname, poutcome in spans:
            if started <= ts and (ended is None or ts <= ended):
                name, outcome = pname, poutcome
                break
        stamp = datetime.datetime.fromtimestamp(ts).isoformat()
        yield ",".join(_csv_field(v) for v in (stamp, sensor, actual, target, name, outcome)) + "\r\n"


__plugin_name__ = "Temperature History"
# OctoPrint can't read the author from a package built with pyproject.toml.
__plugin_author__ = __author__
__plugin_pythoncompat__ = ">=3.7,<4"


def __plugin_load__():
    global __plugin_implementation__
    __plugin_implementation__ = TempHistoryPlugin()

    global __plugin_hooks__
    __plugin_hooks__ = {
        "octoprint.plugin.softwareupdate.check_config": __plugin_implementation__.get_update_information
    }
