"""Band recordings for the 7881SA -- shared core.

An operator picks a band (e.g. 902-928 MHz) and records it: the monitor sweeps
just that span over and over and appends every sweep to a file, and the
Recordings page replays it later as a moving trace + waterfall.

What gets recorded is the *spectrum* (power against frequency, one row per
sweep), not audio or raw IQ: the 7881SA's API returns traces, and its
demodulator only constellation points.

Files (SPECTRUM_DIR):
  recording_command.json   start/stop -- written by server.py, read by the monitor
  recording_state.json     the running recording's live status -- monitor
  recordings/<id>.json     metadata -- monitor at start and end; server.py
                           changes only name/notes (read-modify-write)
  recordings/<id>.bin      rows, appended by the monitor. One row per sweep:
                           float64 epoch seconds + int16 x n centi-dBm, little
                           endian. The row count is the file size // row size,
                           so a reader never needs the monitor to say how far
                           it has got, and a torn last row is simply ignored.

The monitor is the only process that drives the analyzer, so recording sweeps
are scheduled there (between monitoring sweeps, like focus sweeps). An
equipment test pre-empts them; a fast recording (interval < SHARE_INTERVAL_S)
pre-empts the waterfall focus and the signal analyzer; a slow one shares.
"""
import base64
import math
import os
import re
import secrets
import shutil
import time
from datetime import datetime, timezone

import numpy as np

import spectrum_core as sc
import waterfall_core as wf

RECORDINGS_DIR = os.path.join(sc.SPECTRUM_DIR, 'recordings')
COMMAND_PATH = os.path.join(sc.SPECTRUM_DIR, 'recording_command.json')
LIVE_PATH = os.path.join(sc.SPECTRUM_DIR, 'recording_state.json')

ID_RE = re.compile(r'^rec-\d{8}-\d{6}-[0-9a-f]{4}$')
POINTS_CHOICES = (501, 1001, 2001)
DEFAULT_PARAMS = {'points': 1001, 'averages': 3, 'interval_s': 0.0, 'max_minutes': 30}
MAX_AVERAGES = 10
MIN_INTERVAL_S = 0.15          # "as fast as possible" still leaves the loop a breath
MAX_INTERVAL_S = 3600.0
SHARE_INTERVAL_S = 5.0         # at least this slow: focus and the signal analyzer keep running
MAX_MINUTES = 24 * 60
MAX_BYTES = 1024 ** 3          # per recording
MIN_FREE_BYTES = 500 * 1024 ** 2
COMMAND_MAX_AGE_S = 60.0
NAME_MAX = 80
NOTES_MAX = 1000
ROWS_MAX = 600                 # per /rows request
OVERVIEW_BINS_MAX = 600
OVERVIEW_COLS = 160
CENTI = 100.0


def row_dtype(n):
    return np.dtype([('t', '<f8'), ('p', '<i2', (int(n),))])


def row_bytes(n):
    return 8 + 2 * int(n)


def meta_path(rec_id):
    return os.path.join(RECORDINGS_DIR, f'{rec_id}.json')


def data_path(rec_id):
    return os.path.join(RECORDINGS_DIR, f'{rec_id}.bin')


def new_id(now=None):
    d = datetime.fromtimestamp(time.time() if now is None else now)
    return f'rec-{d:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}'


def disk_free(path=None):
    try:
        return shutil.disk_usage(path or sc.SPECTRUM_DIR).free
    except OSError:
        return None


def _num(raw, key, cast=float):
    v = cast(raw[key])
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError
    return v


