"""Analysis tools for the 7881SA -- shared core.

Everything here is pure (numpy + JSON files); ``spectrum_monitor.py`` runs the
sweeps, ``server.py`` validates input and serves results.

  measurement jobs   one-off requests the monitor runs between sweeps:
                     channel power / occupied bandwidth / ACPR ("measure"),
                     the unit's Automatic Carrier Extraction ("ace"), and
                     learning a limit mask from the band as it is ("mask_learn").
  lab                two analyzer setting sets (detector, RBW, attenuation,
                     averages, optimization) swept alternately on one span, so
                     the page can show what each setting does. Keep-alive like
                     the waterfall focus.
  occupancy          per-frequency "busy" counts by hour of day and by date,
                     accumulated from the monitoring sweeps.
  masks              limit lines over a band, checked with their own sweeps;
                     a breach raises an incident.
  carrier watch      DVB-S/S2 carriers checked in turn with the demodulator;
                     SNR history, an incident when SNR drops or lock is lost.
  health             the unit's getStatus distilled (temperatures, voltages,
                     clock, time sync, licence).

Settings the unit accepts, read from its web GUI's JSON schema and checked on
the unit (2026-11-27): detectorMode Normal|Peak; client.rbwMode Manual with
rbw 1 Hz-15 MHz (Auto ties RBW to span/points); attenuation 0-45 dB with
autoAttenuation false (it clamps above 45); numAverages >= 1; optimization
Speed|Spurious. The licence reports one RF switch port, so cross-pol and
multi-input features are not offered.
"""
import base64
import math
import os
import re
import secrets
import time
from datetime import datetime

import numpy as np

import spectrum_core as sc
import waterfall_core as wf

JOB_PATH = os.path.join(sc.SPECTRUM_DIR, 'analysis_job.json')
JOB_RESULT_PATH = os.path.join(sc.SPECTRUM_DIR, 'analysis_result.json')
LAB_REQUEST_PATH = os.path.join(sc.SPECTRUM_DIR, 'analysis_lab.json')
LAB_STATE_PATH = os.path.join(sc.SPECTRUM_DIR, 'analysis_lab_state.json')
OCCUPANCY_PATH = os.path.join(sc.SPECTRUM_DIR, 'occupancy.json')
MASKS_PATH = os.path.join(sc.SPECTRUM_DIR, 'masks.json')
MASKS_STATE_PATH = os.path.join(sc.SPECTRUM_DIR, 'masks_state.json')
CARRIERS_PATH = os.path.join(sc.SPECTRUM_DIR, 'carriers.json')
CARRIERS_STATE_PATH = os.path.join(sc.SPECTRUM_DIR, 'carriers_state.json')
HEALTH_PATH = os.path.join(sc.SPECTRUM_DIR, 'analyzer_health.json')

JOB_MAX_AGE_S = 60.0
LAB_TTL_S = 30.0
HEALTH_INTERVAL_S = 60.0
MAX_SPAN_MHZ = wf.FOCUS_MAX_SPAN_MHZ
MIN_SPAN_MHZ = wf.FOCUS_MIN_SPAN_MHZ
DETECTORS = ('Normal', 'Peak')
OPTIMIZATIONS = ('Speed', 'Spurious')
MAX_ATTENUATION_DB = 45
MAX_AVERAGES = 256
RBW_MIN_KHZ = 0.001
RBW_MAX_KHZ = 15000.0
POINTS_CHOICES = (501, 1001, 2001, 4001)
ID_RE = re.compile(r'^[a-z0-9-]{1,40}$')


def new_id(prefix):
    return f'{prefix}-{secrets.token_hex(4)}'


def _f(raw, key, default=None):
    v = raw.get(key, default) if isinstance(raw, dict) else default
    if v in (None, ''):
        return default
    v = float(v)
    if not math.isfinite(v):
        raise ValueError(key)
    return v


def _band(raw, errors, max_span=MAX_SPAN_MHZ):
    try:
        lo, hi = _f(raw, 'low_mhz'), _f(raw, 'high_mhz')
        if lo is None or hi is None:
            raise ValueError
    except (TypeError, ValueError):
        errors.append('Give the band as low_mhz and high_mhz')
        return None, None
    if lo > hi:
        lo, hi = hi, lo
    if not MIN_SPAN_MHZ <= hi - lo <= max_span:
        errors.append(f'The band must be {MIN_SPAN_MHZ * 1000:g} kHz to {max_span:g} MHz wide')
    if lo < wf.ANALYZER_MIN_MHZ or hi > wf.ANALYZER_MAX_MHZ:
        errors.append(f'The band must lie within {wf.ANALYZER_MIN_MHZ:g}-{wf.ANALYZER_MAX_MHZ:g} MHz')
    return lo, hi


