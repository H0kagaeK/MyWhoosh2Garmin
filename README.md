<p align="center">
  <img src="assets/logo.png" alt="MyWhoosh2Garmin Logo" width="96" />
</p>

# MyWhoosh2Garmin (`mw2gc`)

A desktop app and CLI that automatically pulls your un-uploaded **MyWhoosh** rides, rewrites their `.fit` device headers to look like a genuine **Garmin** device, and uploads them to **Garmin Connect** — replacing the tedious manual workflow of downloading `.fit` files, running them through FitFileChanger on the web, and importing them one by one.

---

## Who This Is For

- **MyWhoosh indoor cyclists** (riding on Windows, macOS, iPad, Apple TV, or Android) who use **Garmin Connect** as their primary training log.
- Athletes who want MyWhoosh rides to count toward **Garmin Exercise Load, Training Effect (Aerobic/Anaerobic), Recovery Time, and Training Status** without dual-recording every indoor session on a watch or bike computer.
- Users who want a **quick 2-minute on-demand workflow**: open the app, fetch rides not yet on Garmin, click **Spoof & Upload**, and review the summary popup.

### Who This Is *Not* For (Prerequisites & Limitations)
- **No Heart Rate or Power data:** Garmin's physiological engine requires **both** continuous Heart Rate and Power streams in the `.fit` file to compute Training Load. Rides missing either stream will still upload, but Training Load will be `0` (the app warns you if either is missing).
- **No Garmin device on your account:** While spoofing unlocks Exercise Load and Training Effect upon upload, **Training Status** and **Physio TrueUp** typically require at least one real Garmin watch or cycling computer linked to your Garmin Connect account.
- **Expecting official API guarantees:** Neither MyWhoosh nor Garmin Connect offers an official personal sync API for this use case. See [Drawbacks & Troubleshooting](#drawbacks--troubleshooting) below.

---

## How It Works

```mermaid
flowchart LR
    A["MyWhoosh Cloud\n(mywhoosh-api-client)"] -->|"1. Fetch recent rides"| B["Cross-Check\nLocal SQLite + Garmin Connect"]
    B -->|"2. Filter out already-uploaded rides"| C["FIT Spoofer (fit-tool)\nRewrite file_id, file_creator, device_info\n+ Backfill averages + Recompute CRC"]
    C -->|"3. Upload via cached OAuth tokens"| D["Garmin Connect\n(garminconnect + curl_cffi)"]
    D -->|"4. Show summary popup"| E["Upload Summary\nCounts, Distance, Time, Garmin IDs"]
```

1. **Harvest from MyWhoosh Cloud:** Authenticates via `mywhoosh-api-client` (with persistent session caching) so it works regardless of which device you run MyWhoosh on (Windows PC, iPad, Apple TV, or Android).
2. **Detect Un-uploaded Rides:** Checks both its local SQLite ledger and your recent Garmin Connect activity history (matching start timestamps within ±3 minutes) so rides you previously uploaded manually are hidden unless you toggle **Show rides already on Garmin**.
3. **Rewrite FIT Device Metadata & Sanitize Telemetry:** Uses `fit-tool` to clone messages into clean, CRC-valid `.fit` files:
   - Updates `FileIdMessage` (`manufacturer = 1`, selected Garmin `product` ID, `serial_number` / Unit ID).
   - Updates or inserts `FileCreatorMessage` (`software_version`, `hardware_version`) and primary `DeviceInfoMessage` (`device_index = 0`) while keeping paired HR/power sensors intact.
   - Backfills missing or zeroed `avg_power`, `max_power`, `avg_heart_rate`, `max_heart_rate`, and `total_work` on `SessionMessage` and `LapMessage` from raw record samples.
4. **Upload Idempotently:** Uses `garminconnect` (v0.3+ with `curl_cffi` TLS impersonation) and cached OAuth tokens so background/repeated runs don't spam Garmin's SSO endpoint.

> **Note on Device Name in Garmin Connect:** Even when spoofing as an **Edge 1040** (or another preset), Garmin Connect may display your own registered primary watch/device (for example, a **Vivoactive 4S**) on the activity card. That is normal Physio TrueUp attribution—the key goal is that **Training Load, Training Effect, and Training Status** populate properly.

---

## Supported Garmin Device Profiles

Choose from built-in presets in **Accounts & Settings**, or select **Custom Garmin Product ID** to supply any FIT SDK product integer:

- **Edge:** Edge 1040 (`3843`, default), Edge 1030 Plus (`3570`), Edge 1050 (`4440`), Edge 540 (`4061`), Edge 840 (`4062`)
- **Vivoactive:** Vivoactive 6 (`4625`), Vivoactive 5 (`4426`), Vivoactive 4 (`3225`), Vivoactive 4S (`3224`), Vivoactive 3 (`2700`)
- **Forerunner & Fenix:** Forerunner 265 (`4257`), Forerunner 965 (`4315`), Fenix 7 (`3906`), Fenix 8 (`4536`)
- **Custom:** Any Garmin Product ID (`1–65535`) + optional real 10-digit Unit ID (`serial_number`)

---

## Installation

### Option A: Standalone Windows `.exe` (Easiest — No Python Required)
1. Download `MyWhoosh2Garmin.exe` from the [GitHub Releases](https://github.com/H0kagaeK/MyWhoosh2Garmin/releases) page.
2. Double-click `MyWhoosh2Garmin.exe` to launch the app.

### Option B: Run From Source on Windows
1. Install **Python 3.12+** from [python.org](https://www.python.org/downloads/) (check **"Add Python to PATH"**).
2. Clone or download this repository, then double-click `setup_windows.bat` to create `.venv` and install dependencies.
3. Double-click `Launch_MyWhoosh2Garmin.bat` whenever you want to open the app.

### Option C: macOS / Linux / Developer Install
```bash
git clone https://github.com/H0kagaeK/MyWhoosh2Garmin.git
cd MyWhoosh2Garmin
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -e .
mw2gc gui
```

---

## Quick 2-Minute Workflow

1. **First-time Login (Accounts & Settings):**
   - Enter your **MyWhoosh** email/password and click **Login MyWhoosh**. *(On your first login from a new device name, MyWhoosh emails a **Device Trust** approval link—click it, then click **Login MyWhoosh** again.)*
   - Enter your **Garmin Connect** email/password and click **Login Garmin** *(enter your MFA code in the popup if enabled)*.
   - Credentials are saved securely in your OS keyring (Windows Credential Manager), and session tokens are cached locally under `%LOCALAPPDATA%\mw2gc\sessions\` (or `~/.config/mw2gc/sessions/`). Once connected, the Accounts drawer auto-collapses on future launches.
2. **Welcome-Back Sync Prompt:**
   - Every time you open the app, it checks how long it has been since your last sync/open and asks how many days of rides to pull (pre-filled with the elapsed days + buffer, plus quick-pick buttons).
3. **Spoof & Upload:**
   - Review the un-uploaded rides list, adjust the day stepper if needed, and click **Spoof & Upload Selected to Garmin**.
   - An **Upload Summary Popup** appears showing overall status, **Uploaded / Duplicates / Failed** counts, **Total Distance**, **Total Time**, per-ride Garmin Activity IDs, and a direct button to open Garmin Connect.

---

## CLI Usage

Every feature is also available from the command line (`mw2gc`):

```powershell
# Launch the desktop GUI
mw2gc gui

# Rewrite a standalone .fit file offline (e.g., as Edge 1040, Vivoactive 5, or custom ID)
mw2gc spoof ride.fit -o ride_spoofed.fit --device edge_1040
mw2gc spoof ride.fit --device vivoactive_5
mw2gc spoof ride.fit --product-id 3224

# Inspect FIT metadata and HR/power counts
mw2gc inspect ride_spoofed.fit

# Interactive CLI setup, auth, and sync
mw2gc init
mw2gc auth all
mw2gc sync --dry-run
mw2gc sync
```

---

## Drawbacks & Troubleshooting

- **MyWhoosh Device Trust Email:** Triggered once when registering a new session file. Approve the email link from MyWhoosh and click **Login MyWhoosh** again.
- **Garmin Rate Limiting (`429`) / Cloudflare:** Background/automated calls strictly use cached OAuth tokens and never hammer Garmin's SSO login endpoint. If tokens expire, click **Login Garmin** inside the app once to refresh them.
- **Duplicate Rides on Strava / Intervals.icu:** If MyWhoosh already auto-syncs to Strava and Garmin Connect *also* auto-pushes rides to Strava, every bridged ride will appear twice on Strava unless you disable one direction.
- **Unofficial API Disclaimer:** Both `mywhoosh-api-client` and `garminconnect` interact with unofficial web/mobile endpoints that may change if either platform updates its backend. Use strictly for your own personal activity data.

---

## Building the Windows `.exe` Locally

```bat
build_windows_exe.bat
```

Outputs `dist\MyWhoosh2Garmin.exe` using `mw2gc.spec`.

## License

MIT License — Copyright (c) 2026 Bryan Michalak. See [LICENSE](LICENSE).
