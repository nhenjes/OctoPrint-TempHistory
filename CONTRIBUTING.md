# Contributing

Thanks for helping improve Temperature History. Bug reports, reports from different printers and pull requests are all welcome.

## Why `main` must always be release-ready

OctoPrint's Plugin Manager installs this plugin from `archive/main.zip`. **Anyone installing it fresh gets whatever is on `main` at that moment**, not the latest release. Existing users only update from tagged GitHub releases.

So `main` is protected: changes land only through pull requests that pass the tests, and nothing half-finished is merged.

## Reporting a problem

Open an [issue](https://github.com/nhenjes/OctoPrint-TempHistory/issues) and include:

- your printer, OctoPrint and plugin versions, and your operating system
- OctoPrint's log with DEBUG logging enabled for `octoprint.plugins.temphistory`
- if the chart looks wrong, a CSV export of the time range (from the tab's **Export CSV** button)

**Security issues:** please don't open a public issue. Use GitHub's [private vulnerability reporting](https://github.com/nhenjes/OctoPrint-TempHistory/security/advisories/new) instead.

## Making a change

1. Fork the repository and create a branch from `main` (for example `fix-timeout-handling`).
2. Make your change. Keep pull requests focused on one thing.
3. Add or update tests in `tests/` for anything that changes behavior.
4. Run the tests (see below) and make sure they pass.
5. Open a pull request against `main`. Describe what changed and why, and how you tested it, especially with a real printer.

The automated tests run on every pull request and must pass before it can be merged.

## Running the tests

The tests use a temporary database and never touch a printer.

Quick run (the storage and recording tests; the plugin tests are skipped without OctoPrint):

```
python3 -m unittest discover -s tests
```

Full run against real OctoPrint (this is what CI does):

```
python3 -m venv .venv
.venv/bin/pip install "OctoPrint>=2.0"
.venv/bin/python -m unittest discover -s tests
```

OctoPrint 2.0 supports Python 3.9–3.13. Use one of those versions for the full run.

### Testing in a real OctoPrint

Before releasing, install the plugin in a real OctoPrint and check that:

- OctoPrint's log shows `Recording temperature history to …` and no errors from the plugin
- with the printer connected, the **Temperature history** tab shows readings after a minute or two
- a short print shows up as a band and in the table with the right start, stop and result, including a cancelled one

## Releasing (maintainer)

1. Merge the release-ready changes into `main` through a pull request.
2. Bump `plugin_version` in `setup.py` in that pull request.
3. After merging, tag the release on `main` **without a `v` prefix** (OctoPrint's updater downloads `archive/<tag>.zip`):

   ```
   git tag -a 0.1.1 -m "0.1.1"
   git push origin 0.1.1
   ```

4. Create a GitHub release for the tag with notes on what changed. OctoPrint's Software Update finds new versions through GitHub releases.
5. Release tags are protected and can't be moved or deleted. If a release is broken, publish a new fixed version and mark the broken one in its release notes.

## Code of conduct

Be respectful and constructive. This project follows the [OctoPrint Code of Conduct](https://octoprint.org/conduct/).