# --------------------------------------------------------- analyzer settings

def validate_settings(raw, errors, label=''):
    """Analyzer setting overrides from a form -> canonical dict."""
    raw = raw if isinstance(raw, dict) else {}
    pre = f'{label}: ' if label else ''
    s = {'detector': 'Normal', 'rbw_khz': None, 'attenuation_db': None, 'averages': 3,
         'optimization': 'Speed'}
    if raw.get('detector') not in (None, ''):
        if raw['detector'] in DETECTORS:
            s['detector'] = raw['detector']
        else:
            errors.append(f'{pre}detector must be Normal or Peak')
    if raw.get('optimization') not in (None, ''):
        if raw['optimization'] in OPTIMIZATIONS:
            s['optimization'] = raw['optimization']
        else:
            errors.append(f'{pre}optimization must be Speed or Spurious')
    try:
        rbw = _f(raw, 'rbw_khz')
        if rbw is not None:
            if not RBW_MIN_KHZ <= rbw <= RBW_MAX_KHZ:
                errors.append(f'{pre}RBW must be 1 Hz to 15 MHz')
            s['rbw_khz'] = rbw
        att = _f(raw, 'attenuation_db')
        if att is not None:
            if not 0 <= att <= MAX_ATTENUATION_DB:
                errors.append(f'{pre}attenuation must be 0-{MAX_ATTENUATION_DB} dB')
            s['attenuation_db'] = int(round(att))
        avg = _f(raw, 'averages')
        if avg is not None:
            if not 1 <= avg <= MAX_AVERAGES:
                errors.append(f'{pre}averages must be 1-{MAX_AVERAGES}')
            s['averages'] = int(avg)
    except (TypeError, ValueError):
        errors.append(f'{pre}RBW, attenuation and averages must be numbers')
    return s


def overrides(settings):
    """Canonical settings -> SpectrumAnalyzerClient.sweep(overrides=...)."""
    hw = {'detectorMode': settings.get('detector', 'Normal'),
          'optimization': settings.get('optimization', 'Speed')}
    client = {}
    if settings.get('rbw_khz'):
        mhz = settings['rbw_khz'] / 1000
        client['rbwMode'] = 'Manual'
        hw['rbw'] = {'freq': mhz, 'units': 'MHz'}
        hw['vbw'] = {'freq': mhz * 1.25, 'units': 'MHz'}
    if settings.get('attenuation_db') is not None:
        hw['autoAttenuation'] = False
        hw['attenuation'] = int(settings['attenuation_db'])
    return {'hardware': hw, 'client': client}


def echoed(resp_settings):
    """What the unit says it actually used (getTrace echoes desiredSettings)."""
    hw = (resp_settings or {}).get('hardware') or {}
    client = (resp_settings or {}).get('client') or {}
    rbw = hw.get('rbw') or {}
    mult = {'Hz': 1e-3, 'kHz': 1, 'KHz': 1, 'MHz': 1e3, 'GHz': 1e6}
    try:
        rbw_khz = float(rbw.get('freq')) * mult.get(rbw.get('units', 'MHz'), 1e3)
    except (TypeError, ValueError):
        rbw_khz = None
    return {'detector': hw.get('detectorMode'), 'rbw_khz': rbw_khz, 'rbw_mode': client.get('rbwMode'),
            'attenuation_db': hw.get('attenuation'), 'auto_attenuation': hw.get('autoAttenuation'),
            'averages': hw.get('numAverages'), 'optimization': hw.get('optimization')}


# ------------------------------------------------------------ measurements

def _lin(dbm):
    return np.power(10.0, np.asarray(dbm, dtype=np.float64) / 10.0)


def _db(mw):
    return float(10.0 * np.log10(max(float(mw), 1e-30)))


def freqs_hz(start_hz, delta_hz, n):
    return start_hz + np.arange(n) * delta_hz


def channel_power(power, start_hz, delta_hz, lo_hz, hi_hz, rbw_hz):
    """Integrated power (dBm) of [lo, hi] from a trace: each bin holds the
    power in one RBW, so the sum over bins is scaled by bin spacing / RBW.
    Half-open [lo, hi): abutting channels (ACPR) never share an edge bin."""
    f = freqs_hz(start_hz, delta_hz, len(power))
    eps = delta_hz * 1e-6
    sel = (f >= lo_hz - eps) & (f < hi_hz - eps)
    if not sel.any() or not rbw_hz:
        return None
    return _db(_lin(power[sel]).sum() * delta_hz / rbw_hz)


