"""RF spectrum monitor -- the one process that talks to the 7881SA.

In the standalone RF Spectrum demo, server.py starts this as a child process
(START.bat -> server.py -> spectrum_monitor.py), so exactly one process drives
the analyzer; the web server only reads and writes files.

Contract with server.py (all files in SPECTRUM_DIR, default: this directory):
  spectrum.json           config -- written by server.py (UI), only read here
  spectrum_baseline.json  learned baseline -- written here
  spectrum_state.json     live status for the UI -- written here every sweep
  incidents               POST {server_url}/api/spectrum/alert with the
                          shared monitor_token; server.py stays the only writer
                          of incidents.json

Equipment tests (rftest_core.py) run here too, because this is the one process
allowed to drive the analyzer:
  rftest_command.json     start/cancel -- written by server.py, read here
  rftest_state.json       the running test's live view -- written here
  results                 POST {server_url}/api/rftest/result (same token);
                          server.py stores them
While a test runs its narrow sweeps go between the monitoring sweeps, and the
anomaly detector ignores the test's bands so the transmitter under test never
raises an unauthorized-signal incident.

Waterfall (waterfall_core.py): every monitoring sweep also becomes a row of the
full-span waterfall; while a focus request is live (spectrum_focus.json,
renewed by the page) fast narrow sweeps of that span fill the focus waterfall
between monitoring sweeps. An equipment test pre-empts focus sweeps.

When nothing else wants the analyzer, full-span sweeps run back to back (one
per waterfall_core.FULL_MIN_INTERVAL_S at most) so the trace and waterfall move
live. Only one sweep per scan.interval_s feeds the baseline learner and the
anomaly detector, so detection timing is the same as before; the others are
display-only and use the faster 'display' settings.

Signal analyzer (demod_core.py): while a demod request is live
(spectrum_demod.json, renewed by the page) the unit's DVB-S/S2 demodulator runs
in turns with monitoring sweeps. Each analysis holds the analyzer ~4.5 s, so it
pre-empts focus sweeps; an equipment test pre-empts it.

Band recordings (recording_core.py): recording_command.json starts/stops one;
its narrow sweeps are appended to recordings/<id>.bin between monitoring
sweeps, and it keeps going with no page open. An equipment test pre-empts it;
a fast one (interval < SHARE_INTERVAL_S) pauses focus and the signal analyzer.
"""
import os
import signal
import sys
import time
from collections import deque
from datetime import datetime, timezone

import numpy as np
import requests

import analysis_core as ac
import cfar_core as cf
import blindscan_core as bs
import demod_core as dm
import recording_core as rc
import rftest_core as rt
import waterfall_core as wf
import spectrum_core as sc

_running = True

# Live view settings (config 'display', Settings page):
#   averages       for the display-only full-span sweeps (the back-to-back ones
#                  the learner/detector skip). 1 sweeps ~2x faster than 5 on
#                  the 7881SA; the sweeps detection consumes keep scan.averages.
#   smooth_sweeps  the trace and full-span waterfall show the mean (in dB) of
#                  this many recent sweeps: updated every sweep, about as quiet
#                  as more averages. Also limited to smooth_window_s() so no
#                  smear builds up when sweeps are spread out (focus, test,
#                  analyzer running). Detection consumes the raw sweeps.
DISPLAY_SMOOTH_MAX = 10
MASK_INCIDENT_COOLDOWN_S = 600.0   # one mask incident per mask per 10 min


def smooth_window_s(n):
    # ~0.27 s between display sweeps; 4 sweeps -> 1.1 s.
    return (n - 1) * 0.3 + 0.2


def _stop(*_):
    global _running
    _running = False


def log(msg):
    print(f'{datetime.now().isoformat(timespec="seconds")} [spectrum] {msg}', flush=True)