def validate_params(raw):
    """Start-form input -> (params, errors). Band as low/high or center/span (MHz)."""
    if not isinstance(raw, dict):
        return None, ['Body must be a JSON object']
    errors = []
    try:
        if raw.get('low_mhz') not in (None, '') and raw.get('high_mhz') not in (None, ''):
            lo, hi = _num(raw, 'low_mhz'), _num(raw, 'high_mhz')
            if lo > hi:
                lo, hi = hi, lo
        else:
            c, s = _num(raw, 'center_mhz'), _num(raw, 'span_mhz')
            lo, hi = c - s / 2, c + s / 2
    except (TypeError, ValueError, KeyError):
        return None, ['Give the band as low/high MHz (or center/span MHz)']
    span = hi - lo
    if not wf.FOCUS_MIN_SPAN_MHZ <= span <= wf.FOCUS_MAX_SPAN_MHZ:
        errors.append(f'The band must be {wf.FOCUS_MIN_SPAN_MHZ * 1000:g} kHz to '
                      f'{wf.FOCUS_MAX_SPAN_MHZ:g} MHz wide (one analyzer measurement)')
    if lo < wf.ANALYZER_MIN_MHZ or hi > wf.ANALYZER_MAX_MHZ:
        errors.append(f'The band must lie within {wf.ANALYZER_MIN_MHZ:g}-{wf.ANALYZER_MAX_MHZ:g} MHz')

    p = dict(DEFAULT_PARAMS)
    try:
        for key, cast in (('points', int), ('averages', int), ('interval_s', float), ('max_minutes', float)):
            if raw.get(key) not in (None, ''):
                p[key] = _num(raw, key, cast)
    except (TypeError, ValueError):
        return None, errors + ['Points, averages, interval and duration must be numbers']
    if p['points'] not in POINTS_CHOICES:
        errors.append(f'Points must be one of {", ".join(map(str, POINTS_CHOICES))}')
    if not 1 <= p['averages'] <= MAX_AVERAGES:
        errors.append(f'Averages must be 1-{MAX_AVERAGES}')
    if p['interval_s'] and not MIN_INTERVAL_S <= p['interval_s'] <= MAX_INTERVAL_S:
        errors.append(f'Interval must be 0 (as fast as possible) or {MIN_INTERVAL_S:g}-{MAX_INTERVAL_S:g} s')
    if not 0 < p['max_minutes'] <= MAX_MINUTES:
        errors.append(f'Stop after must be 1 minute to {MAX_MINUTES // 60} hours')

    name = str(raw.get('name') or '').strip()[:NAME_MAX] or f'{lo:g}-{hi:g} MHz'
    notes = str(raw.get('notes') or '').strip()[:NOTES_MAX]
    p.update({'low_mhz': round(lo, 6), 'high_mhz': round(hi, 6),
              'center_hz': (lo + hi) / 2 * 1e6, 'span_hz': span * 1e6,
              'name': name, 'notes': notes})
    return p, errors


def estimate_bytes(params, sweep_s=0.25):
    """Rough file size for the form: rows/s x row size x duration."""
    interval = max(float(params.get('interval_s') or 0), sweep_s, MIN_INTERVAL_S)
    rows = float(params['max_minutes']) * 60 / interval
    return int(rows * row_bytes(params['points']))


# ------------------------------------------------------------------ writing

class Recorder:
    """One recording in progress, owned by the monitor."""

    def __init__(self, rec_id, params, requested_by, now):
        self.id = rec_id
        self.params = params
        self.started = now
        self.n = None
        self.rows = 0
        self.last_sweep_at = 0.0
        self.sweep_ms = None
        self.error = None
        self.errors = 0
        self.min_dbm = None
        self.max_dbm = None
        os.makedirs(RECORDINGS_DIR, exist_ok=True)
        self.meta = {
            'version': 1, 'id': rec_id, 'name': params['name'], 'notes': params.get('notes', ''),
            'low_mhz': params['low_mhz'], 'high_mhz': params['high_mhz'],
            'points': params['points'], 'averages': params['averages'],
            'interval_s': params['interval_s'], 'max_minutes': params['max_minutes'],
            'requested_by': requested_by or '',
            'started_at': sc.utc_now_iso(), 'started_epoch': round(now, 3),
            'ended_at': None, 'ended_epoch': None, 'end_reason': None,
            'start_mhz': None, 'step_mhz': None, 'n': None,
        }
        open(data_path(rec_id), 'wb').close()
        sc.write_json_atomic(meta_path(rec_id), self.meta)

    @property
    def fast(self):
        return float(self.params['interval_s'] or 0) < SHARE_INTERVAL_S

    def wait_s(self, now):
        """Seconds until the next sweep is due (0 = now)."""
        interval = max(MIN_INTERVAL_S, float(self.params['interval_s'] or 0))
        return max(0.0, self.last_sweep_at + interval - now)

    def bytes(self):
        return self.rows * row_bytes(self.n) if self.n else 0

    def should_stop(self, now):
        if now - self.started >= float(self.params['max_minutes']) * 60:
            return 'Reached the set duration'
        if self.bytes() >= MAX_BYTES:
            return f'Reached the {MAX_BYTES // 1024 ** 3} GB size limit'
        free = disk_free(RECORDINGS_DIR)
        if free is not None and free < MIN_FREE_BYTES:
            return 'The disk is nearly full'
        return None

    def add(self, t, start_hz, delta_hz, power):
        """Append one sweep. False if it is on a different grid from the first."""
        power = np.asarray(power, dtype=np.float64)
        if self.n is None:
            self.n = int(power.size)
            self.meta.update({'start_mhz': round(start_hz / 1e6, 9), 'step_mhz': round(delta_hz / 1e6, 12),
                              'n': self.n})
            sc.write_json_atomic(meta_path(self.id), self._merged_meta())
        elif power.size != self.n or abs(start_hz / 1e6 - self.meta['start_mhz']) > 1e-6 \
                or abs(delta_hz / 1e6 - self.meta['step_mhz']) > 1e-9:
            return False
        row = np.zeros(1, dtype=row_dtype(self.n))
        row['t'] = t
        row['p'][0] = np.clip(np.round(np.nan_to_num(power, nan=-327.0) * CENTI), -32767, 32767)
        with open(data_path(self.id), 'ab') as f:
            f.write(row.tobytes())
        self.rows += 1
        lo, hi = float(power.min()), float(power.max())
        self.min_dbm = lo if self.min_dbm is None else min(self.min_dbm, lo)
        self.max_dbm = hi if self.max_dbm is None else max(self.max_dbm, hi)
        return True

    def _merged_meta(self):
        # server.py may have renamed it meanwhile: keep its name/notes.
        disk = sc.read_json(meta_path(self.id)) or {}
        out = dict(self.meta)
        for k in ('name', 'notes'):
            if k in disk:
                out[k] = disk[k]
        return out

    def finish(self, reason, now):
        self.meta.update({'ended_at': sc.utc_now_iso(), 'ended_epoch': round(now, 3), 'end_reason': reason,
                          'rows': self.rows, 'bytes': self.bytes(),
                          'min_dbm': None if self.min_dbm is None else round(self.min_dbm, 2),
                          'max_dbm': None if self.max_dbm is None else round(self.max_dbm, 2)})
        self.meta = self._merged_meta()
        sc.write_json_atomic(meta_path(self.id), self.meta)
        return self.meta

    def live(self, now, paused=None):
        return {'id': self.id, 'name': self.meta['name'], 'low_mhz': self.params['low_mhz'],
                'high_mhz': self.params['high_mhz'], 'points': self.params['points'],
                'averages': self.params['averages'], 'interval_s': self.params['interval_s'],
                'max_minutes': self.params['max_minutes'], 'started_epoch': self.meta['started_epoch'],
                'elapsed_s': round(now - self.started, 1), 'rows': self.rows, 'bytes': self.bytes(),
                'sweep_ms': self.sweep_ms, 'error': self.error, 'paused': paused, 'fast': self.fast}