def occupied_bandwidth(power, start_hz, delta_hz, lo_hz, hi_hz, pct=99.0):
    """(width_hz, low_hz, high_hz) holding pct % of the power within [lo, hi]."""
    f = freqs_hz(start_hz, delta_hz, len(power))
    sel = (f >= lo_hz) & (f <= hi_hz)
    if sel.sum() < 2:
        return None
    lin = _lin(power[sel])
    cum = np.cumsum(lin) / lin.sum()
    tail = (1 - pct / 100) / 2
    i0 = int(np.searchsorted(cum, tail))
    i1 = int(np.searchsorted(cum, 1 - tail))
    fs = f[sel]
    i1 = min(i1, len(fs) - 1)
    return float(fs[i1] - fs[i0] + delta_hz), float(fs[i0]), float(fs[i1])


def noise_floor(power, start_hz=None, delta_hz=None, exclude=None):
    """20th percentile of the trace, optionally ignoring [lo, hi] Hz ranges."""
    p = np.asarray(power, dtype=np.float64)
    if exclude and start_hz is not None:
        f = freqs_hz(start_hz, delta_hz, len(p))
        keep = np.ones(len(p), dtype=bool)
        for lo, hi in exclude:
            keep &= ~((f >= lo) & (f <= hi))
        if keep.sum() >= 10:
            p = p[keep]
    return float(np.percentile(p, 20))


def validate_measure(raw):
    errors = []
    lo, hi = _band(raw, errors, max_span=MAX_SPAN_MHZ / 3)
    adj = None
    try:
        off = _f(raw, 'adjacent_offset_mhz')
        width = _f(raw, 'adjacent_width_mhz')
        limit = _f(raw, 'acpr_limit_dbc')
    except (TypeError, ValueError):
        errors.append('Adjacent channel offset/width/limit must be numbers')
        off = width = limit = None
    if off or width:
        if not (off and width and off > 0 and width > 0):
            errors.append('Give both the adjacent channel offset and width (MHz)')
        else:
            adj = {'offset_mhz': off, 'width_mhz': width, 'limit_dbc': limit}
    settings = validate_settings(raw.get('settings'), errors)
    if settings['averages'] == 3 and not (raw.get('settings') or {}).get('averages'):
        settings['averages'] = 10
    try:
        obw_pct = _f(raw, 'obw_pct', 99.0)
        if not 50 <= obw_pct <= 99.9:
            errors.append('Occupied bandwidth % must be 50-99.9')
    except (TypeError, ValueError):
        obw_pct = 99.0
        errors.append('Occupied bandwidth % must be a number')
    if lo is None:
        return None, errors
    ch = hi - lo
    reach = (adj['offset_mhz'] + adj['width_mhz'] / 2) if adj else ch / 2
    span = min(MAX_SPAN_MHZ, max(2 * reach + ch * 0.5, ch * 2))
    center = (lo + hi) / 2
    if center - span / 2 < wf.ANALYZER_MIN_MHZ or center + span / 2 > wf.ANALYZER_MAX_MHZ:
        errors.append('The channel (with its adjacent channels) runs off the analyzer range')
    return {'low_mhz': lo, 'high_mhz': hi, 'adjacent': adj, 'settings': settings, 'obw_pct': obw_pct,
            'center_hz': center * 1e6, 'span_hz': span * 1e6, 'points': 2001}, errors


