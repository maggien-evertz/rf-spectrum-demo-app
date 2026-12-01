# RF Spectrum Monitor (standalone) — maintainer notes

Standalone copy of eVISR's RF pages (RF Spectrum, Waterfall & Signal Analyzer,
Equipment Test) plus a local Incidents list. Not connected to eVISR in any way,
and not in the eVISR git repo.

## Layout

| Path | What |
|---|---|
| `START.bat` | Runs `python\python.exe app\server.py`; args pass through (`--port`, `--host`, `--no-browser`). |
| `python\` | Embeddable CPython 3.14.2 (python.org) with numpy, requests, flask and waitress in `Lib\site-packages`. `python314._pth` adds `Lib\site-packages` and `..\app` to the path. |
| `app\server.py` | Flask app served by waitress on port 8090 (no login). Starts `spectrum_monitor.py` as a child process. |
| `app\*_core.py`, `app\spectrum_monitor.py` | Copied from eVISR. Changes: the monitor posts to `/api/...` instead of `/evisr/api/...`, the analyzer session name, the monitor docstring, and a faster live view: display-only full-span sweeps use `DISPLAY_AVERAGES` (1), the trace/waterfall show a ~1 s sliding mean (`DISPLAY_SMOOTH_*`), `FULL_MIN_INTERVAL_S` is 0.25 with `FULL_ROWS` 1440, and the full waterfall is saved as a small per-sweep tail file plus the whole history every 5 s (`merge_tail`, also used by `server.py`). |
| `app\recording_core.py` | New (not from eVISR): band recordings. The monitor sweeps the chosen span and appends each sweep to `data\recordings\<id>.bin` (float64 time + int16 centi-dBm per point; row count = file size ÷ row size) with metadata in `<id>.json`. Started/stopped via `data\recording_command.json`, live status in `data\recording_state.json`. An equipment test pre-empts it; a recording faster than one sweep per 5 s (`SHARE_INTERVAL_S`) pauses the waterfall focus and signal analyzer, a slower one shares. Records the spectrum only: the 7881SA API has no raw IQ/audio. |
| `app\analysis_core.py` | New: the Analysis tools' maths and validation. The monitor runs one-off jobs from `data\analysis_job.json` (channel power / OBW / ACPR, the unit's ACE carrier extraction via `/api/decimator/ace/`, mask learning) and writes `analysis_result.json`; A/B "lab" sweeps from `analysis_lab.json` (keep-alive like the focus); limit masks (`masks.json`, own peak-detector sweep each, incident via `POST /api/spectrum/event`, 10 min cooldown per mask); carrier watch (`carriers.json`, demodulator SNR/lock checks, incident after 2 failures); occupancy counts by hour and date from every analysed sweep (`occupancy.json`); analyzer health from getStatus once a minute (`analyzer_health.json`). Analyzer settings the unit accepts (checked on the unit, from its GUI's JSON schema): detector Normal/Peak, `rbwMode: Manual` with RBW 1 Hz-15 MHz, attenuation 0-45 dB, averages up to 256, optimization Speed/Spurious. The licence reports 1 RF port, so there is no cross-pol or multi-input tool. |
| `app\blindscan_core.py` | New: blind scan. The band (up to 3000 MHz) is cut into 200 MHz spans overlapping by 70 MHz; each span gets ACE (`/api/decimator/ace/`) plus a sweep for the plot. Carriers cut by an inner span edge are left to the neighbour and duplicates merged. Then each carrier is demodulated: symbol rate = ACE width / (1 + roll-off), tried as DVB-S2 (20%) then DVB-S (35%) with a QPSK coding, and once locked re-run with the unit's own symbol-rate/frequency error applied (refine). Lock counts only with SNR >= 6 dB and frequency error < SR/4 (the unit "locks" on noise). One analyzer call per monitor step, interleaved with monitoring like Carrier watch. Command `data\blindscan_command.json`, state `data\blindscan_state.json` (`/api/analysis/blindscan`, keeps 1024 symbols per locked carrier). Tests: `tests\test_blindscan_core.py`. |
| `app\web\` | Built frontend (output of `npm run build`). |
| `app\tests\` | eVISR's Python unit tests for the core modules (`..\python\python.exe -m unittest discover tests` from `app\`). |
| `defaults\` | `spectrum.json` and `rftest_profiles.json`, copied into `data\` on first run. |
| `data\` | Runtime state (created on first run). Delete it to reset. |
| `source\frontend\` | Vue 3 + Vite source for `app\web\`. |

## Rebuilding the web pages

```powershell
cd source\frontend
$env:NODE_OPTIONS = "--use-system-ca"   # Evertz Artifactory certificate
npm install
npm run test:unit -- --run
npm run build                            # writes ..\..\app\web
```

`npm run dev` serves on :5174 and proxies `/api` to a running `START.bat` (:8090).

## What differs from eVISR's frontend

- Shell: new `App.vue`, `router`, `SideMenu.vue` (seven links + an active-incident
  badge; Wall display and Settings in the footer) and a simplified `DashboardContent.vue`. No login, map, PrimeVue or Janus.
- Icons: only insite-ui's `<icon>` component is registered (Font Awesome Pro, same
  icons as eVISR). Importing the whole insite-ui plugin fails to build here because
  it needs packages it doesn't declare.
- Stores call `/api/...`, not `/evisr/api/...`.
- `SpectrumSettings.vue` has a "Connect to analyzer at" field and Connect button,
  because each install talks to a different analyzer. The analyzer's own IP change
  is the same as in eVISR. User assignment and map coordinates were removed.
- `components/spectrum/SpectrumChart.vue` keeps a steady power axis (widens at once, tightens after a
  minute) instead of re-scaling every sweep, which made the trace look like the noise floor was jumping.
- Moved installs: `server.py` `_fresh_start_if_moved()` keeps `data/computer.json` (Windows MachineGuid);
  if the data belongs to another computer it is moved to `data_archive/<old name>-<time>/` and the
  defaults are re-seeded. Data without the marker is adopted (pre-existing installs keep their data).
- One monitor: it holds `data/spectrum_monitor.lock` (msvcrt lock) for its life; `server.py` checks that
  lock (`spectrum_core.monitor_running()`) instead of the state file's age, so reopening START.bat right
  after closing its window starts the monitor again. The monitor is also put in a kill-on-close job object
  (`_end_with_this_process`), so it never outlives the server.
- Saved baseline: tagged with the analyzer's serial (`unit`, from getStatus). The monitor writes a
  `connecting` state at start and only reports/uses the baseline once that same unit has answered this
  session (re-checked after every analyzer error); another serial or an untagged baseline is relearned.
- `pages/Settings.vue` (side-menu footer, `/settings?section=…`) is new: one page with a
  section per tab. Shared settings go to the server (`spectrum.json`, including the new
  `display` live-view block, and `data\rftest_defaults.json` via `/api/rftest/defaults`);
  per-browser ones (waterfall display, clock/units, incident refresh + sound) live in
  `stores/prefsStore.js`. `SpectrumSettings.vue` has an `inline` mode for it; the RF
  Spectrum page's Settings button links there instead of opening the side panel.
- `pages/Recordings.vue` ("Band Recorder", `/recordings`), `components/recordings/RecordingPlayer.vue`,
  `stores/recordingsStore.js` and `utils/recording.js` are new. The player reuses `WaterfallView.vue`
  (new `traceLabel` prop) and fetches rows in 200-row chunks around the playhead
  (`/api/recordings/<id>/rows`), the timeline from `/overview`, and the CSV from `/export.csv`.
  `?lo=&hi=&name=` prefills the form (Waterfall selection "Record this band", incident row icon);
  `?play=<id>&t=<s>` opens a recording at a moment.
- `pages/Analysis.vue` (`/analysis?tab=measure|carriers|masks|occupancy|lab|health`) with
  `components/analysis/*` (own canvas `TracePlot.vue`), `pages/Report.vue` (`/report`, printable),
  `pages/Wall.vue` (`/wall`, route `meta.bare` hides the side menu in `App.vue`; panels chosen from the "Show" menu (saved in `rfdemo.wall.prefs`) and resized
  by dragging the splitter bars, saved as fractions in `localStorage` `rfdemo.wall.layout`) and
  `stores/analysisStore.js` are new; shared look in `assets/styles/tools.css` (scoped under `.tools`).
  `utils/identify.js` (signal "looks like" hints, used on the Waterfall selection, incidents,
  carrier finder, occupancy, report) and `utils/compare.js` (reference trace, shared by the Waterfall
  page and the recording player via localStorage; `WaterfallView.vue` has a `reference` prop).
- `utils/constellationAnalysis.js` (new, tests in `__tests__/constellationAnalysis.spec.js`): fits the ideal
  QPSK/8PSK/16APSK/32APSK constellation (DVB-S2 ring ratios per code rate) to the demodulator's symbols
  (power normalise, coarse rotation search, decision-directed complex gain) and measures MER/EVM (TR 101 290),
  phase/amplitude error, tangential vs radial error, I/Q gain imbalance, quadrature error, origin offset and
  per-ring radius ratio/phase (APSK compression, AM/PM), plus link margin against the EN 302 307 / EN 300 421
  QEF Es/N0 and modulation detection (highest order whose points are all used). Shown in the
  `SignalAnalyzer.vue` "Constellation Analysis" panel; `ConstellationView.vue` has an `ideal` overlay prop.
- `components/analysis/BlindScanPanel.vue` (Analysis tab `blindscan`) and `MiniConstellation.vue`: scan form
  (saved in `rfdemo.analysis.blindscan`), progress, spectrum with carriers, results table, per-carrier
  constellation analysis and best DVB-S2 MODCOD, CSV export, Open in Signal Analyzer, Add to Carrier Watch.
- `pages/Incidents.vue` + `stores/incidentsStore.js` are new. They replace eVISR's
  Incident Monitor, backed by `data\incidents.json`.

## Pulling in later eVISR changes

The spectrum pages, components, stores and utils were copied from
`evisr-dashboard/src` on 2026-11-27, and the Python modules from the eVISR repo root.
Copy updated files over, re-apply the small edits listed above (`/evisr/api` →
`/api`, the "START.bat" wording in the pages' "monitor isn't running" banners),
then run the tests and rebuild.

## Building the zip to send

Send the folder without `source\frontend\node_modules` and without `data\`.
`source\` is optional for people who only run the demo.