def finalize_orphans(now=None, keep=None):
    """Recordings left open by a monitor that stopped mid-way: close them at
    their last row. Returns the ids closed."""
    closed = []
    try:
        names = os.listdir(RECORDINGS_DIR)
    except OSError:
        return closed
    for name in names:
        if not name.endswith('.json'):
            continue
        rec_id = name[:-5]
        if not ID_RE.match(rec_id) or rec_id == keep:
            continue
        meta = sc.read_json(meta_path(rec_id))
        if not isinstance(meta, dict) or meta.get('ended_at'):
            continue
        count = row_count(meta)
        times = read_times(meta, count - 1, 1) if count else []
        end = float(times[0]) if len(times) else float(meta.get('started_epoch') or (now or time.time()))
        meta.update({'ended_epoch': round(end, 3),
                     'ended_at': datetime.fromtimestamp(end, timezone.utc).isoformat(),
                     'end_reason': 'Interrupted (the monitor stopped)', 'rows': count,
                     'bytes': count * row_bytes(meta['n']) if meta.get('n') else 0})
        try:
            sc.write_json_atomic(meta_path(rec_id), meta)
            closed.append(rec_id)
        except OSError:
            pass
    return closed


# ------------------------------------------------------------------ reading

def row_count(meta):
    n = meta.get('n') if isinstance(meta, dict) else None
    if not n:
        return 0
    try:
        return os.path.getsize(data_path(meta['id'])) // row_bytes(n)
    except OSError:
        return 0


def read_rows(meta, first, count):
    """Structured array of rows [first, first+count) (clamped to what exists)."""
    n = meta.get('n')
    total = row_count(meta)
    first = max(0, min(int(first), total))
    count = max(0, min(int(count), total - first))
    if not n or not count:
        return np.zeros(0, dtype=row_dtype(n or 1))
    with open(data_path(meta['id']), 'rb') as f:
        f.seek(first * row_bytes(n))
        return np.fromfile(f, dtype=row_dtype(n), count=count)


def read_times(meta, first=0, count=None):
    """Epoch seconds of rows [first, first+count) without reading the powers."""
    n = meta.get('n')
    total = row_count(meta)
    first = max(0, min(int(first), total))
    count = total - first if count is None else max(0, min(int(count), total - first))
    if not n or not count:
        return np.zeros(0)
    mm = np.memmap(data_path(meta['id']), dtype=row_dtype(n), mode='r', shape=(total,))
    try:
        return np.array(mm['t'][first:first + count])
    finally:
        del mm   # releases the file on Windows, so it can be deleted