def measure_result(p, start_hz, delta_hz, power, used, ace_carriers=None):
    """The numbers the Measure tab shows, from one (averaged) sweep."""
    power = np.asarray(power, dtype=np.float64)
    lo, hi = p['low_mhz'] * 1e6, p['high_mhz'] * 1e6
    rbw_hz = (used.get('rbw_khz') or 0) * 1e3 or 2 * delta_hz
    cp = channel_power(power, start_hz, delta_hz, lo, hi, rbw_hz)
    obw = occupied_bandwidth(power, start_hz, delta_hz, lo, hi, p['obw_pct'])
    f = freqs_hz(start_hz, delta_hz, len(power))
    sel = (f >= lo) & (f <= hi)
    peak_i = int(np.argmax(np.where(sel, power, -np.inf)))
    excl = [(lo, hi)]
    out = {'channel_power_dbm': None if cp is None else round(cp, 2),
           'peak_dbm': round(float(power[peak_i]), 2), 'peak_mhz': round(float(f[peak_i]) / 1e6, 6),
           'obw_mhz': None, 'obw_low_mhz': None, 'obw_high_mhz': None,
           'rbw_khz': round(rbw_hz / 1e3, 4), 'bin_khz': round(delta_hz / 1e3, 4)}
    if obw:
        out.update({'obw_mhz': round(obw[0] / 1e6, 6), 'obw_low_mhz': round(obw[1] / 1e6, 6),
                    'obw_high_mhz': round(obw[2] / 1e6, 6)})
    adj = p.get('adjacent')
    if adj and cp is not None:
        sides = []
        for sign, name in ((-1, 'lower'), (1, 'upper')):
            c = (lo + hi) / 2 + sign * adj['offset_mhz'] * 1e6
            a_lo, a_hi = c - adj['width_mhz'] * 5e5, c + adj['width_mhz'] * 5e5
            excl.append((a_lo, a_hi))
            ap = channel_power(power, start_hz, delta_hz, a_lo, a_hi, rbw_hz)
            dbc = None if ap is None else round(ap - cp, 2)
            sides.append({'side': name, 'low_mhz': round(a_lo / 1e6, 6), 'high_mhz': round(a_hi / 1e6, 6),
                          'power_dbm': None if ap is None else round(ap, 2), 'dbc': dbc,
                          'pass': None if dbc is None or adj.get('limit_dbc') is None else dbc <= adj['limit_dbc']})
        out['acpr'] = sides
        verdicts = [s['pass'] for s in sides if s['pass'] is not None]
        out['acpr_pass'] = all(verdicts) if verdicts else None
    floor = noise_floor(power, start_hz, delta_hz, excl)
    out['noise_floor_dbm'] = round(floor, 2)
    out['peak_to_floor_db'] = round(out['peak_dbm'] - floor, 2)
    # The unit's own band power for the carrier ACE finds over this channel,
    # as an independent check of the integrated figure.
    if ace_carriers:
        best = None
        for c in ace_carriers:
            t = c.get('transformedCarrier') or {}
            fc = t.get('centerFrequency')
            if fc is not None and lo <= fc <= hi and (best is None or (t.get('bandPower') or -999) > best['band_power_dbm']):
                best = {'center_mhz': round(fc / 1e6, 6), 'span_mhz': round((t.get('span') or 0) / 1e6, 6),
                        'band_power_dbm': round(float(t.get('bandPower')), 2)}
        out['ace'] = best
    return out


def trace_payload(start_hz, delta_hz, power, max_points=2001):
    """A trace for the page: max-pooled to max_points, rounded to 0.01 dB."""
    power = np.asarray(power, dtype=np.float32)
    if power.size > max_points:
        pooled, factor = sc.downsample_max(power, max_points)
        start_hz = start_hz + (factor - 1) / 2 * delta_hz
        delta_hz *= factor
        power = pooled
    return {'start_mhz': round(start_hz / 1e6, 9), 'step_mhz': round(delta_hz / 1e6, 12),
            'n': int(power.size), 'dbm': np.round(power.astype(np.float64), 2).tolist()}


# -------------------------------------------------------------------- ACE

def validate_ace(raw):
    errors = []
    lo, hi = _band(raw, errors)
    try:
        excursion = _f(raw, 'peak_excursion_db', 10.0)
        if not 1 <= excursion <= 60:
            errors.append('Peak excursion must be 1-60 dB')
    except (TypeError, ValueError):
        excursion = 10.0
        errors.append('Peak excursion must be a number')
    settings = validate_settings(raw.get('settings'), errors)
    if lo is None:
        return None, errors
    return {'low_mhz': lo, 'high_mhz': hi, 'peak_excursion_db': excursion, 'settings': settings,
            'center_hz': (lo + hi) / 2 * 1e6, 'span_hz': (hi - lo) * 1e6, 'points': 2001}, errors


def ace_options(excursion_db):
    return {'options': {'acePeakExcursion': float(excursion_db), 'noiseFloor': 10.0,
                        'spanDeterminationChoice': 'Use Peak Excursion'}}


def ace_result(resp):
    out = []
    for c in (resp or {}).get('carriers') or []:
        m = c.get('measuredCarrier') or {}
        t = c.get('transformedCarrier') or {}
        try:
            out.append({'center_mhz': round(float(t.get('centerFrequency', m.get('centerFrequency'))) / 1e6, 6),
                        'span_mhz': round(float(t.get('span', m.get('span'))) / 1e6, 6),
                        'peak_mhz': round(float(m.get('peakFrequency')) / 1e6, 6),
                        'peak_dbm': round(float(m.get('peakPower')), 2),
                        'band_power_dbm': round(float(t.get('bandPower')), 2)})
        except (TypeError, ValueError):
            continue
    out.sort(key=lambda c: c['center_mhz'])
    return out


# ------------------------------------------------------------------ masks

MASK_MAX = 20
MASK_POINTS_MAX = 200


