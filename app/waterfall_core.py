"""Spectrum waterfall for the 7881SA -- shared core.

Two streams, both written by ``spectrum_monitor.py`` (the analyzer's only
driver) and served incrementally by ``server.py``:

  full   one row per monitoring sweep (5-6730 MHz, max-pooled to ~1000
         columns). Free -- those sweeps happen anyway -- so it is always on.
  focus  a span an operator picks (e.g. 900-930 MHz), swept at high
         resolution ~5x a second, only while someone is watching: the page
         renews a request file (``FOCUS_TTL_S``) and the monitor stops
         sweeping it once the request lapses. An equipment test pre-empts it.

Rows are quantized to one byte per point (``QUANT_STEP_DB`` steps above
``QUANT_OFFSET_DBM``) and base64'd, so a 480-row buffer is ~650 KB on disk and
each poll only carries the rows it hasn't seen (``rows_since``).
"""
import base64
import math
import os
import time

import numpy as np

import spectrum_core as sc

FULL_PATH = os.path.join(sc.SPECTRUM_DIR, 'spectrum_waterfall_full.json')
# The newest full-span rows, rewritten every sweep; FULL_PATH (the whole
# history, ~1-2 MB) is only rewritten every FULL_SAVE_INTERVAL_S. Readers merge
# the two (merge_tail) so new rows still show up within one sweep.
FULL_TAIL_PATH = os.path.join(sc.SPECTRUM_DIR, 'spectrum_waterfall_full_tail.json')
FOCUS_PATH = os.path.join(sc.SPECTRUM_DIR, 'spectrum_waterfall_focus.json')
FOCUS_REQUEST_PATH = os.path.join(sc.SPECTRUM_DIR, 'spectrum_focus.json')

QUANT_OFFSET_DBM = -170.0
QUANT_STEP_DB = 0.75            # 255 steps -> -170 .. +21.25 dBm

FULL_COLS = 1000
# A full-span sweep takes ~0.52 s on the unit at 8001 x 5 and ~0.26 s for the
# 1-average display-only sweeps. While nothing else needs the analyzer the
# monitor sweeps back to back (at most one per FULL_MIN_INTERVAL_S) so the
# waterfall and trace move live; anomaly detection still only consumes one
# sweep per scan.interval_s, so its timing semantics don't change.
FULL_MIN_INTERVAL_S = 0.25
FULL_ROWS = 1440                # ~6 min at ~4 rows/s
FULL_SAVE_INTERVAL_S = 5.0      # whole-history rewrite; the tail file covers the gap
FULL_TAIL_ROWS = 40             # 2x the rows in FULL_SAVE_INTERVAL_S at the fastest rate (4/s)
FOCUS_ROWS = 600                # ~2 min at ~5 rows/s
FOCUS_POINTS = 1001
FOCUS_AVERAGES = 3
# A 1001-point focus sweep takes ~0.05 s, so the gap between them is what sets
# the rate. Kept above zero so the focus file (rewritten whole) stays sane.
FOCUS_INTERVAL_S = 0.15
FOCUS_SAVE_INTERVAL_S = 0.4     # the focus file is rewritten at most ~2.5x a second
FOCUS_TTL_S = 30.0
FOCUS_MIN_SPAN_MHZ = 0.01
FOCUS_MAX_SPAN_MHZ = 200.0      # one hardware measurement span (spec: up to 220 MHz)
ANALYZER_MIN_MHZ = 5.0
ANALYZER_MAX_MHZ = 6730.0


def quantize(power_dbm):
    q = np.round((np.asarray(power_dbm, dtype=np.float64) - QUANT_OFFSET_DBM) / QUANT_STEP_DB)
    return np.clip(np.nan_to_num(q, nan=0, neginf=0, posinf=255), 0, 255).astype(np.uint8)


def dequantize(q):
    return QUANT_OFFSET_DBM + np.asarray(q, dtype=np.float64) * QUANT_STEP_DB


def _grid_key(row):
    return (row['start_mhz'], row['step_mhz'], row['n'])


class WaterfallBuffer:
    """Rolling rows for one stream, persisted so a monitor restart keeps history.

    ``seq`` only ever increases (it survives restarts via the file), which is
    what lets a client ask for "rows after N" and notice a reset when N is no
    longer in the buffer. A grid change (new focus span, analyzer limits) clears
    the buffer: rows on two grids can't share one picture.
    """

    def __init__(self, path, max_rows, cols=None, tail_path=None, tail_rows=0):
        self.path = path
        self.max_rows = int(max_rows)
        self.cols = cols
        self.tail_path = tail_path
        self.tail_rows = int(tail_rows)
        self.rows = []
        self.seq = 0
        self._saved_at = 0.0
        self._dirty = False
        self._tail_dirty = False
        prev = sc.read_json(path) or {}
        if tail_path:
            prev = merge_tail(prev, sc.read_json(tail_path)) or {}
        if isinstance(prev.get('rows'), list):
            self.rows = prev['rows'][-self.max_rows:]
            self.seq = int(prev.get('seq') or (self.rows[-1]['seq'] if self.rows else 0))

    def add(self, start_hz, delta_hz, power, t=None):
        power = np.asarray(power, dtype=np.float32)
        if self.cols and power.size > self.cols:
            pooled, factor = sc.downsample_max(power, self.cols)
            # A pooled column spans `factor` bins; label it by its centre.
            start_hz = start_hz + (factor - 1) / 2 * delta_hz
            delta_hz *= factor
            power = pooled
        row = {
            'seq': self.seq + 1,
            't': round(float(time.time() if t is None else t), 3),
            'start_mhz': round(float(start_hz) / 1e6, 6),
            'step_mhz': round(float(delta_hz) / 1e6, 9),
            'n': int(power.size),
            'd': base64.b64encode(quantize(power).tobytes()).decode('ascii'),
        }
        if self.rows and _grid_key(self.rows[-1]) != _grid_key(row):
            self.rows = []
        self.seq += 1
        self.rows.append(row)
        if len(self.rows) > self.max_rows:
            del self.rows[:len(self.rows) - self.max_rows]
        self._dirty = True
        self._tail_dirty = True
        return row

    def clear(self):
        if self.rows:
            self.rows = []
            self._dirty = True
            self._tail_dirty = True

    def save_tail(self):
        """Rewrite the small tail file (newest rows) if anything changed."""
        if not self.tail_path or not self._tail_dirty:
            return False
        sc.write_json_atomic(self.tail_path, {'version': 1, 'seq': self.seq, 'saved_at': time.time(),
                                              'rows': self.rows[-self.tail_rows:]})
        self._tail_dirty = False
        return True

    def save(self, min_interval=0.0):
        now = time.time()
        if not self._dirty or now - self._saved_at < min_interval:
            return False
        sc.write_json_atomic(self.path, {'version': 1, 'seq': self.seq, 'saved_at': now,
                                         'quant': {'offset_dbm': QUANT_OFFSET_DBM, 'step_db': QUANT_STEP_DB},
                                         'rows': self.rows})
        self._saved_at = now
        self._dirty = False
        return True