def public_meta(meta):
    """Metadata with the row count and size as they are on disk right now."""
    out = dict(meta)
    count = row_count(meta)
    out['rows'] = count
    out['bytes'] = count * row_bytes(meta['n']) if meta.get('n') else 0
    out['active'] = not meta.get('ended_at')
    end = meta.get('ended_epoch')
    if count and not end:
        t = read_times(meta, count - 1, 1)
        end = float(t[0]) if len(t) else None
    out['duration_s'] = round(max(0.0, (end or meta['started_epoch']) - meta['started_epoch']), 1)
    return out


def list_recordings():
    out = []
    try:
        names = os.listdir(RECORDINGS_DIR)
    except OSError:
        return out
    for name in names:
        if name.endswith('.json') and ID_RE.match(name[:-5]):
            meta = sc.read_json(os.path.join(RECORDINGS_DIR, name))
            if isinstance(meta, dict) and meta.get('id') == name[:-5]:
                out.append(public_meta(meta))
    out.sort(key=lambda m: m.get('started_epoch') or 0, reverse=True)
    return out


def load_meta(rec_id):
    if not ID_RE.match(rec_id or ''):
        return None
    meta = sc.read_json(meta_path(rec_id))
    return meta if isinstance(meta, dict) and meta.get('id') == rec_id else None


def wire_rows(meta, rows, first):
    """Rows in the waterfall stream's shape ({seq, t, start_mhz, step_mhz, n,
    d: base64 uint8}), so the page decodes them with the same code. seq is the
    row index + 1."""
    out = []
    for i, r in enumerate(rows):
        q = wf.quantize(r['p'].astype(np.float64) / CENTI)
        out.append({'seq': first + i + 1, 't': round(float(r['t']), 3), 'start_mhz': meta['start_mhz'],
                    'step_mhz': meta['step_mhz'], 'n': int(meta['n']),
                    'd': base64.b64encode(q.tobytes()).decode('ascii')})
    return out


def overview(meta, bins):
    """Whole recording squeezed to ``bins`` time slots x OVERVIEW_COLS
    frequency columns, max-pooled both ways (a short burst still shows), as
    quantized bytes. Slots with no sweep (a pause) are None."""
    n = meta.get('n')
    total = row_count(meta)
    bins = max(1, min(int(bins), OVERVIEW_BINS_MAX))
    if not n or not total:
        return {'bins': bins, 't0': meta.get('started_epoch'), 't1': meta.get('started_epoch'),
                'cols': 0, 'rows': [None] * bins}
    times = read_times(meta)
    t0, t1 = float(times[0]), float(times[-1])
    span = max(t1 - t0, 1e-6)
    slot = np.minimum(((times - t0) / span * bins).astype(np.int64), bins - 1)
    factor = max(1, math.ceil(n / OVERVIEW_COLS))
    cols = math.ceil(n / factor)
    acc = np.full((bins, cols), -32768, dtype=np.int32)
    seen = np.zeros(bins, dtype=bool)
    chunk = 2000
    for first in range(0, total, chunk):
        rows = read_rows(meta, first, chunk)
        p = rows['p'].astype(np.int32)
        pad = cols * factor - n
        if pad:
            p = np.pad(p, ((0, 0), (0, pad)), constant_values=-32768)
        pooled = p.reshape(len(rows), cols, factor).max(axis=2)
        s = slot[first:first + len(rows)]
        np.maximum.at(acc, s, pooled)
        seen[s] = True
    out = []
    for b in range(bins):
        if not seen[b]:
            out.append(None)
        else:
            q = wf.quantize(acc[b] / CENTI)
            out.append(base64.b64encode(q.tobytes()).decode('ascii'))
    return {'bins': bins, 't0': t0, 't1': t1, 'cols': cols, 'rows': out}


def csv_lines(meta, chunk=500):
    """The recording as CSV: one line per sweep, one column per frequency."""
    n = meta['n']
    freqs = meta['start_mhz'] + np.arange(n) * meta['step_mhz']
    yield 'time_utc,epoch_s,' + ','.join(f'{f:.6f}' for f in freqs) + '\n'
    total = row_count(meta)
    for first in range(0, total, chunk):
        rows = read_rows(meta, first, chunk)
        lines = []
        for r in rows:
            t = float(r['t'])
            stamp = datetime.fromtimestamp(t, timezone.utc).isoformat(timespec='milliseconds')
            lines.append(f'{stamp},{t:.3f},' + ','.join(f'{v / CENTI:.2f}' for v in r['p'].tolist()))
        yield '\n'.join(lines) + '\n'