def validate_mask(raw, index=0):
    errors = []
    pre = f'Mask {index + 1}: '
    if not isinstance(raw, dict):
        return None, [pre + 'must be an object']
    lo, hi = _band(raw, errors)
    errors = [pre + e for e in errors]
    name = str(raw.get('name') or '').strip()[:60] or (f'{lo:g}-{hi:g} MHz' if lo is not None else 'Mask')
    pts = []
    try:
        for pnt in raw.get('limit') or []:
            mhz, dbm = float(pnt[0]), float(pnt[1])
            if not (math.isfinite(mhz) and math.isfinite(dbm)):
                raise ValueError
            pts.append([round(mhz, 6), round(dbm, 2)])
    except (TypeError, ValueError, IndexError):
        errors.append(pre + 'limit points must be [MHz, dBm] pairs')
    if raw.get('flat_dbm') not in (None, '') and lo is not None:
        try:
            v = float(raw['flat_dbm'])
            pts = [[lo, v], [hi, v]]
        except (TypeError, ValueError):
            errors.append(pre + 'flat limit must be a number')
    pts.sort(key=lambda p: p[0])
    if len(pts) < 2:
        errors.append(pre + 'needs a limit (a flat level or at least two points)')
    if len(pts) > MASK_POINTS_MAX:
        errors.append(pre + f'at most {MASK_POINTS_MAX} limit points')
    try:
        interval = _f(raw, 'interval_s', 10.0)
        breach_sweeps = int(_f(raw, 'breach_sweeps', 2))
        if not 2 <= interval <= 3600:
            errors.append(pre + 'check interval must be 2-3600 s')
        if not 1 <= breach_sweeps <= 20:
            errors.append(pre + 'breach sweeps must be 1-20')
    except (TypeError, ValueError):
        interval, breach_sweeps = 10.0, 2
        errors.append(pre + 'interval and breach sweeps must be numbers')
    severity = str(raw.get('severity') or 'medium').lower()
    if severity not in ('low', 'medium', 'high', 'critical'):
        errors.append(pre + 'severity must be low, medium, high or critical')
    mid = str(raw.get('id') or '') or new_id('mask')
    if not ID_RE.match(mid):
        errors.append(pre + 'bad id')
    return {'id': mid, 'name': name, 'enabled': bool(raw.get('enabled', True)), 'low_mhz': lo, 'high_mhz': hi,
            'limit': pts, 'interval_s': interval, 'breach_sweeps': breach_sweeps, 'severity': severity,
            'points': 1001}, errors


def validate_masks(raw):
    items = (raw or {}).get('masks') if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return None, ['Body must be {"masks": [...]}']
    if len(items) > MASK_MAX:
        return None, [f'At most {MASK_MAX} masks']
    out, errors = [], []
    for i, m in enumerate(items):
        v, e = validate_mask(m, i)
        errors += e
        if v:
            out.append(v)
    if len({m['id'] for m in out}) != len(out):
        errors.append('Mask ids must be unique')
    return out, errors


def limit_at(limit, f_mhz):
    xs = np.array([p[0] for p in limit])
    ys = np.array([p[1] for p in limit])
    return np.interp(f_mhz, xs, ys)


def evaluate_mask(mask, start_hz, delta_hz, power):
    """{breach, worst_margin_db (power - limit, max), worst_mhz, over_mhz} for one sweep."""
    power = np.asarray(power, dtype=np.float64)
    f = freqs_hz(start_hz, delta_hz, len(power)) / 1e6
    sel = (f >= mask['low_mhz']) & (f <= mask['high_mhz'])
    if not sel.any():
        return {'breach': False, 'worst_margin_db': None, 'worst_mhz': None, 'over_mhz': 0.0}
    margin = power[sel] - limit_at(mask['limit'], f[sel])
    i = int(np.argmax(margin))
    over = margin > 0
    return {'breach': bool(over.any()), 'worst_margin_db': round(float(margin[i]), 2),
            'worst_mhz': round(float(f[sel][i]), 6), 'worst_dbm': round(float(power[sel][i]), 2),
            'over_mhz': round(float(over.sum() * delta_hz / 1e6), 6)}


def learn_limit(maxhold, start_hz, delta_hz, lo_mhz, hi_mhz, margin_db, segments=40):
    """A limit line from the band as it is: the max-hold, smoothed upward
    (each segment takes its highest level), plus a margin."""
    f = freqs_hz(start_hz, delta_hz, len(maxhold)) / 1e6
    sel = (f >= lo_mhz) & (f <= hi_mhz)
    fs, ps = f[sel], np.asarray(maxhold, dtype=np.float64)[sel]
    if fs.size < 2:
        return []
    edges = np.linspace(fs[0], fs[-1], segments + 1)
    pts = []
    for a, b in zip(edges[:-1], edges[1:]):
        seg = ps[(fs >= a) & (fs <= b)]
        if seg.size:
            level = round(float(seg.max()) + margin_db, 1)
            pts += [[round(float(a), 6), level], [round(float(b), 6), level]]
    # Collapse equal neighbours so the polyline stays short.
    out = [pts[0]]
    for p in pts[1:]:
        if p[1] == out[-1][1] and len(out) >= 2 and out[-2][1] == p[1]:
            out[-1] = p
        else:
            out.append(p)
    return out