def merge_tail(doc, tail):
    """The full-history doc with the newer rows of the tail doc appended.

    The tail always holds the newest rows. History rows are kept only where
    they lead straight into the tail (consecutive seq, same grid); otherwise
    (grid change, or a history file older than the tail reaches) the tail
    alone is returned and clients reset onto it."""
    trows = (tail or {}).get('rows') or []
    if not trows:
        # An empty but current tail means the buffer was cleared since the
        # history was written: that history is on an old grid.
        if tail and doc and int(tail.get('seq') or 0) >= int(doc.get('seq') or 0):
            return dict(doc, rows=[], seq=int(tail.get('seq') or 0))
        return doc
    hrows = [r for r in ((doc or {}).get('rows') or []) if r['seq'] < trows[0]['seq']]
    if hrows and (hrows[-1]['seq'] != trows[0]['seq'] - 1 or _grid_key(hrows[-1]) != _grid_key(trows[0])):
        hrows = []
    out = dict(doc or {})
    out['rows'] = hrows + trows
    out['seq'] = max(int(out.get('seq') or 0), int(tail.get('seq') or 0))
    return out


def rows_since(doc, since, limit=None):
    """(rows, reset) for a client that last saw ``since``.

    ``reset`` means the client's rows can't be extended (first call, buffer
    cleared by a grid change, or the client fell further behind than the
    buffer holds) and it should replace what it has with ``rows``.
    """
    rows = (doc or {}).get('rows') or []
    if not rows:
        return [], since is not None and since > 0
    first, last = rows[0]['seq'], rows[-1]['seq']
    if since is None or since < first - 1 or since > last:
        out, reset = rows, True
    else:
        out, reset = [r for r in rows if r['seq'] > since], False
    if limit:
        out = out[-limit:]
    return out, reset


def validate_focus(raw):
    """{low_mhz, high_mhz} or {center_mhz, span_mhz} -> (center_hz, span_hz) | errors."""
    if not isinstance(raw, dict):
        return None, ['Body must be a JSON object']
    try:
        if raw.get('low_mhz') is not None and raw.get('high_mhz') is not None:
            lo, hi = float(raw['low_mhz']), float(raw['high_mhz'])
            if lo > hi:
                lo, hi = hi, lo
            center, span = (lo + hi) / 2, hi - lo
        else:
            center, span = float(raw['center_mhz']), float(raw['span_mhz'])
        if not (math.isfinite(center) and math.isfinite(span)):
            raise ValueError
    except (TypeError, ValueError, KeyError):
        return None, ['Give low_mhz/high_mhz or center_mhz/span_mhz as numbers']
    errors = []
    if not FOCUS_MIN_SPAN_MHZ <= span <= FOCUS_MAX_SPAN_MHZ:
        errors.append(f'Focus span must be between {FOCUS_MIN_SPAN_MHZ * 1000:g} kHz and '
                      f'{FOCUS_MAX_SPAN_MHZ:g} MHz (one analyzer measurement)')
    if center - span / 2 < ANALYZER_MIN_MHZ or center + span / 2 > ANALYZER_MAX_MHZ:
        errors.append(f'Focus span must lie within {ANALYZER_MIN_MHZ:g}-{ANALYZER_MAX_MHZ:g} MHz')
    return (center * 1e6, span * 1e6), errors


def read_focus_request(now=None):
    """The current focus request, or None when there is none or it has lapsed."""
    req = sc.read_json(FOCUS_REQUEST_PATH)
    if not isinstance(req, dict) or not req.get('center_hz') or not req.get('span_hz'):
        return None
    if float(req.get('expires_epoch') or 0) < (time.time() if now is None else now):
        return None
    return req


def public_focus(req):
    if not req:
        return None
    return {'center_mhz': round(req['center_hz'] / 1e6, 6), 'span_mhz': round(req['span_hz'] / 1e6, 6),
            'low_mhz': round((req['center_hz'] - req['span_hz'] / 2) / 1e6, 6),
            'high_mhz': round((req['center_hz'] + req['span_hz'] / 2) / 1e6, 6),
            'requested_by': req.get('requested_by', ''), 'requested_at': req.get('requested_at'),
            'expires_epoch': req.get('expires_epoch')}
