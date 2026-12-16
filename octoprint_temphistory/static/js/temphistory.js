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
    // Print numbers sit in their own row above the plot, so they never cover the
    // top temperature label.
    var TOP = 30;
    var BOTTOM = 20;
    // Print number labels: about this many pixels per character (11px bold), and
    // at least this much space between two labels.
    var CHAR_WIDTH = 7;
    var LABEL_SPACE = 6;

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

    function TempHistoryViewModel(parameters) {
        var self = this;
        self.loginState = parameters[0];
        self.access = parameters[1];

        // The permission the server checks. Not loginState.isUser(): that only means
        // "in the Users group", and an admin added from the command line isn't.
        self.canView = function () {
            var p = self.access.permissions && self.access.permissions.STATUS;
            return !!p && self.loginState.hasPermission(p);
        };

        self.ranges = [
            {label: "6 hours", seconds: 6 * 3600},
            {label: "24 hours", seconds: 86400},
            {label: "7 days", seconds: 7 * 86400},
            {label: "30 days", seconds: 30 * 86400}
        ];
        self.range = ko.observable(86400);
        self.loading = ko.observable(false);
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
        self.visible = false;
        self.timer = undefined;

        self.exportUrl = ko.pureComputed(function () {
            var end = Math.floor(Date.now() / 1000);
            return OctoPrint.getBaseUrl() + OctoPrint.getBlueprintUrl("temphistory") +
                "export.csv?start=" + (end - self.range()) + "&end=" + end;
        });

        self.setRange = function (seconds) {
            self.range(seconds);
            self.refresh();
        };

        self.refresh = function () {
            if (!self.canView()) return;
            var end = Math.floor(Date.now() / 1000);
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
                    self.loading(false);
                });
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
                    fill: bad ? BAND_BAD : BAND_OK
                });
                var result = OUTCOME_TEXT[p.outcome] || p.outcome;
                if (p.detail) result += " " + p.detail;
                if (p.pauses && p.pauses.length) {
                    result += " · paused " + p.pauses.length + (p.pauses.length === 1 ? " time" : " times");
                }
                prints.push({
                    number: i + 1,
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
                    // Over a few days, a date and time won't fit five times across.
                    label: k === 4 ? "Now" : span > 3 * 86400 ? self.formatDay(ts) : self.formatTime(ts, multiDay)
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
            self.chartLabel("Temperatures from " + self.formatTime(data.start, true) + " to now, with " +
                prints.length + (prints.length === 1 ? " print" : " prints") + " marked. The table below lists them.");
        };

        self.onAfterTabChange = function (current) {
            self.visible = current === "#tab_plugin_temphistory";
            if (self.visible) self.refresh();
        };

        // The tab can already be open when the page loads, before OctoPrint knows
        // who is logged in; load again once it does.
        self.onUserLoggedIn = function () {
            if (self.visible) self.refresh();
        };

        self.onStartupComplete = function () {
            if (self.visible) self.refresh();
            self.timer = setInterval(function () {
                if (self.visible && !document.hidden) self.refresh();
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
                if (self.visible) setTimeout(self.refresh, 1000);
            };
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: TempHistoryViewModel,
        dependencies: ["loginStateViewModel", "accessViewModel"],
        elements: ["#tab_plugin_temphistory"]
    });
});
