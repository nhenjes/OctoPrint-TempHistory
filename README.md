# OctoPrint Temperature History

Keeps a history of your printer's temperatures and marks when each print started and stopped, so you can look back at the last hours, days or weeks and see what the nozzle and bed were doing during any print.

OctoPrint's own temperature graph only shows the last few minutes. This plugin records the same readings and keeps them.

## What it does

- **Records temperatures** for the nozzle, bed and any other sensor your printer reports, averaged over 10 seconds and kept for 30 days (both adjustable).
- **Tags every print**: start, stop, pauses, and how it ended: finished, cancelled (with how far it got), failed (with the reason), or interrupted if OctoPrint restarted during it.
- **Adds a History view to OctoPrint's Temperature tab**, behind a **Live | History** switch above the graph. Live is OctoPrint's usual graph; History is a chart for 6 hours, 24 hours, 3 days, 7 days or 30 days, or any dates you pick with **Custom…**. **◀ ▶** move the chart back or forward by its own length (the 3 days before, and so on). Click a print's band on the chart, or anywhere in its row in the table, to zoom to just that print (the print under the pointer is highlighted in both); **Back** returns to where you were. Each print is a numbered band from its start to its stop (orange if it was cancelled or failed), with a table of prints and their times below.
- **Exports CSV** with one row per reading and the print that was running at the time.
- **Provides a JSON endpoint** (`/plugin/temphistory/history?start=&end=&points=`) for other plugins and dashboards.

Only users allowed to see the printer's status can view the history.

## Requirements

- OctoPrint 1.11 or newer (including 2.0), on Python 3.7 or newer
- No extra Python packages. History is stored in a small SQLite database in the plugin's data folder.

## Setup

1. Install this plugin with Plugin Manager's **Get from URL**:
   `https://github.com/nhenjes/OctoPrint-TempHistory/archive/main.zip`

   Or from the command line, using the `pip` in OctoPrint's own environment, then restart OctoPrint. On OctoPi:

   ```
   ~/oprint/bin/pip install "https://github.com/nhenjes/OctoPrint-TempHistory/archive/main.zip"
   sudo service octoprint restart
   ```

2. Connect your printer. Recording starts as soon as OctoPrint receives temperatures.
3. Open the **Temperature** tab and click **History** above the graph. It remembers your choice in this browser.

Settings (**Settings → Temperature History**): how often readings are averaged (2–300 seconds, default 10), how many days to keep (default 30), and **Show as its own tab instead**, which puts the history in a separate **Temps** tab (reload the page after changing it). If your OctoPrint has more tabs than fit in one row, OctoPrint moves the last ones into the ☰ menu at the right end of the tab bar.

## Storage and SD card wear

Readings are averaged in memory and written to the database once a minute in a single batch, not on every update. With a nozzle and a bed at the default 10 seconds, that is a few kilobytes a minute while the printer is on, and nothing while it is off. This is a small fraction of what OctoPrint and the operating system already write. At the default settings, 30 days of continuous printing takes a few tens of megabytes.

## How it behaves

- **Printer off or disconnected:** nothing is recorded, and the chart leaves a gap.
- **Temperature tab not where the plugin expects it** (for example a theme or another plugin replaced it): the history shows in its own **Temps** tab instead. If OctoPrint's live graph is turned off, the Temperature tab shows only the history.
- **OctoPrint restarts during a print:** the print is marked *interrupted*, ending at the last reading taken during it.
- **A cancel followed by a failure:** OctoPrint can report both for the same print. The plugin keeps it as *cancelled*.

## License

AGPLv3.
