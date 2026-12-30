# Contributing to MyWhoosh2Garmin

Thanks for helping improve `mw2gc`!

## Development Setup

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

pip install -e ".[dev]"
```

## Running Tests

Tests run completely offline using synthetic FIT files, mocked MyWhoosh/Garmin clients, and Qt offscreen rendering:

```bash
# Windows PowerShell
$env:QT_QPA_PLATFORM="offscreen"
pytest -v

# macOS / Linux
QT_QPA_PLATFORM=offscreen pytest -v
```

## Project Layout

- `src/mw2gc/config.py` — Configuration schema, `DEVICE_PRESETS`, paths, and OS keyring storage.
- `src/mw2gc/mywhoosh_client.py` — MyWhoosh Cloud API client wrapper.
- `src/mw2gc/fit_spoofer.py` — Binary `.fit` metadata rewriter and session/lap average backfill.
- `src/mw2gc/garmin_uploader.py` — Garmin Connect token auth, activity listing, and upload wrapper.
- `src/mw2gc/state_db.py` — SQLite idempotency ledger and lookback calculation.
- `src/mw2gc/sync_service.py` — Pipeline orchestration and summary statistics.
- `src/mw2gc/gui.py` — PySide6 warm-green desktop GUI and dialogs.
- `src/mw2gc/cli.py` — Typer CLI commands.

## Adding a Garmin Device Preset

1. Look up the numeric product ID in `fit_tool.profile.profile_type.GarminProduct`.
2. Add an entry to `DEVICE_PRESETS` in `src/mw2gc/config.py`.
3. Add a unit test in `tests/test_fit_spoofer.py` verifying the rewritten `garmin_product` ID.