def validate_learn(raw):
    errors = []
    lo, hi = _band(raw, errors)
    try:
        margin = _f(raw, 'margin_db', 6.0)
        sweeps = int(_f(raw, 'sweeps', 20))
        if not 0 <= margin <= 40:
            errors.append('Margin must be 0-40 dB')
        if not 3 <= sweeps <= 200:
            errors.append('Sweeps must be 3-200')
    except (TypeError, ValueError):
        margin, sweeps = 6.0, 20
        errors.append('Margin and sweeps must be numbers')
    if lo is None:
        return None, errors
    return {'low_mhz': lo, 'high_mhz': hi, 'margin_db': margin, 'sweeps': sweeps,
            'center_hz': (lo + hi) / 2 * 1e6, 'span_hz': (hi - lo) * 1e6, 'points': 1001}, errors


def validate_job(raw):
    """{kind, params} -> (job, errors)."""
    if not isinstance(raw, dict):
        return None, ['Body must be a JSON object']
    kind = raw.get('kind')
    fn = {'measure': validate_measure, 'ace': validate_ace, 'mask_learn': validate_learn}.get(kind)
    if fn is None:
        return None, ['kind must be measure, ace or mask_learn']
    params, errors = fn(raw.get('params') or {})
    return {'kind': kind, 'params': params}, errors


# -------------------------------------------------------------------- lab

def validate_lab(raw):
    errors = []
    lo, hi = _band(raw, errors)
    try:
        points = int(_f(raw, 'points', 1001))
        if points not in POINTS_CHOICES:
            errors.append(f'Points must be one of {", ".join(map(str, POINTS_CHOICES))}')
    except (TypeError, ValueError):
        points = 1001
        errors.append('Points must be a number')
    a = validate_settings(raw.get('a'), errors, 'A')
    b = validate_settings(raw.get('b'), errors, 'B') if raw.get('b') else None
    if lo is None:
        return None, errors
    return {'low_mhz': lo, 'high_mhz': hi, 'points': points, 'a': a, 'b': b,
            'center_hz': (lo + hi) / 2 * 1e6, 'span_hz': (hi - lo) * 1e6}, errors


def read_lab_request(now=None):
    req = sc.read_json(LAB_REQUEST_PATH)
    if not isinstance(req, dict) or not isinstance(req.get('params'), dict):
        return None
    if float(req.get('expires_epoch') or 0) < (time.time() if now is None else now):
        return None
    return req


def trace_stats(power):
    p = np.asarray(power, dtype=np.float64)
    return {'floor_dbm': round(float(np.percentile(p, 20)), 2), 'peak_dbm': round(float(p.max()), 2),
            'noise_std_db': round(float(np.std(p[p <= np.percentile(p, 50)])), 2)}


# -------------------------------------------------------------- occupancy

OCC_COLS = wf.FULL_COLS
OCC_DAYS = 31
OCC_SAVE_INTERVAL_S = 60.0
OCC_MARGIN_DB = 6.0