class Monitor:
    def __init__(self):
        self.cfg = sc.load_config()
        self.client = None
        self.client_key = None
        self.baseline = sc.read_json(sc.BASELINE_PATH)
        # The saved baseline is only trusted (shown, used for detection) once
        # the analyzer it was learned on has answered in this session: it is
        # tagged with that unit's serial number. Until then -- no analyzer, a
        # different one, or a data folder copied from another computer -- the
        # pages show no baseline.
        self.baseline_ok_for = None   # client_key the baseline was confirmed against
        self._unit = None
        self._unit_for = None
        self.detector = None
        self.learner = None
        self.pending_alerts = []
        prev = sc.read_json(sc.STATE_PATH) or {}
        self.history = list(prev.get('history') or [])[-sc.HISTORY_LIMIT:]
        # A clear requested while the monitor was down still applies at start.
        self.history_cleared_id = prev.get('history_cleared_id')
        self._last_status = None
        self.last_error = None
        self.consecutive_errors = 0
        self.last_sweep = None
        self._smooth = deque(maxlen=DISPLAY_SMOOTH_MAX)   # (t, power) on one grid
        self._smooth_key = None
        self.sweep_ms = None
        self.sweeps_total = 0
        # equipment tests
        self.test = None
        self.rejected = None      # the last start command refused, for the page to show
        self.test_handled = None          # id of the finished test already logged/queued
        self.test_ignore_until = 0.0
        self.test_errors = 0
        self.pending_results = []
        self.next_result_try = 0.0
        self.next_monitor_at = 0.0
        self._live_written = 0.0
        live = sc.read_json(rt.LIVE_PATH) or {}
        self.last_command_id = live.get('last_command_id')
        self._command_mtime = self._command_stamp()
        # waterfall
        self.wf_full = wf.WaterfallBuffer(wf.FULL_PATH, wf.FULL_ROWS, cols=wf.FULL_COLS,
                                          tail_path=wf.FULL_TAIL_PATH, tail_rows=wf.FULL_TAIL_ROWS)
        self.wf_focus = wf.WaterfallBuffer(wf.FOCUS_PATH, wf.FOCUS_ROWS)
        self.focus_key = None
        self.focus_error = None
        self.focus_sweep_ms = None
        self.last_analysed_at = 0.0
        # CFAR (cfar_core.py): signals in the last analysed sweep
        self.cfar = None              # summary for the page
        self.cfar_threshold = None    # downsampled threshold, for the chart
        self.cfar_grid = None         # (start, delta, n) it belongs to
        self.cfar_mask = None         # full-resolution hits, for confirm mode
        self.cfar_gen = 0             # bumped on every new CFAR threshold
        self.detector_gen = 0         # bumped on every new anomaly detector
        self.lines = {'base': {'rev': 0, 'key': None}, 'cfar': {'rev': 0, 'key': None}}       # start time of the last sweep the learner/detector consumed
        # signal analyzer
        self.demod_caps = None            # dict once known; False if the unit has no demodulator
        self.caps_for = None              # client key the capabilities were read with
        self.caps_retry_at = 0.0
        self.demod_key = None
        self.demod_error = None
        self.demod_ms = None
        self.demod_latest = None
        self.demod_series = []
        prev_demod = sc.read_json(dm.STATE_PATH) or {}
        self.demod_seq = int(((prev_demod.get('latest') or {}).get('seq')) or 0)
        self.demod_paused_note = None
        # band recording
        self.rec = None
        self.rec_rejected = None
        self.rec_last = None              # {id, name, reason, at} of the last one to end
        self._rec_written = 0.0
        prev_rec = sc.read_json(rc.LIVE_PATH) or {}
        self.rec_command_id = prev_rec.get('last_command_id')
        # analysis tools (analysis_core.py)
        self.job_handled = (sc.read_json(ac.JOB_RESULT_PATH) or {}).get('id')
        self.lab_key = None
        self.lab_turn = 'a'
        self.lab_state = {}
        self.occupancy = ac.Occupancy()
        self.masks = []
        self.carriers = []
        self._list_mtimes = {}
        self.mask_rt = {}                 # mask id -> runtime (next_at, streak, clean, breached, ...)
        prev_car = sc.read_json(ac.CARRIERS_STATE_PATH) or {}
        self.carrier_rt = {k: dict(v, next_at=0.0) for k, v in (prev_car.get('carriers') or {}).items()}
        self.pending_events = []
        # blind scan (blindscan_core.py)
        self.scan = None
        self.scan_command_id = (sc.read_json(bs.COMMAND_PATH) or {}).get('id')
        self.health_at = 0.0
        self.health_error = None
        for rec_id in rc.finalize_orphans():
            log(f'recording {rec_id} closed (it was still open when the monitor last stopped)')
        self._write_rec_state(force=True)

    # -------------------------------------------------------------- setup

    def _client(self):
        c = self.cfg
        ext = bool(c['reference']['external'])
        key = (c['host'], c['username'], c['password'], c['verify_tls'], ext)
        if key != self.client_key:
            self.client = sc.SpectrumAnalyzerClient(c['host'], c['username'], c['password'],
                                                    verify_tls=c['verify_tls'],
                                                    reference_external=ext)
            self.client_key = key
        att = self.cfg['scan'].get('attenuation_db')
        self.client.attenuation = None if att is None else int(att)
        return self.client

    def _scan_settings(self):
        # Part of the baseline's identity: a baseline learned at another
        # attenuation (or with auto) has a different noise floor.
        att = self.cfg['scan'].get('attenuation_db')
        return {'points': int(self.cfg['scan']['points']),
                'averages': int(self.cfg['scan']['averages']),
                'attenuation_db': 'auto' if att is None else int(att)}

    def _baseline_valid(self):
        b = self.baseline
        if not b or b.get('scan') != self._scan_settings():
            return False
        requested = sc.parse_iso(self.cfg.get('baseline_requested_at'))
        created = sc.parse_iso(b.get('created_at'))
        return not (requested and created and requested > created)

    def _baseline_confirmed(self):
        return self.baseline_ok_for is not None and self.baseline_ok_for == self.client_key

    def _unit_id(self):
        """Serial number of the connected analyzer (read once per connection),
        or None if the unit can't be asked right now."""
        if self._unit_for != self.client_key or self._unit is None:
            try:
                st = self._client().status()
            except sc.AnalyzerError as e:
                log(f'cannot read the analyzer serial number: {e}')
                return None
            serial = (st.get('unit') or {}).get('serialNumber')
            if isinstance(serial, dict):
                serial = serial.get('value')
            self._unit = f'serial:{serial}' if serial not in (None, '') else f'host:{self.cfg["host"]}'
            self._unit_for = self.client_key
        return self._unit

    def _start_learning(self, reason):
        log(f'learning a new baseline ({reason}): {self.cfg["baseline"]["sweeps"]} sweeps')
        self.learner = sc.BaselineLearner(self.cfg['baseline']['sweeps'], self._scan_settings())
        self.detector = None
        self._event({'type': 'baseline_started', 'reason': reason})

    def _build_detector(self):
        self.detector = sc.AnomalyDetector(self.baseline, self.cfg['detection'],
                                           self.cfg.get('ignore_ranges_mhz'))
        self._detector_key = self._detection_key()
        self.detector_gen += 1

    def _detection_key(self):
        return (repr(sorted(self.cfg['detection'].items())), repr(self.cfg.get('ignore_ranges_mhz')))

    # --------------------------------------------------------------- events

    def _event(self, ev):
        ev = dict(ev)
        ev.setdefault('at', sc.utc_now_iso())
        self.history.append(ev)
        self.history = self.history[-sc.HISTORY_LIMIT:]

    def _alert_payload(self, track):
        return {'track': track, 'location': self.cfg['location'],
                'analyzer_host': self.cfg['host']}

    def _flush_alerts(self):
        if not self.pending_alerts:
            return
        url = self.cfg['server_url'].rstrip('/') + '/api/spectrum/alert'
        headers = {'X-Spectrum-Token': self.cfg['monitor_token']}
        still = []
        for payload in self.pending_alerts:
            try:
                r = requests.post(url, json=payload, headers=headers, timeout=10)
                body = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
                if r.ok and body.get('success'):
                    alert_id = (body.get('alert') or {}).get('id')
                    log(f'alert #{alert_id} raised for {payload["track"]["center_mhz"]} MHz')
                    for ev in reversed(self.history):
                        if ev.get('type') == 'confirmed' and ev['track']['id'] == payload['track']['id']:
                            ev['alert_id'] = alert_id
                            break
                    continue
                log(f'alert POST rejected: HTTP {r.status_code} {body or r.text[:200]}')
            except requests.RequestException as e:
                log(f'alert POST failed, will retry: {e}')
            still.append(payload)
        self.pending_alerts = still

    # ----------------------------------------------------------------- loop

    def step(self):
        self.cfg = sc.load_config()
        self._poll_command()
        self._poll_rec_command()
        self._poll_history_clear()
        self._poll_scan_command()
        self._flush_results()
        self._flush_events()
        self._refresh_caps()
        self._refresh_health()
        self._reload_lists()
        if self.rec is not None:
            reason = self.rec.should_stop(time.time())
            if reason:
                self._rec_done(reason)
        if self.test is not None and not self.test.finished:
            if self.rec is not None:
                self._write_rec_state()       # shows the recording as paused
            if time.time() >= self.next_monitor_at:
                delay = self._monitor_step()
                self.next_monitor_at = time.time() + delay
                return 0.0
            return self._test_step()
        # A measurement someone just asked for: a few seconds at most.
        job = self._pending_job()
        if job is not None:
            return self._run_job(job)
        # Limit masks: one short sweep each, every interval_s.
        mask = self._mask_due()
        if mask is not None:
            if time.time() >= self.next_monitor_at:
                delay = self._monitor_step()
                self.next_monitor_at = time.time() + delay
                return 0.0
            return self._mask_step(mask)
        if self.rec is not None:
            wait = self.rec.wait_s(time.time())
            if wait <= 0 or self.rec.fast:
                if time.time() >= self.next_monitor_at:
                    delay = self._monitor_step()
                    self.next_monitor_at = time.time() + delay
                    return 0.0
                if self.rec.fast:
                    self._note_demod_paused()
                return self._rec_step() if wait <= 0 else min(wait, max(0.0, self.next_monitor_at - time.time()))
            # A slow recording shares: everything else runs in between, but
            # never past the recording's next sweep.
            return min(self._step_others(), self.rec.wait_s(time.time()))
        return self._step_others()

    def _step_others(self):
        delay = self._step_others_inner()
        # Never sleep past the next mask check.
        nxt = min((rt['next_at'] for m in self.masks if m['enabled']
                   for rt in [self.mask_rt.get(m['id'])] if rt), default=None)
        if nxt is not None:
            delay = min(delay, max(0.0, nxt - time.time()))
        return delay

    def _step_others_inner(self):
        demod = dm.read_request()
        if demod is not None:
            if time.time() >= self.next_monitor_at:
                delay = self._monitor_step()
                self.next_monitor_at = time.time() + delay
                return 0.0
            return self._demod_step(demod)
        if self.demod_key is not None:
            log('signal analyzer stopped (request lapsed)')
            self.demod_key = None
            self._write_demod_state()
        lab = ac.read_lab_request()
        if lab is not None:
            if time.time() >= self.next_monitor_at:
                delay = self._monitor_step()
                self.next_monitor_at = time.time() + delay
                return 0.0
            return self._lab_step(lab)
        if self.lab_key is not None:
            log('analyzer lab ended (request lapsed)')
            self.lab_key = None
        if self.scan is not None and self.scan.status in ('finding', 'demodulating') \
                and not (self.rec is not None and self.rec.fast):
            if time.time() >= self.next_monitor_at:
                delay = self._monitor_step()
                self.next_monitor_at = time.time() + delay
                return 0.0
            return self._scan_step()
        carrier = self._carrier_due() if demod is None else None
        if carrier is not None:
            if time.time() >= self.next_monitor_at:
                delay = self._monitor_step()
                self.next_monitor_at = time.time() + delay
                return 0.0
            return self._carrier_step(carrier)
        focus = wf.read_focus_request()
        if focus is not None:
            if time.time() >= self.next_monitor_at:
                delay = self._monitor_step()
                self.next_monitor_at = time.time() + delay
                return 0.0
            return self._focus_step(focus)
        if self.focus_key is not None:
            log('waterfall focus ended (request lapsed)')
            self.focus_key = None
            self.wf_focus.save()
        t0 = time.time()
        delay = self._monitor_step()
        self.next_monitor_at = time.time() + delay
        # Nothing else wants the analyzer: keep sweeping for the live view
        # (_monitor_step decides which of these sweeps detection consumes).
        if self.cfg['enabled'] and self.consecutive_errors == 0:
            delay = min(delay, max(0.0, wf.FULL_MIN_INTERVAL_S - (time.time() - t0)))
        return delay

    def _monitor_step(self):
        if not self.cfg['enabled']:
            self._write_state('disabled')
            return 2.0

        if self.learner is None and not self._baseline_valid():
            reason = 'requested' if self.baseline else 'no baseline yet'
            if self.baseline and self.baseline.get('scan') != self._scan_settings():
                reason = 'scan settings changed'
            self._start_learning(reason)

        t0 = time.time()
        client = self._client()
        limits_before = client.limits
        # Decided before sweeping so display-only sweeps can use fewer averages.
        # Spacing is measured start to start, one analysed sweep per interval_s.
        interval = float(self.cfg['scan']['interval_s'])
        analyse = t0 - self.last_analysed_at >= interval * 0.9
        settings = self._scan_settings()
        if not analyse:
            settings['averages'] = min(settings['averages'], int(self.cfg['display']['averages']))
        try:
            start, delta, power = client.sweep(settings['points'], settings['averages'])
        except sc.AnalyzerError as e:
            self.consecutive_errors += 1
            if str(e) != self.last_error:
                log(str(e))
            self.last_error = str(e)
            # Whatever answers next may be a different unit: check it again.
            self.baseline_ok_for = None
            self._unit_for = None
            self._write_state('error')
            return min(30.0, float(self.cfg['scan']['interval_s']) * 2 ** min(self.consecutive_errors, 4))
        if client.limits != limits_before:
            # This sweep went out on the built-in span guess and the unit has
            # only now reported its real limits (first sweep after a start, or
            # a different analyzer). Its grid isn't the real one: fed onward it
            # would throw the baseline away (a 5 min relearn on every restart,
            # seen with the 1.5 MHz-capable unit) and wipe the waterfall history.
            log('analyzer span limits learned; repeating the first sweep on them')
            return 0.0
        now = time.time()
        self.sweep_ms = round((now - t0) * 1000)
        self.consecutive_errors = 0
        self.last_error = None
        shown = self._smoothed(start, delta, power, now)
        self.last_sweep = (start, delta, shown, now)
        self.sweeps_total += 1
        self.wf_full.add(start, delta, shown, now)
        try:
            self.wf_full.save_tail()
            self.wf_full.save(wf.FULL_SAVE_INTERVAL_S)
        except OSError as e:
            log(f'cannot write {wf.FULL_PATH}: {e}')

        # Display-only sweep: the extra back-to-back sweeps exist for the live
        # view. Feeding them to the learner/detector would shrink every
        # sweep-counted window (baseline length, window_sweeps) by the same
        # factor and change what the configured detection settings mean.
        if not analyse:
            self._write_state('learning' if self.learner is not None
                              else 'monitoring' if self._baseline_confirmed() else 'connecting')
            return max(0.0, interval - (time.time() - t0))
        self.last_analysed_at = t0
        self._cfar_step(start, delta, power)

        if self.learner is not None:
            if self.learner.add(start, delta, power):
                self.baseline = self.learner.finish(self.cfg['detection']['baseline_percentile'])
                self.baseline['unit'] = self._unit_id()
                self.baseline['host'] = self.cfg['host']
                sc.write_json_atomic(sc.BASELINE_PATH, self.baseline)
                self.baseline_ok_for = self.client_key
                self.learner = None
                self._build_detector()
                log(f'baseline learned: {self.baseline["grid"]["n"]} bins, '
                    f'noise floor {self.baseline["noise_floor_dbm"]} dBm')
                self._event({'type': 'baseline_learned', 'sweeps': self.baseline['sweeps'],
                             'noise_floor_dbm': self.baseline['noise_floor_dbm']})
            self._write_state('learning')
        else:
            if not self._baseline_confirmed():
                unit = self._unit_id()
                if unit is None:
                    self._write_state('connecting')
                    return float(self.cfg['scan']['interval_s'])
                if self.baseline.get('unit') != unit:
                    self._start_learning('saved baseline is from a different analyzer'
                                         if self.baseline.get('unit') else 'saved baseline has no analyzer tag')
                    self._write_state('learning')
                    return float(self.cfg['scan']['interval_s'])
                self.baseline_ok_for = self.client_key
                log(f'saved baseline matches this analyzer ({unit}); using it')
            if self.detector is None or self._detector_key != self._detection_key():
                self._build_detector()
            if not self.detector.matches_grid(start, delta, power.size):
                self._start_learning('analyzer frequency grid changed')
                self._write_state('learning')
                return float(self.cfg['scan']['interval_s'])
            self.detector.set_extra_ignore(self._test_ignore())
            cs = cf.settings_of(self.cfg)
            self.detector.require = self.cfar_mask if (cs['enabled'] and cs['confirm_anomalies']) else None
            events, _ = self.detector.evaluate(power, now)
            try:
                self.occupancy.add(start, delta, power, self.detector.median,
                                   float(self.baseline.get('noise_floor_dbm') or -100), now)
                self.occupancy.save()
            except (OSError, ValueError) as e:
                log(f'occupancy not updated: {e}')
            for ev in events:
                tr = ev['track']
                self._event({'type': ev['type'], 'track': tr})
                if ev['type'] == 'confirmed':
                    log(f'anomaly confirmed at {tr["center_mhz"]} MHz, {tr["peak_dbm"]} dBm '
                        f'(+{tr["excess_db"]} dB)')
                    if not tr['alert_suppressed']:
                        self.pending_alerts.append(self._alert_payload(tr))
                else:
                    log(f'anomaly cleared at {tr["center_mhz"]} MHz')
            self._write_state('monitoring')

        self._flush_alerts()
        return max(0.0, float(self.cfg['scan']['interval_s']) - (time.time() - t0))

    def _poll_history_clear(self):
        cmd = sc.read_json(sc.HISTORY_CLEAR_PATH)
        if not isinstance(cmd, dict) or not cmd.get('id') or cmd['id'] == self.history_cleared_id:
            return
        self.history_cleared_id = cmd['id']
        self.history = []
        log(f'event log cleared by {cmd.get("requested_by") or "?"}')
        self._write_state(self._last_status or 'connecting')

    def _cfar_step(self, start, delta, power):
        s = cf.settings_of(self.cfg)
        if not s['enabled']:
            self.cfar = self.cfar_threshold = self.cfar_grid = self.cfar_mask = None
            return
        det = self.detector
        trusted = (det is not None and self.learner is None and self._baseline_confirmed()
                   and det.matches_grid(start, delta, power.size))
        try:
            sigs, threshold, hits = cf.signals(power, start, delta, s,
                                               ignore=det.ignore if trusted else None,
                                               baseline_threshold=det.threshold if trusted else None)
        except (ValueError, MemoryError) as e:
            log(f'CFAR failed: {e}')
            return
        summ = cf.summary(sigs, threshold, hits)
        self.cfar_threshold = summ.pop('threshold')
        summ.update(method=s['method'], margin_db=s['margin_db'], baseline_compared=trusted,
                    confirm_anomalies=s['confirm_anomalies'])
        self.cfar = summ
        self.cfar_grid = (start, delta, power.size)
        self.cfar_mask = cf.widen(hits, int(s['merge_gap_bins']))
        self.cfar_gen += 1

    def _smoothed(self, start, delta, power, now):
        """Sliding mean of the recent sweeps on this grid, for display."""
        key = (start, delta, power.size)
        if key != self._smooth_key:
            self._smooth.clear()
            self._smooth_key = key
        self._smooth.append((now, power))
        n = max(1, min(DISPLAY_SMOOTH_MAX, int(self.cfg['display']['smooth_sweeps'])))
        while len(self._smooth) > n or (self._smooth and now - self._smooth[0][0] > smooth_window_s(n)):
            self._smooth.popleft()
        if len(self._smooth) < 2:
            return power
        return np.mean([p for _, p in self._smooth], axis=0).astype(np.float32)

    # ---------------------------------------------------------------- state

    def _display(self):
        if not self.last_sweep:
            return None
        start, delta, power, at = self.last_sweep
        cur, factor = sc.downsample_max(power)
        out = {'start_mhz': round(start / 1e6, 4), 'step_mhz': round(delta * factor / 1e6, 4),
               'stop_mhz': round((start + delta * (power.size - 1)) / 1e6, 4),
               'bins': int(power.size), 'bin_mhz': round(delta / 1e6, 4),
               'at': datetime.fromtimestamp(at, timezone.utc).isoformat(),
               'current': np.round(cur, 1).tolist()}
        out['lines'] = self._chart_lines(start, delta, power.size, (out['start_mhz'], out['step_mhz'], out['bins']))
        return out

    def _chart_lines(self, start, delta, n, grid):
        """Baseline / alarm threshold / CFAR threshold for the chart. They change
        only on a relearn or a new CFAR result (every analysed sweep), not on
        each display sweep, so they go to LINES_PATH when they change instead
        of into every state write (they were ~3/4 of it, rewritten 3x a second)."""
        det = self.detector
        base_ok = det is not None and self._baseline_confirmed() and det.matches_grid(start, delta, n)
        cfar_ok = self.cfar_threshold is not None and self.cfar_grid == (start, delta, n)
        keys = {'base': (self.detector_gen, grid) if base_ok else None,
                'cfar': (self.cfar_gen, grid) if cfar_ok else None}
        changed = False
        for part, key in keys.items():
            if key != self.lines[part]['key']:
                entry = {'rev': self.lines[part]['rev'] + 1, 'key': key, 'grid': list(grid)}
                if part == 'base':
                    entry['baseline'] = np.round(sc.downsample_max(det.median)[0], 1).tolist() if base_ok else None
                    entry['threshold'] = np.round(sc.downsample_max(det.threshold)[0], 1).tolist() if base_ok else None
                else:
                    entry['cfar'] = self.cfar_threshold if cfar_ok else None
                self.lines[part] = entry
                changed = True
        if changed:
            doc = {part: {k: v for k, v in e.items() if k != 'key'} for part, e in self.lines.items()}
            try:
                sc.write_json_atomic(sc.LINES_PATH, doc)
            except OSError as e:
                log(f'cannot write {sc.LINES_PATH}: {e}')
        return {'base_rev': self.lines['base']['rev'], 'cfar_rev': self.lines['cfar']['rev'],
                'has_base': base_ok, 'has_cfar': cfar_ok}

    def _write_state(self, status):
        self._last_status = status
        now = time.time()
        tracks = (self.detector.snapshot(now)
                  if (self.detector and status == 'monitoring' and self._baseline_confirmed()) else [])
        b = self.baseline if (self._baseline_valid() and self._baseline_confirmed()) else None
        state = {
            'version': 1,
            'status': status,
            'updated_at': sc.utc_now_iso(),
            'updated_epoch': now,
            'error': self.last_error,
            'analyzer': {'host': self.cfg['host'], 'sweep_ms': self.sweep_ms,
                         'sweeps_total': self.sweeps_total},
            'learning': ({'collected': self.learner.count, 'target': self.learner.target}
                         if self.learner else None),
            'baseline': ({'created_at': b['created_at'], 'sweeps': b['sweeps'],
                          'noise_floor_dbm': b['noise_floor_dbm'], 'grid': b['grid']} if b else None),
            'active': [t for t in tracks if t['confirmed']],
            'pending': [t for t in tracks if not t['confirmed']],
            'pending_alerts': len(self.pending_alerts),
            'equipment_test': self._test_summary(),
            'cfar': self.cfar if status in ('learning', 'monitoring') else None,
            'focus': self._focus_summary(),
            'trace': self._display() if status in ('learning', 'monitoring') else None,
            'history': self.history,
            'history_cleared_id': self.history_cleared_id,
        }
        try:
            sc.write_json_atomic(sc.STATE_PATH, state)
        except OSError as e:
            log(f'cannot write {sc.STATE_PATH}: {e}')

    # -------------------------------------------------------------- waterfall

    def _focus_step(self, req):
        key = (round(req['center_hz']), round(req['span_hz']))
        if key != self.focus_key:
            log(f'waterfall focus {req["center_hz"] / 1e6:.4f} MHz, span {req["span_hz"] / 1e6:.4f} MHz '
                f'(by {req.get("requested_by") or "?"})')
            self.focus_key = key
        t0 = time.time()
        try:
            start, delta, power = self._client().sweep(wf.FOCUS_POINTS, wf.FOCUS_AVERAGES,
                                                       req['center_hz'], req['span_hz'])
        except sc.AnalyzerError as e:
            if str(e) != self.focus_error:
                log(f'focus sweep failed: {e}')
            self.focus_error = str(e)
            return 2.0
        self.focus_error = None
        self.focus_sweep_ms = round((time.time() - t0) * 1000)
        self.wf_focus.add(start, delta, power)
        try:
            self.wf_focus.save(wf.FOCUS_SAVE_INTERVAL_S)
        except OSError as e:
            log(f'cannot write {wf.FOCUS_PATH}: {e}')
        return max(0.0, wf.FOCUS_INTERVAL_S - (time.time() - t0))

    def _focus_summary(self):
        req = wf.read_focus_request()
        if req is None:
            return None
        out = wf.public_focus(req)
        out.update({'suspended_by_test': self.test is not None and not self.test.finished,
                    'suspended_by_demod': dm.read_request() is not None,
                    'suspended_by_recording': self.rec is not None and self.rec.fast,
                    'sweep_ms': self.focus_sweep_ms, 'error': self.focus_error})
        return out

    # -------------------------------------------------------- signal analyzer

    def _refresh_caps(self):
        """Ask the unit what its demodulator supports, once per analyzer (and
        again a minute after a failure), so the page offers only real options."""
        self._client()
        if self.caps_for == self.client_key or time.time() < self.caps_retry_at:
            return
        # Only once sweeps are getting through: against an unreachable unit this
        # call would just add its own timeout to every retry.
        if self.sweeps_total == 0 or self.consecutive_errors:
            return
        self.caps_retry_at = time.time() + 60.0
        try:
            status = self._client().status()
        except sc.AnalyzerError as e:
            log(f'cannot read the demodulator capabilities yet: {e}')
            return
        caps = dm.capabilities_from_status(status)
        self.demod_caps = caps if caps else False
        self.caps_for = self.client_key
        log('signal analyzer: ' + (f'{len(caps["modulation_codings"])} modulation/codings, '
                                   f'{caps["min_mhz"]:g}-{caps["max_mhz"]:g} MHz' if caps
                                   else 'this unit reports no demodulator'))
        self._write_demod_state()

    def _demod_step(self, req):
        raw = req['settings']
        key = dm.settings_key(raw)
        if key != self.demod_key:
            log(f'signal analyzer {raw.get("frequency_mhz")} MHz, {raw.get("modcod")}, '
                f'{raw.get("symbol_rate_msps")} Msym/s (by {req.get("requested_by") or "?"})')
            self.demod_key = key
            self.demod_latest = None
            self.demod_series = []
            self.demod_error = None
        # Re-validated here: the request file is this process's trust boundary.
        settings, errors = dm.validate_settings(raw, self.demod_caps or None)
        if self.demod_caps is False:
            errors = ['This analyzer reports no demodulator (signal analyzer licence).']
        if errors:
            self.demod_error = '; '.join(errors)
            self._write_demod_state(req)
            return 2.0
        t0 = time.time()
        try:
            m, iq = dm.parse_analysis(self._client().demod(dm.to_api(settings)))
        except (sc.AnalyzerError, ValueError, KeyError, TypeError) as e:
            if str(e) != self.demod_error:
                log(f'signal analyzer failed: {e}')
            self.demod_error = str(e)
            self._write_demod_state(req)
            return 2.0
        now = time.time()
        self.demod_ms = round((now - t0) * 1000)
        self.demod_error = None
        self.demod_seq += 1
        m.update({'seq': self.demod_seq, 't': round(now, 3)})
        self.demod_latest = dict(m, iq=iq)
        self.demod_series.append(m)
        self.demod_series = self.demod_series[-dm.SERIES_LIMIT:]
        self._write_demod_state(req)
        return 0.0

    def _write_demod_state(self, req=None):
        doc = {'version': 1, 'updated_at': sc.utc_now_iso(), 'updated_epoch': time.time(),
               'available': self.demod_caps is not False,
               'capabilities': self.demod_caps or None,
               # The settings these results belong to: the page drops results
               # left over from before its own latest change.
               'settings': req['settings'] if req else None,
               'error': self.demod_error, 'analysis_ms': self.demod_ms,
               'latest': self.demod_latest, 'series': self.demod_series}
        try:
            sc.write_json_atomic(dm.STATE_PATH, doc)
        except OSError as e:
            log(f'cannot write {dm.STATE_PATH}: {e}')

    def _note_demod_paused(self):
        """A fast recording holds the analyzer: tell the signal analyzer page
        why nothing is coming instead of leaving it waiting."""
        req = dm.read_request()
        if req is None:
            self.demod_paused_note = None
            return
        if self.demod_paused_note == self.rec.id:
            return
        self.demod_paused_note = self.rec.id
        self.demod_key = None   # results resume as a fresh run afterwards
        self.demod_error = f'Paused: the band recording "{self.rec.meta["name"]}" is using the analyzer'
        self._write_demod_state(req)

    # ---------------------------------------------------------- recordings

    def _rec_step(self):
        r = self.rec
        p = r.params
        t0 = time.time()
        r.last_sweep_at = t0
        try:
            start, delta, power = self._client().sweep(p['points'], p['averages'], p['center_hz'], p['span_hz'])
        except sc.AnalyzerError as e:
            r.errors += 1
            if str(e) != r.error:
                log(f'recording sweep failed: {e}')
            r.error = str(e)
            self._write_rec_state(force=True)
            return 1.0
        t1 = time.time()
        r.error = None
        r.sweep_ms = round((t1 - t0) * 1000)
        try:
            ok = r.add((t0 + t1) / 2, start, delta, power)
        except OSError as e:
            self._rec_done(f'Cannot write the recording file: {e}')
            return 0.0
        if not ok:
            self._rec_done('The analyzer changed the frequency grid')
            return 0.0
        self._write_rec_state()
        return r.wait_s(time.time())

    def _rec_done(self, reason):
        r = self.rec
        self.rec = None
        self.demod_paused_note = None
        try:
            r.finish(reason, time.time())
        except OSError as e:
            log(f'cannot write {rc.meta_path(r.id)}: {e}')
        log(f'recording {r.id} ended: {reason} ({r.rows} sweeps)')
        self.rec_last = {'id': r.id, 'name': r.meta['name'], 'reason': reason, 'rows': r.rows,
                         'at': sc.utc_now_iso()}
        self._write_rec_state(force=True)

    def _poll_rec_command(self):
        cmd = sc.read_json(rc.COMMAND_PATH)
        if not isinstance(cmd, dict) or not cmd.get('id') or cmd['id'] == self.rec_command_id:
            return
        self.rec_command_id = cmd['id']
        now = time.time()
        by = cmd.get('requested_by') or '?'
        if cmd.get('action') == 'stop':
            if self.rec is not None and cmd.get('rec_id') in (None, self.rec.id):
                self._rec_done(f'Stopped by {by}')
            else:
                self._write_rec_state(force=True)
            return
        if cmd.get('action') != 'start':
            return

        def reject(message):
            log(f'rejecting recording command {cmd["id"]}: {message}')
            self.rec_rejected = {'command_id': cmd['id'], 'rec_id': cmd.get('rec_id'), 'message': message,
                                 'at': sc.utc_now_iso()}
            self._write_rec_state(force=True)

        age = now - (sc.parse_iso(cmd.get('requested_at')) or 0)
        if age > rc.COMMAND_MAX_AGE_S:
            return reject(f'The start request was {age:.0f} s old by the time the monitor saw it')
        if self.rec is not None:
            return reject(f'"{self.rec.meta["name"]}" is already recording')
        # Re-validated: the command file is this process's trust boundary.
        params, errors = rc.validate_params(cmd.get('params'))
        if errors or not rc.ID_RE.match(str(cmd.get('rec_id') or '')):
            return reject('; '.join(errors) or 'bad recording id')
        try:
            self.rec = rc.Recorder(cmd['rec_id'], params, by, now)
        except OSError as e:
            return reject(f'Cannot create the recording file: {e}')
        self.rec_rejected = None
        log(f'recording {cmd["rec_id"]} started: {params["low_mhz"]:g}-{params["high_mhz"]:g} MHz, '
            f'{params["points"]} points x {params["averages"]} avg, '
            f'{"as fast as possible" if not params["interval_s"] else f"every {params["interval_s"]:g} s"}, '
            f'up to {params["max_minutes"]:g} min (by {by})')
        self._write_rec_state(force=True)

    def _write_rec_state(self, force=False):
        now = time.time()
        if not force and now - self._rec_written < 0.5:
            return
        self._rec_written = now
        paused = None
        if self.rec is not None and self.test is not None and not self.test.finished:
            paused = 'An equipment test is using the analyzer'
        doc = {'version': 1, 'updated_at': sc.utc_now_iso(), 'updated_epoch': now,
               'last_command_id': self.rec_command_id,
               'active': self.rec.live(now, paused) if self.rec is not None else None,
               'rejected': self.rec_rejected, 'last': self.rec_last}
        try:
            sc.write_json_atomic(rc.LIVE_PATH, doc)
        except OSError as e:
            log(f'cannot write {rc.LIVE_PATH}: {e}')

    # ------------------------------------------------------- analysis tools

    def _refresh_health(self):
        """The unit's getStatus once a minute -> analyzer_health.json."""
        now = time.time()
        if now - self.health_at < ac.HEALTH_INTERVAL_S or self.sweeps_total == 0 or self.consecutive_errors:
            return
        self.health_at = now
        try:
            health = ac.health_from_status(self._client().status())
            self.health_error = None
        except sc.AnalyzerError as e:
            if str(e) != self.health_error:
                log(f'cannot read analyzer health: {e}')
            self.health_error = str(e)
            health = None
        try:
            sc.write_json_atomic(ac.HEALTH_PATH, {'version': 1, 'updated_epoch': now, 'updated_at': sc.utc_now_iso(),
                                                  'health': health, 'error': self.health_error})
        except OSError as e:
            log(f'cannot write {ac.HEALTH_PATH}: {e}')

    def _reload_lists(self):
        """masks.json / carriers.json (written by server.py), re-read on change."""
        for path in (ac.MASKS_PATH, ac.CARRIERS_PATH):
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                mtime = None
            if self._list_mtimes.get(path, 'unset') == mtime:
                continue
            self._list_mtimes[path] = mtime
            doc = sc.read_json(path) or {}
            if path == ac.MASKS_PATH:
                masks, errors = ac.validate_masks({'masks': doc.get('masks') or []})
                if errors:
                    log(f'masks.json: {"; ".join(errors)}')
                self.masks = masks or []
                keep = {m['id'] for m in self.masks}
                self.mask_rt = {k: v for k, v in self.mask_rt.items() if k in keep}
                for m in self.masks:
                    rt_ = self.mask_rt.setdefault(m['id'], {'streak': 0, 'clean': 0, 'breached': False})
                    rt_['next_at'] = 0.0
                self._write_masks_state()
            else:
                carriers, errors = ac.validate_carriers({'carriers': doc.get('carriers') or []}, self.demod_caps or None)
                if errors:
                    log(f'carriers.json: {"; ".join(errors)}')
                self.carriers = carriers or []
                keep = {c['id'] for c in self.carriers}
                self.carrier_rt = {k: v for k, v in self.carrier_rt.items() if k in keep}
                for c in self.carriers:
                    self.carrier_rt.setdefault(c['id'], {'history': [], 'status': None, 'alarm': False})['next_at'] = 0.0
                self._write_carriers_state()

    def _queue_event(self, kind, title, description, severity, low_mhz, high_mhz, extra=None):
        self.pending_events.append({'kind': kind, 'title': title, 'description': description, 'severity': severity,
                                    'low_mhz': low_mhz, 'high_mhz': high_mhz, 'extra': extra or {},
                                    'at': sc.utc_now_iso()})
        self._flush_events()

    def _flush_events(self):
        if not self.pending_events:
            return
        url = self.cfg['server_url'].rstrip('/') + '/api/spectrum/event'
        headers = {'X-Spectrum-Token': self.cfg['monitor_token']}
        still = []
        for payload in self.pending_events:
            try:
                r = requests.post(url, json=payload, headers=headers, timeout=10)
                if r.ok:
                    continue
                log(f'event POST rejected: HTTP {r.status_code} {r.text[:200]}')
                if r.status_code == 400:
                    continue
            except requests.RequestException as e:
                log(f'event POST failed, will retry: {e}')
            still.append(payload)
        self.pending_events = still

    # one-off measurement jobs

    def _pending_job(self):
        job = sc.read_json(ac.JOB_PATH)
        if not isinstance(job, dict) or not job.get('id') or job['id'] == self.job_handled:
            return None
        return job

    def _write_job_result(self, doc):
        try:
            sc.write_json_atomic(ac.JOB_RESULT_PATH, doc)
        except OSError as e:
            log(f'cannot write {ac.JOB_RESULT_PATH}: {e}')

    def _run_job(self, job):
        self.job_handled = job['id']
        doc = {'version': 1, 'id': job['id'], 'kind': job.get('kind'), 'status': 'running',
               'started_at': sc.utc_now_iso(), 'finished_at': None, 'error': None, 'result': None}
        age = time.time() - (sc.parse_iso(job.get('requested_at')) or 0)
        v, errors = ac.validate_job({'kind': job.get('kind'), 'params': job.get('params')})
        if age > ac.JOB_MAX_AGE_S:
            errors = [f'The request was {age:.0f} s old when the monitor saw it']
        if errors:
            doc.update(status='error', error='; '.join(errors), finished_at=sc.utc_now_iso())
            self._write_job_result(doc)
            return 0.0
        self._write_job_result(doc)
        p = v['params']
        client = self._client()
        t0 = time.time()
        try:
            if v['kind'] == 'measure':
                st = p['settings']
                start, delta, power = client.sweep(p['points'], st['averages'], p['center_hz'], p['span_hz'],
                                                   overrides=ac.overrides(st))
                used = ac.echoed(client.last_settings)
                carriers = None
                try:
                    carriers = client.ace(p['points'], st['averages'], p['center_hz'], p['span_hz'],
                                          ac.ace_options(10.0), overrides=ac.overrides(st)).get('carriers')
                except sc.AnalyzerError:
                    pass  # the cross-check is optional
                res = ac.measure_result(p, start, delta, power, used, carriers)
                res['trace'] = ac.trace_payload(start, delta, power)
            elif v['kind'] == 'ace':
                st = p['settings']
                resp = client.ace(p['points'], st['averages'], p['center_hz'], p['span_hz'],
                                  ac.ace_options(p['peak_excursion_db']), overrides=ac.overrides(st))
                start, delta, power = client.sweep(p['points'], st['averages'], p['center_hz'], p['span_hz'],
                                                   overrides=ac.overrides(st))
                used = ac.echoed(client.last_settings)
                res = {'carriers': ac.ace_result(resp), 'trace': ac.trace_payload(start, delta, power),
                       'noise_floor_dbm': round(ac.noise_floor(power), 2)}
            else:  # mask_learn
                hold = None
                for _ in range(p['sweeps']):
                    start, delta, power = client.sweep(p['points'], 3, p['center_hz'], p['span_hz'], detector='Peak')
                    hold = power if hold is None else np.maximum(hold, power)
                used = ac.echoed(client.last_settings)
                res = {'limit': ac.learn_limit(hold, start, delta, p['low_mhz'], p['high_mhz'], p['margin_db']),
                       'trace': ac.trace_payload(start, delta, hold)}
        except sc.AnalyzerError as e:
            doc.update(status='error', error=str(e), finished_at=sc.utc_now_iso())
            self._write_job_result(doc)
            return 1.0
        res.update({'used': used, 'params': p, 'duration_ms': round((time.time() - t0) * 1000)})
        doc.update(status='done', result=res, finished_at=sc.utc_now_iso())
        self._write_job_result(doc)
        log(f'{v["kind"]} measurement {p["low_mhz"]:g}-{p["high_mhz"]:g} MHz done in {res["duration_ms"]} ms')
        return 0.0

    # analyzer lab

    def _lab_step(self, req):
        params, errors = ac.validate_lab(req.get('params'))
        key = repr(sorted((req.get('params') or {}).items()))
        if key != self.lab_key:
            self.lab_key = key
            self.lab_turn = 'a'
            self.lab_state = {'a': None, 'b': None}
            if not errors:
                log(f'analyzer lab {params["low_mhz"]:g}-{params["high_mhz"]:g} MHz '
                    f'(by {req.get("requested_by") or "?"})')
        if errors:
            self._write_lab_state(req, '; '.join(errors))
            return 2.0
        turn = self.lab_turn if params['b'] else 'a'
        st = params[turn]
        client = self._client()
        t0 = time.time()
        try:
            start, delta, power = client.sweep(params['points'], st['averages'], params['center_hz'],
                                               params['span_hz'], overrides=ac.overrides(st))
        except sc.AnalyzerError as e:
            self._write_lab_state(req, str(e))
            return 2.0
        self.lab_state[turn] = {'t': round(time.time(), 3), 'sweep_ms': round((time.time() - t0) * 1000),
                                'used': ac.echoed(client.last_settings), 'stats': ac.trace_stats(power),
                                'trace': ac.trace_payload(start, delta, power)}
        if params['b']:
            self.lab_turn = 'b' if turn == 'a' else 'a'
        self._write_lab_state(req, None)
        return max(0.0, 0.1 - (time.time() - t0))

    def _write_lab_state(self, req, error):
        doc = {'version': 1, 'updated_epoch': time.time(), 'params': req.get('params'), 'error': error,
               'a': self.lab_state.get('a'), 'b': self.lab_state.get('b')}
        try:
            sc.write_json_atomic(ac.LAB_STATE_PATH, doc)
        except OSError as e:
            log(f'cannot write {ac.LAB_STATE_PATH}: {e}')

    # limit masks

    def _mask_due(self):
        now = time.time()
        due = [(self.mask_rt[m['id']]['next_at'], m) for m in self.masks
               if m['enabled'] and self.mask_rt.get(m['id'], {}).get('next_at', 0) <= now]
        return min(due, key=lambda x: x[0])[1] if due else None

    def _mask_step(self, m):
        rt_ = self.mask_rt[m['id']]
        rt_['next_at'] = time.time() + m['interval_s']
        center, span = (m['low_mhz'] + m['high_mhz']) / 2 * 1e6, (m['high_mhz'] - m['low_mhz']) * 1e6
        try:
            # Peak detector: a limit check must not average a burst away.
            start, delta, power = self._client().sweep(m['points'], 3, center, span, detector='Peak')
        except sc.AnalyzerError as e:
            rt_['error'] = str(e)
            self._write_masks_state()
            return 1.0
        ev = ac.evaluate_mask(m, start, delta, power)
        rt_.update(error=None, last=ev, last_checked=sc.utc_now_iso(),
                   trace=ac.trace_payload(start, delta, power, 501))
        if ev['breach']:
            rt_['streak'] += 1
            rt_['clean'] = 0
            rt_['last_breach_at'] = sc.utc_now_iso()
            if not rt_['breached'] and rt_['streak'] >= m['breach_sweeps']:
                rt_['breached'] = True
                rt_['breached_since'] = sc.utc_now_iso()
                log(f'mask "{m["name"]}" breached: {ev["worst_dbm"]} dBm at {ev["worst_mhz"]} MHz '
                    f'({ev["worst_margin_db"]:+.1f} dB over the limit)')
                self._event({'type': 'mask_breach', 'mask': m['name'], 'worst_mhz': ev['worst_mhz'],
                             'margin_db': ev['worst_margin_db']})
                # One incident per mask per cooldown: a signal that keeps
                # coming back (a beacon, a duty-cycled link) is logged each
                # time but doesn't flood the incident list.
                if time.time() - rt_.get('incident_at', 0) < MASK_INCIDENT_COOLDOWN_S:
                    log(f'mask "{m["name"]}": incident suppressed (cooldown)')
                    self._write_masks_state()
                    return 0.0
                rt_['incident_at'] = time.time()
                self._queue_event(
                    'mask', f'Limit mask "{m["name"]}" exceeded at {ev["worst_mhz"]:.3f} MHz',
                    f'Mask: {m["name"]} ({m["low_mhz"]:g}-{m["high_mhz"]:g} MHz).\n'
                    f'Worst point: {ev["worst_dbm"]:.1f} dBm at {ev["worst_mhz"]:.3f} MHz, '
                    f'{ev["worst_margin_db"]:+.1f} dB over the limit; {ev["over_mhz"] * 1000:.0f} kHz of the band '
                    f'above it.\nConfirmed after {rt_["streak"]} consecutive checks (peak detector).',
                    m['severity'], m['low_mhz'], m['high_mhz'],
                    {'mask_id': m['id'], 'snapshot': rt_['trace'], 'limit': m['limit'],
                     'worst_mhz': ev['worst_mhz'], 'worst_dbm': ev['worst_dbm']})
        else:
            rt_['streak'] = 0
            rt_['clean'] += 1
            if rt_['breached'] and rt_['clean'] >= 3:
                rt_['breached'] = False
                log(f'mask "{m["name"]}" back within its limit')
                self._event({'type': 'mask_cleared', 'mask': m['name']})
        self._write_masks_state()
        return 0.0

    def _write_masks_state(self):
        out = {}
        for m in self.masks:
            rt_ = self.mask_rt.get(m['id']) or {}
            out[m['id']] = {'status': 'breach' if rt_.get('breached') else ('over' if rt_.get('streak') else 'ok')
                            if rt_.get('last') else 'pending',
                            'last': rt_.get('last'), 'last_checked': rt_.get('last_checked'),
                            'breached_since': rt_.get('breached_since') if rt_.get('breached') else None,
                            'last_breach_at': rt_.get('last_breach_at'), 'error': rt_.get('error'),
                            'trace': rt_.get('trace')}
        try:
            sc.write_json_atomic(ac.MASKS_STATE_PATH, {'version': 1, 'updated_epoch': time.time(), 'masks': out})
        except OSError as e:
            log(f'cannot write {ac.MASKS_STATE_PATH}: {e}')

    # carrier watch

    def _carrier_due(self):
        if self.demod_caps is False or (self.rec is not None and self.rec.fast):
            return None
        now = time.time()
        due = [(self.carrier_rt[c['id']].get('next_at', 0), c) for c in self.carriers
               if c['enabled'] and self.carrier_rt.get(c['id'], {}).get('next_at', 0) <= now]
        return min(due, key=lambda x: x[0])[1] if due else None

    def _carrier_step(self, c):
        rt_ = self.carrier_rt[c['id']]
        rt_['next_at'] = time.time() + c['interval_s']
        t0 = time.time()
        try:
            m, _ = dm.parse_analysis(self._client().demod(dm.to_api(c['settings'])))
        except (sc.AnalyzerError, ValueError, KeyError, TypeError) as e:
            rt_.update(error=str(e), last_checked=sc.utc_now_iso())
            self._write_carriers_state()
            return 1.0
        status = ac.carrier_status(rt_, m, c['min_snr_db'])
        point = {'t': round(time.time(), 1), 'lock': m.get('lock'), 'snr_db': m.get('snr_db'),
                 'freq_err_hz': m.get('frequency_error_hz'), 'status': status}
        hist = (rt_.get('history') or []) + [point]
        rt_.update(history=hist[-ac.CARRIER_HISTORY:], last=point, status=status, error=None,
                   last_checked=sc.utc_now_iso(),
                   analysis_ms=round((time.time() - t0) * 1000))
        bad_run = 0
        for p in reversed(rt_['history']):
            if p['status'] == 'ok':
                break
            bad_run += 1
        if status != 'ok' and bad_run >= 2 and not rt_.get('alarm'):
            rt_['alarm'] = True
            rt_['alarm_since'] = sc.utc_now_iso()
            why = 'lost lock' if status == 'no_lock' else \
                f'SNR {m.get("snr_db"):.1f} dB, below the {c["min_snr_db"]:g} dB minimum'
            log(f'carrier "{c["name"]}" alarm: {why}')
            self._event({'type': 'carrier_alarm', 'carrier': c['name'], 'why': why})
            s = c['settings']
            self._queue_event(
                'carrier', f'Carrier "{c["name"]}" {why}',
                f'Carrier: {c["name"]} at {s["frequency_mhz"]:g} MHz, {s["modcod"]}, '
                f'{s["symbol_rate_msps"]:g} Msym/s.\nLast {bad_run} checks failed '
                f'(lock: {m.get("lock")}, SNR: {m.get("snr_db")} dB; minimum {c["min_snr_db"]:g} dB).',
                'high', s['frequency_mhz'] - s['symbol_rate_msps'] * 0.7, s['frequency_mhz'] + s['symbol_rate_msps'] * 0.7,
                {'carrier_id': c['id']})
        elif status == 'ok' and rt_.get('alarm'):
            rt_['alarm'] = False
            log(f'carrier "{c["name"]}" back to normal (SNR {m.get("snr_db")} dB)')
            self._event({'type': 'carrier_ok', 'carrier': c['name']})
        self._write_carriers_state()
        return 0.0

    # ----------------------------------------------------------- blind scan

    def _poll_scan_command(self):
        cmd = sc.read_json(bs.COMMAND_PATH)
        if not isinstance(cmd, dict) or not cmd.get('id') or cmd['id'] == self.scan_command_id:
            return
        self.scan_command_id = cmd['id']
        if cmd.get('action') == 'stop':
            if self.scan is not None:
                self.scan.stop()
                log(f'blind scan {self.scan.id} stopped by {cmd.get("requested_by") or "?"}')
                self._write_scan_state()
            return
        if cmd.get('action') != 'start':
            return
        caps = self.demod_caps or None
        params, errors = bs.validate_params(cmd.get('params'), caps)
        if self.demod_caps is False:
            errors = ['This analyzer reports no demodulator (signal analyzer licence).']
        if errors:
            log(f'blind scan rejected: {"; ".join(errors)}')
            try:
                sc.write_json_atomic(bs.STATE_PATH, {'version': 1, 'id': cmd.get('scan_id'), 'status': 'error',
                                                     'error': '; '.join(errors), 'carriers': [], 'traces': []})
            except OSError:
                pass
            return
        self.scan = bs.Scan(cmd.get('scan_id') or bs.new_id(), params, caps, cmd.get('requested_by') or '')
        log(f'blind scan {self.scan.id}: {params["low_mhz"]:g}-{params["high_mhz"]:g} MHz, '
            f'{len(self.scan.chunks)} span(s), {", ".join(params["standards"])}')
        self._write_scan_state()

    def _scan_step(self):
        s = self.scan
        action = s.next_action()
        if action is None:
            log(f'blind scan {s.id} {s.status}: {s.progress()["locked"]} of {len(s.carriers)} carriers locked')
            self._write_scan_state()
            return 0.0
        client = self._client()
        if action[0] == 'find':
            lo, hi = action[1]
            center, span = (lo + hi) / 2 * 1e6, (hi - lo) * 1e6
            try:
                resp = client.ace(bs.POINTS, s.p['averages'], center, span, ac.ace_options(s.p['peak_excursion_db']))
                start, delta, power = client.sweep(bs.POINTS, s.p['averages'], center, span)
            except sc.AnalyzerError as e:
                log(f'blind scan: carrier search {lo:g}-{hi:g} MHz failed: {e}')
                s.on_error(f'Carrier search {lo:g}-{hi:g} MHz failed: {e}')
                self._write_scan_state()
                return 1.0
            s.on_find(action[1], ac.ace_result(resp), ac.trace_payload(start, delta, power, max_points=1000))
        else:
            _, idx, raw = action
            settings, errors = dm.validate_settings(raw, self.demod_caps or None)
            if errors:
                s.on_error('; '.join(errors), during='demod')
            else:
                try:
                    m, iq = dm.parse_analysis(client.demod(dm.to_api(settings)))
                    s.on_demod(settings, m, iq)
                except (sc.AnalyzerError, ValueError, KeyError, TypeError) as e:
                    s.on_error(str(e), during='demod')
        self._write_scan_state()
        return 0.0

    def _write_scan_state(self):
        if self.scan is None:
            return
        try:
            sc.write_json_atomic(bs.STATE_PATH, dict(self.scan.state(), updated_epoch=time.time()))
        except OSError as e:
            log(f'cannot write {bs.STATE_PATH}: {e}')

    def _write_carriers_state(self):
        out = {k: {kk: vv for kk, vv in v.items() if kk != 'next_at'} for k, v in self.carrier_rt.items()}
        try:
            sc.write_json_atomic(ac.CARRIERS_STATE_PATH, {'version': 1, 'updated_epoch': time.time(), 'carriers': out})
        except OSError as e:
            log(f'cannot write {ac.CARRIERS_STATE_PATH}: {e}')

    # ------------------------------------------------------- equipment tests

    @staticmethod
    def _command_stamp():
        # The focus and analyzer requests count as commands too: a new span or
        # carrier should start now, not after the current monitoring back-off.
        stamps = []
        for path in (rt.COMMAND_PATH, wf.FOCUS_REQUEST_PATH, dm.REQUEST_PATH, rc.COMMAND_PATH,
                     ac.JOB_PATH, ac.LAB_REQUEST_PATH):
            try:
                stamps.append(os.path.getmtime(path))
            except OSError:
                stamps.append(None)
        return tuple(stamps)

    def command_waiting(self):
        """Cheap check the main loop makes while sleeping, so a Start click is
        picked up in ~0.25 s even during a long monitoring back-off."""
        return self._command_stamp() != self._command_mtime

    def _poll_command(self):
        self._command_mtime = self._command_stamp()
        cmd = sc.read_json(rt.COMMAND_PATH)
        if not isinstance(cmd, dict) or not cmd.get('id') or cmd['id'] == self.last_command_id:
            return
        self.last_command_id = cmd['id']
        now = time.time()
        busy = self.test is not None and not self.test.finished
        if cmd.get('action') == 'cancel':
            if busy and cmd.get('test_id') in (None, self.test.id):
                self.test.cancel(now)
                log(f'equipment test {self.test.id} cancelled by {cmd.get("requested_by")}')
                self._test_done()
            return
        if cmd.get('action') != 'start':
            return
        age = now - (sc.parse_iso(cmd.get('requested_at')) or 0)
        if age > rt.COMMAND_MAX_AGE_S:
            log(f'ignoring stale test command {cmd["id"]} ({age:.0f} s old)')
            self._write_live(force=True)
            return
        if busy:
            log(f'ignoring test command {cmd["id"]}: test {self.test.id} still running')
            return
        analyzer = {'host': self.cfg['host'],
                    'reference_external': bool(self.cfg['reference']['external']),
                    'accuracy_ppm': float(self.cfg['reference']['accuracy_ppm'])}
        # Re-validated here as well: the command file is this process's trust
        # boundary, whatever wrote it.
        if cmd.get('mode') == 'locate':
            params, errors, _ = rt.validate_locate_params(cmd.get('params'))
        else:
            params, errors, _ = rt.validate_test_params(cmd.get('params'))
        if errors or not rt.RESULT_ID_RE.match(str(cmd.get('test_id') or '')):
            message = '; '.join(errors) or 'bad test_id'
            log(f'rejecting test command {cmd["id"]}: {message}')
            # Published, so the page says why instead of nothing happening --
            # seen when a server still running older validation accepted a
            # start this monitor's newer rules refuse.
            self.rejected = {'command_id': cmd['id'], 'test_id': cmd.get('test_id'), 'message': message,
                             'at': sc.utc_now_iso()}
            self._write_live(force=True)
            return
        if cmd.get('mode') == 'locate':
            self.test = rt.LocateTest(cmd['test_id'], params, cmd.get('requested_by'), now, analyzer)
            log(f'locate started ({params["low_mhz"]:g}-{params["high_mhz"]:g} MHz) '
                f'by {cmd.get("requested_by")}')
        else:
            self.test = rt.EquipmentTest(cmd['test_id'], params, rt.validate_equipment(cmd.get('equipment')),
                                         cmd.get('requested_by'), now, analyzer, cmd.get('profile'))
            log(f'equipment test {cmd["test_id"]} started at {params["frequency_mhz"]} MHz '
                f'by {cmd.get("requested_by")}')
        self.test_errors = 0
        self._write_live(force=True)

    def _test_step(self):
        t = self.test
        t.tick(time.time())
        if t.finished:
            self._test_done()
            return 0.0
        req = t.next_request()
        t0 = time.time()
        try:
            start, delta, power = self._client().sweep(req['points'], req['averages'],
                                                       req['center_hz'], req['span_hz'])
        except sc.AnalyzerError as e:
            self.test_errors += 1
            log(f'test sweep failed ({self.test_errors}/3): {e}')
            if self.test_errors >= 3:
                t.abort(time.time(), f'Analyzer error: {e}')
                self._test_done()
            self._write_live(force=True)
            return 1.0
        self.test_errors = 0
        t.feed(req, start, delta, power, time.time())
        if t.finished:
            self._test_done()
        else:
            self._write_live()
        return max(0.0, rt.MIN_TEST_SWEEP_S - (time.time() - t0))

    def _test_done(self):
        t = self.test
        if t is None or self.test_handled == t.id:
            return
        self.test_handled = t.id
        # The transmitter takes a moment to be unkeyed after "Done".
        self.test_ignore_until = time.time() + 30.0
        if t.mode == 'test' and t.result is not None:
            r = t.result
            log(f'equipment test {t.id}: {r["summary"]}')
            self.pending_results.append(r)
            self.next_result_try = 0.0
            self._event({'type': 'equipment_test', 'test_id': t.id, 'verdict': r['verdict'],
                         'frequency_mhz': t.params['frequency_mhz'],
                         'equipment': (r.get('equipment') or {}).get('name', '')})
            self._flush_results()
        elif t.mode == 'locate' and t.result is not None:
            log(f'locate {t.id}: {t.result.get("message")} {t.result.get("frequency_mhz", "")}')
        elif t.error:
            log(f'test {t.id} ended: {t.error}')
        self._write_live(force=True)

    def _test_ignore(self):
        t = self.test
        if t is not None and (not t.finished or time.time() < self.test_ignore_until):
            return t.ignore_ranges_mhz()
        return []

    def _test_summary(self):
        t = self.test
        if t is None:
            return None
        return {'id': t.id, 'mode': t.mode, 'phase': t.phase, 'active': not t.finished,
                'frequency_mhz': t.params.get('frequency_mhz'),
                'ignore_ranges_mhz': self._test_ignore()}

    def _flush_results(self):
        if not self.pending_results or time.time() < self.next_result_try:
            return
        url = self.cfg['server_url'].rstrip('/') + '/api/rftest/result'
        headers = {'X-Spectrum-Token': self.cfg['monitor_token']}
        still = []
        for result in self.pending_results:
            try:
                r = requests.post(url, json={'result': result}, headers=headers, timeout=10)
                body = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
                if r.ok and body.get('success'):
                    log(f'test result {result["id"]} stored')
                    continue
                log(f'result POST rejected: HTTP {r.status_code} {body or r.text[:200]}')
                if r.status_code == 400:
                    continue  # malformed; retrying would never succeed
            except requests.RequestException as e:
                log(f'result POST failed, will retry: {e}')
            still.append(result)
        self.pending_results = still
        self.next_result_try = time.time() + 10.0
        self._write_live(force=True)

    def _write_live(self, force=False):
        now = time.time()
        if not force and now - self._live_written < 0.4:
            return
        self._live_written = now
        doc = {'version': 1, 'updated_at': sc.utc_now_iso(), 'updated_epoch': now,
               'last_command_id': self.last_command_id,
               'test': self.test.live(now) if self.test else None,
               'rejected': self.rejected,
               'pending_results': len(self.pending_results)}
        try:
            sc.write_json_atomic(rt.LIVE_PATH, doc)
        except OSError as e:
            log(f'cannot write {rt.LIVE_PATH}: {e}')


def main():
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    lock = sc.acquire_monitor_lock()   # held until this process ends
    if lock is None:
        log('another spectrum monitor is already running on this data folder; not starting a second one')
        return
    m = Monitor()
    log(f'started; config {sc.CONFIG_PATH}, analyzer {m.cfg["host"]}')
    # Replace whatever state file the last run (or another computer) left:
    # nothing is known about the analyzer until it answers.
    m._write_state('connecting')
    while _running:
        try:
            delay = m.step()
        except Exception as e:  # never let one bad sweep end monitoring
            log(f'unexpected error: {e!r}')
            delay = 5.0
        end = time.time() + delay
        while _running and time.time() < end and not m.command_waiting():
            time.sleep(min(0.25, end - time.time()))
    if m.rec is not None:
        m._rec_done('Stopped (the demo was closed)')
    m._write_state('stopped')
    try:
        m.occupancy.save(0)
    except OSError:
        pass
    try:
        m.wf_full.save()
    except OSError as e:
        log(f'cannot write {wf.FULL_PATH}: {e}')
    log('stopped')
    return 0


if __name__ == '__main__':
    sys.exit(main())
