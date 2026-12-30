/*
 * Temperature History: chart of recorded temperatures with each print shown
 * as a numbered band from its start to its stop.
 */
$(function () {
    var SENSOR_STYLES = {
        tool0: {label: "Nozzle", color: "#B4480F", dash: ""},
        tool1: {label: "Nozzle 2", color: "#7A3E9D", dash: "8 3"},
        bed: {label: "Bed", color: "#1F5FBF", dash: "5 3"},
        chamber: {label: "Chamber", color: "#2E6B3F", dash: "2 3"}
    };
    var OUTCOME_TEXT = {
        printing: "Printing",
        finished: "Finished",
        cancelled: "Cancelled",
        failed: "Failed",
        interrupted: "Interrupted (OctoPrint restarted)"
    };
    var BAND_OK = "rgba(22, 23, 26, 0.08)";
    var BAND_BAD = "rgba(180, 72, 15, 0.16)";
    // the same bands, darker, for the print under the pointer or the table row hovered
    var BAND_OK_HOVER = "rgba(22, 23, 26, 0.18)";
    var BAND_BAD_HOVER = "rgba(180, 72, 15, 0.32)";
    // Print numbers sit in their own row above the plot, so they never cover the
    // top temperature label.
    var TOP = 30;
    var BOTTOM = 20;
    // Print number labels: about this many pixels per character (11px bold), and
    // at least this much space between two labels.
    var CHAR_WIDTH = 7;
    var LABEL_SPACE = 6;

    // Index of the point in pts (sorted [ts, ...] rows) nearest to ts, or -1.
    function nearest(pts, ts) {
        if (!pts || !pts.length) return -1;
        var lo = 0, hi = pts.length - 1;
        while (hi - lo > 1) {
            var mid = (lo + hi) >> 1;
            if (pts[mid][0] < ts) lo = mid; else hi = mid;
        }
        return Math.abs(pts[lo][0] - ts) <= Math.abs(pts[hi][0] - ts) ? lo : hi;
    }

    function duration(seconds) {
        var minutes = Math.round(seconds / 60);
        if (minutes < 60) return minutes + " min";
        var hours = Math.floor(minutes / 60), rest = minutes % 60;
        return hours + " h" + (rest ? " " + rest + " min" : "");
    }

    function degrees(value) {
        return value === null || value === undefined ? "–" : value.toFixed(1) + "°C";
    }

    function labelText(g) {
        return g.first === g.last ? String(g.first) : g.first + "–" + g.last;
    }

    function placeLabel(g, width) {
        var half = (labelText(g).length * CHAR_WIDTH) / 2;
        var x = Math.min(width - half, Math.max(half, (g.from + g.to) / 2));
        return {x: x, left: x - half, right: x + half, text: labelText(g)};
    }

    function mergeLabels(groups, width) {
        var merged = true;
        while (merged && groups.length > 1) {
            merged = false;
            for (var i = 1; i < groups.length; i++) {
                if (placeLabel(groups[i], width).left < placeLabel(groups[i - 1], width).right + LABEL_SPACE) {
                    groups[i - 1] = {first: groups[i - 1].first, last: groups[i].last,
                                     from: groups[i - 1].from, to: groups[i].to};
                    groups.splice(i, 1);
                    merged = true;
                    break;
                }
            }
        }
        return groups.map(function (g) {
            var p = placeLabel(g, width);
            return {x: p.x, text: p.text};
        });
    }

    var MODE_KEY = "temphistory.mode";

    function pad2(n) {
        return (n < 10 ? "0" : "") + n;
    }

    // Unix seconds to the "YYYY-MM-DDTHH:MM" local time a datetime-local field uses.
    function toLocalInput(ts) {
        var d = new Date(ts * 1000);
        return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()) +
            "T" + pad2(d.getHours()) + ":" + pad2(d.getMinutes());
    }

    function fromLocalInput(value) {
        var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value || "");
        if (!m) return null;
        return Math.floor(new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]).getTime() / 1000);
    }

    function readMode() {
        try {
            return window.localStorage.getItem(MODE_KEY) === "history" ? "history" : "live";
        } catch (e) {
            return "live";
        }
    }

    function saveMode(mode) {
        try {
            window.localStorage.setItem(MODE_KEY, mode);
        } catch (e) {
            // private browsing or storage turned off: the choice just isn't remembered
        }
    }

    function TempHistoryViewModel(parameters) {
        var self = this;
        self.loginState = parameters[0];
        self.access = parameters[1];
        self.settings = parameters[2];
        self.temperature = parameters[3];

        // The permission the server checks. Not loginState.isUser(): that only means
        // "in the Users group", and an admin added from the command line isn't.
        self.canView = function () {
            var p = self.access.permissions && self.access.permissions.STATUS;
            return !!p && self.loginState.hasPermission(p);
        };

        self.ranges = [
            {label: "6 hours", seconds: 6 * 3600},
            {label: "24 hours", seconds: 86400},
            {label: "3 days", seconds: 3 * 86400},
            {label: "7 days", seconds: 7 * 86400},
            {label: "30 days", seconds: 30 * 86400}
        ];
        self.range = ko.observable(86400);
        self.loading = ko.observable(false);
        // False until the first answer arrives, so the chart says "Loading" rather
        // than "nothing recorded" (or nothing at all) while the first request runs.
        self.loaded = ko.observable(false);
        self.error = ko.observable("");
        self.width = ko.observable(900);
        self.height = 300;

        self.legend = ko.observableArray([]);
        self.lines = ko.observableArray([]);
        self.bands = ko.observableArray([]);
        self.bandLabels = ko.observableArray([]);
        self.plotTop = TOP;
        self.plotBottom = BOTTOM;
        self.gridLines = ko.observableArray([]);
        self.timeLabels = ko.observableArray([]);
        self.prints = ko.observableArray([]);
        self.hasData = ko.observable(false);
        self.chartLabel = ko.observable("Temperature history");
        self.lastData = null;
        // The reading under the pointer (or chosen with the arrow keys), or null.
        self.hover = ko.observable(null);
        self.view = null;
        self.visible = false;
        // Where the chart lives: "temperature" (moved into OctoPrint's Temperature
        // tab, with a Live | History switch) or "tab" (its own Temps tab).
        self.placement = "tab";
        self.currentTab = undefined;
        self.hasLiveGraph = ko.observable(false);
        self.mode = ko.observable(readMode());
        self.showLive = function () { self.setMode("live"); };
        self.showHistory = function () { self.setMode("history"); };
        self.timer = undefined;

        // The window shown is the `range` seconds up to `endAt`, or up to now when
        // endAt is null. Only a window that ends now refreshes itself.
        self.endAt = ko.observable(null);
        // True for a window picked with From/To or by zooming to a print, which
        // doesn't match one of the range buttons.
        self.custom = ko.observable(false);
        // The print zoomed to: {number, name, back}, where back is the window to return to.
        self.zoom = ko.observable(null);
        self.isLive = ko.pureComputed(function () { return self.endAt() === null; });

        // The print highlighted on the chart and in the table: the table row the
        // pointer is over, else the one under the chart's readout. Only while
        // clicking would zoom to it.
        self.rowHover = ko.observable(null);
        self.highlighted = ko.pureComputed(function () {
            if (self.zoom()) return null;
            if (self.rowHover() !== null) return self.rowHover();
            var h = self.hover();
            return h && h.zoomHint ? h.printNumber : null;
        });
        self.onRowEnter = function (row) { self.rowHover(row.number); return true; };
        self.onRowLeave = function () { self.rowHover(null); return true; };
        self.onRowKey = function (row, event) {
            if (event.key === "Enter" || event.key === " ") {
                self.zoomToPrint(row);
                return false;
            }
            return true;
        };

        self.windowEnd = function () {
            return self.endAt() === null ? Math.floor(Date.now() / 1000) : self.endAt();
        };
        self.windowStart = function () {
            return self.windowEnd() - self.range();
        };

        self.isPreset = function (seconds) {
            return !self.custom() && self.range() === seconds;
        };

        self.rangeLabel = ko.pureComputed(function () {
            var r = _.find(self.ranges, function (r) { return r.seconds === self.range(); });
            return r ? r.label : "";
        });

        // The dates shown, for any window that doesn't simply end now.
        self.windowText = ko.pureComputed(function () {
            if (self.isLive() && !self.custom()) return "";
            var end = self.windowEnd(), start = end - self.range();
            return self.formatTime(start, true) + " – " + (self.isLive() ? "now" : self.formatTime(end, true));
        });

        self.emptyText = ko.pureComputed(function () {
            if (self.isLive() && !self.custom()) {
                return "Nothing recorded in the last " + self.rangeLabel() + ". The printer was off or not connected.";
            }
            return "Nothing recorded from " + self.windowText().replace(" – ", " to ") + ". The printer was off or not connected.";
        });

        // The next longer range, offered when this one has nothing in it.
        self.longerRange = ko.pureComputed(function () {
            if (!self.isLive() || self.custom()) return null;
            return _.find(self.ranges, function (r) { return r.seconds > self.range(); }) || null;
        });

        self.showWindow = function (seconds, endAt, custom) {
            var now = Math.floor(Date.now() / 1000);
            self.range(Math.max(60, Math.round(seconds)));
            // a window reaching to within a minute of now just follows now
            self.endAt(endAt === null || endAt >= now - 60 ? null : Math.round(endAt));
            self.custom(!!custom);
            self.hover(null);
            self.refresh();
        };

        // ◀ and ▶ move the window by its own length.
        self.stepBack = function () {
            self.zoom(null);
            self.showWindow(self.range(), self.windowEnd() - self.range(), self.custom());
        };
        self.stepForward = function () {
            if (self.isLive()) return;
            self.zoom(null);
            self.showWindow(self.range(), self.windowEnd() + self.range(), self.custom());
        };

        // Zoom to one print, with a little time either side so its start and end show.
        self.zoomToPrint = function (p) {
            if (!p) return;
            var now = Math.floor(Date.now() / 1000);
            var ended = p.ended === null || p.ended === undefined ? now : p.ended;
            var margin = Math.max(120, Math.round((ended - p.started) * 0.05));
            var back = self.zoom() ? self.zoom().back
                                   : {range: self.range(), endAt: self.endAt(), custom: self.custom()};
            self.rowHover(null);
            self.zoom({number: p.number, name: p.name, back: back});
            self.showWindow(ended - p.started + 2 * margin, ended + margin, true);
        };

        self.unzoom = function () {
            var z = self.zoom();
            if (!z) return;
            self.zoom(null);
            self.showWindow(z.back.range, z.back.endAt, z.back.custom);
        };

        // From / To fields for any window.
        self.customOpen = ko.observable(false);
        self.customFrom = ko.observable("");
        self.customTo = ko.observable("");
        self.customError = ko.observable("");

        self.openCustom = function () {
            var end = self.windowEnd();
            self.customFrom(toLocalInput(end - self.range()));
            self.customTo(toLocalInput(end));
            self.customError("");
            self.customOpen(!self.customOpen());
        };

        self.applyCustom = function () {
            var from = fromLocalInput(self.customFrom()), to = fromLocalInput(self.customTo());
            if (from === null || to === null) {
                self.customError("Enter both a start and an end.");
                return;
            }
            if (from >= to) {
                self.customError("The start must be before the end.");
                return;
            }
            self.customError("");
            self.customOpen(false);
            self.zoom(null);
            self.showWindow(to - from, to, true);
        };

        self.showLonger = function () {
            var r = self.longerRange();
            if (r) self.setRange(r.seconds);
        };

        self.exportUrl = ko.pureComputed(function () {
            self.endAt();
            var end = self.windowEnd();
            return OctoPrint.getBaseUrl() + OctoPrint.getBlueprintUrl("temphistory") +
                "export.csv?start=" + (end - self.range()) + "&end=" + end;
        });

        self.setRange = function (seconds) {
            self.zoom(null);
            self.customOpen(false);
            self.showWindow(seconds, null, false);
        };

        self.refresh = function () {
            if (!self.canView()) return;
            var end = self.windowEnd();
            var el = document.querySelector("#temphistory .temphistory-chart");
            if (el && el.clientWidth) self.width(el.clientWidth);
            self.loading(true);
            OctoPrint.getWithQuery(OctoPrint.getBlueprintUrl("temphistory") + "history", {
                start: end - self.range(),
                end: end,
                points: Math.max(100, Math.min(1500, Math.round(self.width())))
            })
                .done(function (data) {
                    self.error("");
                    self.lastData = data;
                    self.render(data);
                })
                .fail(function (xhr) {
                    self.error("Could not load the temperature history (" + (xhr && xhr.status) + ").");
                })
                .always(function () {
                    self.loaded(true);
                    self.loading(false);
                });
        };

        self.formatWeekdayTime = function (ts) {
            return new Date(ts * 1000).toLocaleString([], {weekday: "short", hour: "numeric", minute: "2-digit"});
        };

        self.formatDay = function (ts) {
            return new Date(ts * 1000).toLocaleDateString([], {weekday: "short", month: "numeric", day: "numeric"});
        };

        self.formatTime = function (ts, withDay) {
            var d = new Date(ts * 1000);
            var time = d.toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
            if (!withDay) return time;
            return d.toLocaleDateString([], {weekday: "short", month: "numeric", day: "numeric"}) + " " + time;
        };

        self.render = function (data) {
            var w = self.width(), h = self.height;
            var span = Math.max(1, data.end - data.start);
            var x = function (ts) {
                return Math.round(((ts - data.start) / span) * w * 10) / 10;
            };

            var maxTemp = 0;
            var names = Object.keys(data.sensors).sort();
            names.forEach(function (name) {
                data.sensors[name].forEach(function (p) {
                    if (p[1] > maxTemp) maxTemp = p[1];
                });
            });
            var top = Math.max(100, Math.ceil((maxTemp + 10) / 50) * 50);
            var y = function (t) {
                return Math.round((TOP + (1 - t / top) * (h - TOP - BOTTOM)) * 10) / 10;
            };

            var grid = [];
            for (var t = 0; t <= top; t += top > 200 ? 100 : 50) {
                grid.push({y: y(t), label: t + "°C"});
            }

            // A gap longer than three buckets (printer off or disconnected) breaks the line.
            var gap = Math.max(3 * data.bucket, 60);
            var lines = [], legend = [];
            names.forEach(function (name) {
                var style = SENSOR_STYLES[name] || {label: name, color: "#555555", dash: "1 2"};
                var points = [], last = null;
                data.sensors[name].forEach(function (p) {
                    if (last !== null && p[0] - last > gap && points.length) {
                        lines.push({points: points.join(" "), color: style.color, dash: style.dash});
                        points = [];
                    }
                    points.push(x(p[0]) + "," + y(p[1]));
                    last = p[0];
                });
                if (points.length) lines.push({points: points.join(" "), color: style.color, dash: style.dash});
                legend.push({label: style.label, color: style.color, dash: style.dash});
            });

            var multiDay = span > 86400;
            var now = Math.floor(Date.now() / 1000);
            var bands = [], prints = [];
            data.prints.forEach(function (p, i) {
                var started = Math.max(p.started, data.start);
                var ended = Math.min(p.ended === null ? now : p.ended, data.end);
                var bad = ["cancelled", "failed", "interrupted"].indexOf(p.outcome) >= 0;
                bands.push({
                    number: i + 1,
                    x: x(started),
                    w: Math.max(3, x(ended) - x(started)),
                    fill: bad ? BAND_BAD : BAND_OK,
                    hoverFill: bad ? BAND_BAD_HOVER : BAND_OK_HOVER
                });
                var result = OUTCOME_TEXT[p.outcome] || p.outcome;
                if (p.detail) result += " " + p.detail;
                if (p.pauses && p.pauses.length) {
                    result += " · paused " + p.pauses.length + (p.pauses.length === 1 ? " time" : " times");
                }
                prints.push({
                    number: i + 1,
                    started: p.started,
                    ended: p.ended,
                    name: p.name || "(unknown file)",
                    path: p.path || "",
                    startedText: self.formatTime(p.started, true),
                    endedText: p.ended === null ? "still printing" : self.formatTime(p.ended, true),
                    resultText: result
                });
            });

            // Prints started minutes apart would put their numbers on top of each other,
            // so neighbouring numbers that would touch are merged into one label ("2–5").
            var bandLabels = mergeLabels(bands.map(function (b) {
                return {first: b.number, last: b.number, from: b.x + b.w / 2, to: b.x + b.w / 2};
            }), w);

            var labels = [];
            for (var k = 0; k <= 4; k++) {
                var ts = data.start + (span * k) / 4;
                labels.push({
                    x: Math.round((w * k) / 4),
                    anchor: k === 0 ? "start" : k === 4 ? "end" : "middle",
                    // Over a couple of days or more, a date and time won't fit five times across.
                    label: k === 4 && self.isLive() ? "Now"
                         : span >= 2 * 86400 ? self.formatDay(ts)
                         : span > 86400 ? self.formatWeekdayTime(ts)
                         : self.formatTime(ts, false)
                });
            }

            self.gridLines(grid);
            self.lines(lines);
            self.legend(legend);
            self.bands(bands);
            self.bandLabels(bandLabels);
            self.timeLabels(labels);
            self.prints(prints);
            self.hasData(names.length > 0);

            self.view = {
                data: data, names: names, w: w, x: x, y: y, span: span, gap: gap,
                multiDay: multiDay, now: now,
                printList: data.prints.map(function (p, i) {
                    return {number: i + 1, name: p.name || "(unknown file)", started: p.started,
                            ended: p.ended === null ? now : p.ended, running: p.ended === null};
                })
            };
            var held = self.hover();
            if (held) self.showAt(held.ts); else self.hover(null);
            self.chartLabel("Temperatures from " + self.formatTime(data.start, true) + " to " +
                (self.isLive() ? "now" : self.formatTime(data.end, true)) + ", with " +
                prints.length + (prints.length === 1 ? " print" : " prints") + " marked. The table below lists them. " +
                "Use the left and right arrow keys to read the temperatures at a time, and Enter to zoom to the print there.");
        };

        // ---- hover readout ----

        self.showAt = function (ts) {
            var v = self.view;
            if (!v || !v.names.length) return self.hover(null);
            // Readings share bucket times across sensors: snap to the nearest one.
            var snap = null;
            v.names.forEach(function (name) {
                var pts = v.data.sensors[name], i = nearest(pts, ts);
                if (i >= 0 && (snap === null || Math.abs(pts[i][0] - ts) < Math.abs(snap - ts))) snap = pts[i][0];
            });
            if (snap === null || Math.abs(snap - ts) > v.gap) return self.hover(null);
            var rows = [], dots = [];
            v.names.forEach(function (name) {
                var style = SENSOR_STYLES[name] || {label: name, color: "#555555", dash: "1 2"};
                var pts = v.data.sensors[name], i = nearest(pts, snap);
                if (i < 0 || Math.abs(pts[i][0] - snap) > v.data.bucket / 2) return;
                var actual = pts[i][1], target = pts[i][2];
                rows.push({
                    label: style.label, color: style.color, dash: style.dash,
                    value: degrees(actual),
                    target: target ? "target " + Math.round(target) + "°C" : ""
                });
                if (actual !== null) dots.push({cx: v.x(snap), cy: v.y(actual), color: style.color});
            });
            var during = v.printList.filter(function (p) { return p.started <= snap && snap <= p.ended; });
            var cx = v.x(snap);
            self.hover({
                ts: snap,
                x: cx,
                timeText: self.formatTime(snap, v.multiDay),
                // Over long ranges each point averages several readings; say so.
                averageText: v.data.bucket >= 60 ? "average over " + duration(v.data.bucket) : "",
                rows: rows,
                dots: dots,
                printText: during.length ? "Print " + during[during.length - 1].number + ": " +
                    during[during.length - 1].name : "",
                zoomHint: during.length > 0 && !self.zoom() && self.lastPointerType !== "touch",
                printNumber: during.length ? during[during.length - 1].number : null,
                // Keep the box inside the chart: to the left of the line on the right half.
                flip: cx > v.w / 2
            });
        };

        self.timeAtPointer = function (event) {
            var v = self.view, svg = event.currentTarget;
            if (!v || !svg) return null;
            var rect = svg.getBoundingClientRect();
            if (!rect.width) return null;
            var px = ((event.clientX - rect.left) / rect.width) * v.w;
            return v.data.start + (Math.max(0, Math.min(v.w, px)) / v.w) * v.span;
        };

        // The print running at a time on the chart, or null.
        self.printAt = function (ts) {
            var v = self.view;
            if (!v) return null;
            var during = v.printList.filter(function (p) { return p.started <= ts && ts <= p.ended; });
            if (!during.length) return null;
            var p = during[during.length - 1];
            return {number: p.number, name: p.name, started: p.started, ended: p.running ? null : p.ended};
        };

        // A click on a print's band zooms to it. Not on touch screens, where a tap
        // is how the readout is shown; there the prints table below is used instead.
        self.onChartClick = function (data, event) {
            if (self.lastPointerType === "touch") return true;
            var ts = self.timeAtPointer(event);
            var p = ts === null ? null : self.printAt(ts);
            if (p && !self.zoom()) self.zoomToPrint(p);
            return true;
        };

        self.onPointer = function (data, event) {
            self.lastPointerType = event.pointerType;
            var ts = self.timeAtPointer(event);
            if (ts !== null) self.showAt(ts);
            return true;
        };

        self.onPointerLeave = function () {
            if (document.activeElement !== document.querySelector("#temphistory .temphistory-chart")) {
                self.hover(null);
            }
            return true;
        };

        // Left/right step one reading, Home/End jump to the ends, Escape hides the readout.
        self.onKey = function (data, event) {
            var v = self.view;
            if (!v) return true;
            var key = event.key, held = self.hover();
            var current = held ? held.ts : v.data.end;
            if (key === "ArrowLeft" || key === "ArrowRight") {
                var step = v.data.bucket * (key === "ArrowLeft" ? -1 : 1);
                self.showAt(Math.max(v.data.start, Math.min(v.data.end, current + step)));
            } else if (key === "Home") {
                self.showAt(v.data.start);
            } else if (key === "End") {
                self.showAt(v.data.end);
            } else if (key === "Enter") {
                var p = held ? self.printAt(held.ts) : null;
                if (!p || self.zoom()) return true;
                self.zoomToPrint(p);
            } else if (key === "Escape") {
                self.hover(null);
            } else {
                return true;
            }
            return false;
        };

        self.onFocus = function () {
            if (!self.hover() && self.view) self.showAt(self.view.data.end);
            return true;
        };

        self.onBlur = function () {
            self.hover(null);
            return true;
        };

        self.tooltipStyle = ko.pureComputed(function () {
            var h = self.hover(), v = self.view;
            if (!h || !v) return {};
            var pct = (h.x / v.w) * 100;
            return h.flip ? {right: "calc(" + (100 - pct) + "% + 12px)", left: "auto"}
                          : {left: "calc(" + pct + "% + 12px)", right: "auto"};
        });

        self.isShown = function () {
            if (self.placement === "temperature") {
                return self.currentTab === "#temp" && self.mode() === "history";
            }
            return self.currentTab === "#tab_plugin_temphistory";
        };

        self.onAfterTabChange = function (current) {
            self.currentTab = current;
            self.visible = self.isShown();
            if (self.visible) self.refresh();
        };

        self.setMode = function (mode) {
            if (self.placement !== "temperature" || !self.hasLiveGraph()) mode = "history";
            self.mode(mode);
            saveMode(mode);
            self.applyMode();
            self.visible = self.isShown();
            if (self.visible) self.refresh();
        };

        // Shows either OctoPrint's live graph or the history in the Temperature tab.
        // The live graph is collapsed rather than hidden: its plotting library can't
        // draw into an element with no width, which display: none would give it.
        self.applyMode = function () {
            if (self.placement !== "temperature") return;
            var history = self.mode() === "history";
            var graphRow = $("#temperature-graph").closest(".row-fluid");
            graphRow.toggleClass("temphistory-collapsed", history);
            // the wrench menu above the graph only has options for the live graph
            graphRow.prev(".row-fluid").children(".dropdown").toggle(!history);
            $("#temphistory").toggle(history);
            if (!history && self.temperature && self.temperature.initOrUpdate) {
                setTimeout(self.temperature.initOrUpdate, 0);
            }
        };

        // OctoPrint has no slot for plugins inside its Temperature tab, so the chart
        // is moved there once every view model is bound (moving it earlier would let
        // the Temperature tab's own bindings run over it). If the tab isn't where it
        // is expected, the chart stays in its own Temps tab.
        self.moveIntoTemperatureTab = function () {
            var ownTab = self.settings.settings.plugins.temphistory.own_tab;
            var temp = $("#temp");
            var chart = $("#temphistory");
            if ((ownTab && ownTab()) || !temp.length || !chart.length) return false;

            var graphRow = $("#temperature-graph").closest(".row-fluid");
            self.hasLiveGraph(graphRow.length > 0);
            var toggle = $("#temphistory_mode").detach();
            if (graphRow.length) {
                // on the same row as OctoPrint's wrench menu, if it's there
                var menuRow = graphRow.prev(".row-fluid");
                if (menuRow.length) menuRow.prepend(toggle);
                else graphRow.before(toggle);
                graphRow.after(chart);
                toggle.show();
            } else {
                // The live graph is turned off in OctoPrint's settings: just the history.
                temp.prepend(chart);
            }
            $("#tab_plugin_temphistory_link").hide();
            self.placement = "temperature";
            if (!self.hasLiveGraph()) self.mode("history");
            self.applyMode();
            // let OctoPrint's tab bar re-check which tabs fit now that one is gone
            $(window).trigger("resize");
            return true;
        };

        self.onAllBound = function () {
            self.moveIntoTemperatureTab();
            self.currentTab = OctoPrint.coreui.selectedTab;
            self.visible = self.isShown();
        };

        // The tab can already be open when the page loads, before OctoPrint knows
        // who is logged in; load again once it does.
        self.onUserLoggedIn = function () {
            if (self.visible) self.refresh();
        };

        self.onStartupComplete = function () {
            if (self.visible) self.refresh();
            self.timer = setInterval(function () {
                if (self.visible && !document.hidden && self.isLive()) self.refresh();
            }, 60000);
            $(window).on("resize", _.debounce(function () {
                if (self.visible && self.lastData) {
                    var el = document.querySelector("#temphistory .temphistory-chart");
                    if (el && el.clientWidth) {
                        self.width(el.clientWidth);
                        self.render(self.lastData);
                    }
                }
            }, 250));
        };

        self.onEventPrintStarted = self.onEventPrintDone = self.onEventPrintFailed =
            self.onEventPrintCancelled = function () {
                if (self.visible && self.isLive()) setTimeout(self.refresh, 1000);
            };
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: TempHistoryViewModel,
        dependencies: ["loginStateViewModel", "accessViewModel", "settingsViewModel", "temperatureViewModel"],
        elements: ["#tab_plugin_temphistory"]
    });
});