class Occupancy:
    """Busy counts per frequency column by local hour of day and by date.

    A column is busy in a sweep when any bin in it is OCC_MARGIN_DB over the
    learned baseline median -- the same baseline detection uses, so a steady
    licensed carrier that was there while learning counts as busy only when
    it rises above its normal level. ``busy_abs`` additionally counts bins
    above the absolute threshold given (the baseline's noise floor + margin),
    which shows every emission, normal or not."""

    def __init__(self, path=OCCUPANCY_PATH):
        self.path = path
        self.doc = sc.read_json(path) or {}
        self._saved = 0.0
        self._dirty = False

    def _grid_ok(self, grid):
        return self.doc.get('grid') == grid

    def add(self, start_hz, delta_hz, power, median, floor_dbm, now=None):
        now = time.time() if now is None else now
        power = np.asarray(power, dtype=np.float64)
        n = power.size
        factor = max(1, math.ceil(n / OCC_COLS))
        cols = math.ceil(n / factor)
        grid = {'start_mhz': round((start_hz + (factor - 1) / 2 * delta_hz) / 1e6, 6),
                'step_mhz': round(delta_hz * factor / 1e6, 9), 'cols': cols, 'n': n}
        if not self._grid_ok(grid):
            self.doc = {'version': 1, 'grid': grid, 'margin_db': OCC_MARGIN_DB, 'hours': {}, 'days': {},
                        'started_at': sc.utc_now_iso()}
        over = power > (np.asarray(median, dtype=np.float64) + OCC_MARGIN_DB) if median is not None else \
            np.zeros(n, dtype=bool)
        over_abs = power > (floor_dbm + 10.0)
        pad = cols * factor - n

        def pool(mask):
            m = np.pad(mask, (0, pad)) if pad else mask
            return m.reshape(cols, factor).any(axis=1).astype(np.int64)
        busy, busy_abs = pool(over), pool(over_abs)
        local = datetime.fromtimestamp(now)
        for bucket, key in ((self.doc['hours'], str(local.hour)), (self.doc['days'], local.strftime('%Y-%m-%d'))):
            e = bucket.get(key)
            if not e or len(e.get('busy', [])) != cols:
                e = bucket[key] = {'n': 0, 'busy': [0] * cols, 'busy_abs': [0] * cols}
            e['n'] += 1
            e['busy'] = (np.asarray(e['busy'], dtype=np.int64) + busy).tolist()
            e['busy_abs'] = (np.asarray(e.get('busy_abs') or [0] * cols, dtype=np.int64) + busy_abs).tolist()
        days = sorted(self.doc['days'])
        for old in days[:-OCC_DAYS]:
            del self.doc['days'][old]
        self.doc['updated_at'] = sc.utc_now_iso()
        self._dirty = True

    def save(self, min_interval=OCC_SAVE_INTERVAL_S):
        now = time.time()
        if not self._dirty or now - self._saved < min_interval:
            return False
        sc.write_json_atomic(self.path, self.doc)
        self._saved = now
        self._dirty = False
        return True


def occupancy_view(doc, days=None, mode='baseline'):
    """Fractions 0..1 quantized to bytes (base64) per hour and per day, for
    the heat map. ``days`` limits the hour-of-day view to those dates only
    when given (otherwise all history)."""
    if not doc or not doc.get('grid'):
        return None
    key = 'busy_abs' if mode == 'absolute' else 'busy'

    def enc(e):
        if not e or not e.get('n'):
            return None
        frac = np.asarray(e.get(key) or e['busy'], dtype=np.float64) / e['n']
        return base64.b64encode(np.clip(np.round(frac * 255), 0, 255).astype(np.uint8).tobytes()).decode('ascii')
    hours = [{'hour': h, 'n': (doc['hours'].get(str(h)) or {}).get('n', 0), 'd': enc(doc['hours'].get(str(h)))}
             for h in range(24)]
    day_list = [{'date': d, 'n': e['n'], 'd': enc(e)} for d, e in sorted(doc['days'].items())]
    total = None
    for e in doc['days'].values():
        b = np.asarray(e.get(key) or e['busy'], dtype=np.float64)
        total = (b, e['n']) if total is None else (total[0] + b, total[1] + e['n'])
    overall = None
    if total and total[1]:
        overall = np.round(total[0] / total[1], 4).tolist()
    return {'grid': doc['grid'], 'margin_db': doc.get('margin_db'), 'mode': mode, 'hours': hours,
            'days': day_list, 'overall': overall, 'started_at': doc.get('started_at'),
            'updated_at': doc.get('updated_at')}


def busiest_bands(fractions, grid, min_frac=0.2, top=10):
    """Contiguous runs of columns busier than min_frac -> [{low, high, mean, max}]."""
    if not fractions:
        return []
    fr = np.asarray(fractions, dtype=np.float64)
    out, i = [], 0
    while i < fr.size:
        if fr[i] >= min_frac:
            j = i
            while j + 1 < fr.size and fr[j + 1] >= min_frac:
                j += 1
            lo = grid['start_mhz'] + (i - 0.5) * grid['step_mhz']
            hi = grid['start_mhz'] + (j + 0.5) * grid['step_mhz']
            out.append({'low_mhz': round(lo, 3), 'high_mhz': round(hi, 3),
                        'mean': round(float(fr[i:j + 1].mean()), 3), 'max': round(float(fr[i:j + 1].max()), 3)})
            i = j + 1
        else:
            i += 1
    out.sort(key=lambda b: b['mean'] * (b['high_mhz'] - b['low_mhz']), reverse=True)
    return out[:top]


# ---------------------------------------------------------- carrier watch

CARRIER_MAX = 12
CARRIER_HISTORY = 500


def validate_carriers(raw, caps=None):
    import demod_core as dm
    items = (raw or {}).get('carriers') if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return None, ['Body must be {"carriers": [...]}']
    if len(items) > CARRIER_MAX:
        return None, [f'At most {CARRIER_MAX} carriers']
    out, errors = [], []
    for i, c in enumerate(items):
        pre = f'Carrier {i + 1}: '
        if not isinstance(c, dict):
            errors.append(pre + 'must be an object')
            continue
        settings, e = dm.validate_settings(c.get('settings'), caps)
        errors += [pre + x for x in e]
        try:
            min_snr = float(c.get('min_snr_db') if c.get('min_snr_db') not in (None, '') else 8.0)
            interval = float(c.get('interval_s') if c.get('interval_s') not in (None, '') else 120.0)
            if not (math.isfinite(min_snr) and -10 <= min_snr <= 40):
                errors.append(pre + 'minimum SNR must be -10..40 dB')
            if not (math.isfinite(interval) and 30 <= interval <= 86400):
                errors.append(pre + 'check interval must be 30 s to 24 h')
        except (TypeError, ValueError):
            min_snr, interval = 8.0, 120.0
            errors.append(pre + 'minimum SNR and interval must be numbers')
        cid = str(c.get('id') or '') or new_id('car')
        if not ID_RE.match(cid):
            errors.append(pre + 'bad id')
        name = str(c.get('name') or '').strip()[:60] or f'{settings["frequency_mhz"]:g} MHz'
        out.append({'id': cid, 'name': name, 'enabled': bool(c.get('enabled', True)), 'settings': settings,
                    'min_snr_db': min_snr, 'interval_s': interval})
    if len({c['id'] for c in out}) != len(out):
        errors.append('Carrier ids must be unique')
    return out, errors


def carrier_status(entry, m, min_snr):
    """'ok' | 'low_snr' | 'no_lock' for one demodulator result."""
    if not m.get('lock'):
        return 'no_lock'
    if m.get('snr_db') is None or m['snr_db'] < min_snr:
        return 'low_snr'
    return 'ok'


# ------------------------------------------------------------------ health

def health_from_status(status):
    """getStatus -> a compact health summary."""
    if not isinstance(status, dict):
        return None
    hw = status.get('hardware') or {}

    def hv(obj):
        return (obj or {}).get('value'), (obj or {}).get('healthStatus')
    temps = []
    for t in hw.get('temperatures') or []:
        v, st = hv(t.get('temperature'))
        temps.append({'name': t.get('name'), 'value': v, 'status': st, 'units': (t.get('temperature') or {}).get('units', 'C'),
                      'low': t.get('lowTemperature'), 'high': t.get('highTemperature')})
    volts = []
    for t in hw.get('voltages') or []:
        v, st = hv(t.get('voltage'))
        volts.append({'name': t.get('name'), 'value': v, 'status': st,
                      'low': t.get('lowVoltage'), 'high': t.get('highVoltage')})
    clk = hw.get('clockSource') or {}
    time_ = status.get('time') or {}
    unit = status.get('unit') or {}
    lic = status.get('licence') or {}
    sess = status.get('session') or {}
    dev_v, dev_s = hv(status.get('deviceHealth'))
    try:
        uptime_s = float(status.get('uptime'))
    except (TypeError, ValueError):
        uptime_s = None
    problems = []
    for item in temps + volts:
        if item['status'] not in (None, 'Good', 'Info'):
            problems.append(f'{item["name"]}: {item["status"]}')
    strat_v, strat_s = hv(time_.get('stratum'))
    if strat_s == 'Failed':
        problems.append('Time not synchronised (no NTP server reachable)')
    ot_v, _ = hv(status.get('overTemperatureShutdown'))
    if ot_v:
        problems.append('Over-temperature shutdown')
    return {
        'device_health': dev_v, 'device_status': dev_s, 'problems': problems,
        'temperatures': temps, 'voltages': volts,
        'clock': {'source': hv(clk.get('source'))[0], 'frequency_hz': hv(clk.get('frequencyHz'))[0]},
        'time': {'stratum': strat_v, 'stratum_status': strat_s, 'offset': hv(time_.get('offset'))[0]},
        'unit': {'model': unit.get('modelIdentifier'), 'serial': unit.get('serialNumber'),
                 'software': unit.get('softwareVersion'), 'hardware': unit.get('hardwareVersion'),
                 'version': status.get('unit_version')},
        'uptime_s': uptime_s,
        'licence': {'switch_ports': lic.get('switchPorts'), 'carrier_watch': lic.get('carrierWatchEnabled'),
                    'detector': lic.get('detectorEnabled'), 'catalog': lic.get('catalogCode'),
                    'turbo_demod': lic.get('turboDemodulation')},
        'sessions': {'web': (sess.get('current') or {}).get('web'), 'socket': (sess.get('current') or {}).get('socket'),
                     'max_web': sess.get('maximumWeb'),
                     'records': [{'user': r.get('username'), 'ip': r.get('ipAddress')} for r in sess.get('records') or []]},
    }
