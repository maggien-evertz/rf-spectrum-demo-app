"""RF equipment test for the Evertz 7881SA -- shared core.

Checks that a transmitter under test (a radio, a beacon, a video link) is
emitting where and how it should: the operator sets the expected frequency and
limits, keys the transmitter, and the analyzer measures it.

Imported by ``spectrum_monitor.py`` (which owns the analyzer and runs the test
sweeps between its own monitoring sweeps) and by ``server.py`` (validation,
presets, results storage). No Flask in here; ``tests/test_rftest_core.py``
drives the state machines with synthetic sweeps.

A test runs in phases:

  background  transmitter OFF -- a few sweeps of every span the test will use,
              kept as a per-bin max-hold. Ambient signals and the analyzer's own
              internal spurs (there is one near 1000.0007 MHz on the bench unit)
              then sit under the detection threshold instead of reading as the
              transmitter.
  waiting     the operator keys up; the test starts the moment a carrier rises
              ``DETECT_OVER_BG_DB`` above the background anywhere in the span.
  measuring   ``duration_s`` of sweeps: frequency, power, occupied bandwidth,
              in-span spurious, and whether the carrier stayed up.
  harmonics   a few sweeps at 2f, 3f, ... with a carrier check after each.
  done        checks are scored against the limits; the result is stored.

Measurement notes (7881SA spec sheet, Rev 1.0):
  * Max safe input +10 dBm, operating range up to +5 dBm aggregate. A test
    refuses to start if the expected power less the attenuation would exceed
    +5 dBm, and aborts if any sweep reads above ``OVERLOAD_ABORT_DBM``.
  * Amplitude accuracy +/-0.5 dB only between -68 and -8 dBm at the input.
  * Frequency accuracy +/-2.6 ppm on the internal reference; better with an
    external 10 MHz reference. That uncertainty is reported with every
    frequency result and a tolerance tighter than it is flagged.
  * Channel power is integrated from the trace. The analyzer's effective RBW
    measured on the bench is ~2 trace bins wide (-3 dB) when RBW is requested
    as span/points, so the sum is divided by ``ENBW_BINS``.
"""
import math
import os
import re
import secrets

import numpy as np

import spectrum_core as sc

PROFILES_PATH = os.path.join(sc.SPECTRUM_DIR, 'rftest_profiles.json')
COMMAND_PATH = os.path.join(sc.SPECTRUM_DIR, 'rftest_command.json')
LIVE_PATH = os.path.join(sc.SPECTRUM_DIR, 'rftest_state.json')
RESULTS_INDEX_PATH = os.path.join(sc.SPECTRUM_DIR, 'rftest_results.json')
# Site defaults for a new test, set on the Settings page; override TEST_DEFAULTS
# / LOCATE_DEFAULTS for the keys in USER_TEST_KEYS / USER_LOCATE_KEYS only.
USER_DEFAULTS_PATH = os.path.join(sc.SPECTRUM_DIR, 'rftest_defaults.json')
RESULTS_DIR = os.path.join(sc.SPECTRUM_DIR, 'rftest_results')

# The path-traversal guard for both stores: these regexes, not secure_filename.
RESULT_ID_RE = re.compile(r'^rft_[0-9a-f]{8}$')
PROFILE_ID_RE = re.compile(r'^prf_[0-9a-f]{8}$')

ANALYZER_MIN_MHZ = 5.0
ANALYZER_MAX_MHZ = 6730.0
MAX_SAFE_INPUT_DBM = 10.0
MAX_OPERATING_INPUT_DBM = 5.0
OVERLOAD_ABORT_DBM = 0.0
ACCURATE_INPUT_DBM = (-68.0, -8.0)
INTERNAL_REF_PPM = 2.6
MAX_SINGLE_SPAN_HZ = 200e6
ENBW_BINS = 2.0

TEST_POINTS = 2001
TEST_AVERAGES = 3
MIN_TEST_SWEEP_S = 0.2          # at most ~5 sweeps/s; the unit answers in ~80 ms
DETECT_OVER_BG_DB = 10.0        # carrier must clear the background max-hold by this
DETECT_OVER_FLOOR_DB = 15.0     # ...or the sweep's own floor when there is no background
KEYED_IN_BACKGROUND_DB = 20.0   # a signal this far over the floor near the target while
                                # "transmitter OFF" means the operator keyed too early
HARMONIC_SWEEPS = 3
HOP_HARMONIC_SWEEPS = 6         # a hopper's harmonic hops too; more looks catch it
HOP_AVERAGES = 1                # averaging smears a hop that moves mid-sweep
SPUR_MIN_PRESENCE = 0.5         # a spur must recur in >= this share of carrier sweeps
HOP_MAX_GAP_S = 1.5             # hopping: longest silence that still counts as transmitting
OWN_LEVEL_WINDOW_DB = 20.0      # a sweep's emission is the transmitter's own only if it is
                                # within this of its typical peak; a much weaker catch is a
                                # sweep that missed the hop and found an ambient signal
COMMAND_MAX_AGE_S = 30.0        # a start command older than this is stale (monitor restart)
LIVE_DISPLAY_POINTS = 700
REPORT_DISPLAY_POINTS = 500

TEST_DEFAULTS = {
    'signal_type': 'carrier',    # 'carrier' (one assigned frequency) | 'hopping' (FHSS band)
    'frequency_mhz': None,
    'band_low_mhz': None,        # hopping: the authorised band edges
    'band_high_mhz': None,
    'min_hop_channels': 3,       # hopping: fewer distinct channels = stuck / not hopping
    'tolerance': 2.5,
    'tolerance_unit': 'khz',     # 'hz' | 'khz' | 'ppm'
    'channel_bw_khz': 12.5,
    'freq_method': 'center',     # 'center' (of 99 % OBW) | 'peak'
    'max_obw_khz': None,
    'path_loss_db': 0.0,         # external attenuator + cable between TX and analyzer
    'power_min_dbm': None,       # at the transmitter output (path loss added back)
    'power_max_dbm': None,
    'max_power_variation_db': 3.0,
    'min_presence_pct': 95.0,
    'max_spurious_dbc': -40.0,
    'harmonic_count': 2,         # 2nd and 3rd
    'max_harmonic_dbc': -40.0,
    'duration_s': 10.0,
    'wait_timeout_s': 60.0,
    'background_s': 3.0,
    'span_khz': None,            # None = sized from bandwidth and tolerance
}

LOCATE_DEFAULTS = {
    'low_mhz': ANALYZER_MIN_MHZ,
    'high_mhz': ANALYZER_MAX_MHZ,
    'threshold_db': 15.0,
    'wait_timeout_s': 60.0,
    'background_s': 4.0,
}

# key -> (type, min, max, nullable)
_TEST_NUMERIC = {
    'frequency_mhz': (float, ANALYZER_MIN_MHZ, ANALYZER_MAX_MHZ, True),
    'band_low_mhz': (float, ANALYZER_MIN_MHZ, ANALYZER_MAX_MHZ, True),
    'band_high_mhz': (float, ANALYZER_MIN_MHZ, ANALYZER_MAX_MHZ, True),
    'min_hop_channels': (int, 1, 10000, True),
    'tolerance': (float, 1e-6, 1e9, False),
    'channel_bw_khz': (float, 0.1, 200000.0, False),
    'max_obw_khz': (float, 0.01, 200000.0, True),
    'path_loss_db': (float, 0.0, 120.0, False),
    'power_min_dbm': (float, -150.0, 90.0, True),
    'power_max_dbm': (float, -150.0, 90.0, True),
    'max_power_variation_db': (float, 0.1, 60.0, True),
    'min_presence_pct': (float, 0.0, 100.0, False),
    'max_spurious_dbc': (float, -150.0, 0.0, True),
    'harmonic_count': (int, 0, 4, False),
    'max_harmonic_dbc': (float, -150.0, 0.0, False),
    'duration_s': (float, 1.0, 600.0, False),
    'wait_timeout_s': (float, 5.0, 1800.0, False),
    'background_s': (float, 0.0, 60.0, False),
    'span_khz': (float, 1.0, MAX_SINGLE_SPAN_HZ / 1e3, True),
}
_LOCATE_NUMERIC = {
    'low_mhz': (float, ANALYZER_MIN_MHZ, ANALYZER_MAX_MHZ, False),
    'high_mhz': (float, ANALYZER_MIN_MHZ, ANALYZER_MAX_MHZ, False),
    'threshold_db': (float, 3.0, 60.0, False),
    'wait_timeout_s': (float, 5.0, 1800.0, False),
    'background_s': (float, 1.0, 60.0, False),
}
_CHOICES = {'tolerance_unit': ('hz', 'khz', 'ppm'), 'freq_method': ('center', 'peak'),
            'signal_type': ('carrier', 'hopping')}
MAX_HOP_BAND_MHZ = 180.0        # band + guards must fit one analyzer measurement


def new_result_id():
    return f'rft_{secrets.token_hex(4)}'


def new_profile_id():
    return f'prf_{secrets.token_hex(4)}'


# ----------------------------------------------------------------- validation

def _numeric(raw, spec, defaults):
    out, errors = dict(defaults), []
    for key, (typ, lo, hi, nullable) in spec.items():
        if key not in raw:
            continue
        val = raw[key]
        if val in (None, ''):
            if nullable:
                out[key] = None
            else:
                errors.append(f'{key} is required')
            continue
        try:
            val = typ(val)
            if isinstance(val, float) and not math.isfinite(val):
                raise ValueError
        except (TypeError, ValueError):
            errors.append(f'{key} must be a number')
            continue
        if not lo <= val <= hi:
            errors.append(f'{key} must be between {lo:g} and {hi:g}')
            continue
        out[key] = val
    return out, errors


def tolerance_hz(params):
    t, unit = float(params['tolerance']), params['tolerance_unit']
    if unit == 'ppm':
        return t * 1e-6 * params['frequency_mhz'] * 1e6
    return t * (1e3 if unit == 'khz' else 1.0)


def level_at_analyzer(power_dbm, path_loss_db):
    return None if power_dbm is None else float(power_dbm) - float(path_loss_db or 0.0)


def validate_test_params(raw):
    """Whitelist + range check. Returns (params, errors, warnings).

    Unknown keys are dropped. The one hard safety rule lives here so neither a
    preset nor a hand-made request can skip it: an expected maximum power that,
    after the stated attenuation, would exceed the analyzer's operating input.
    """
    if not isinstance(raw, dict):
        return dict(TEST_DEFAULTS), ['params must be a JSON object'], []
    params, errors = _numeric(raw, _TEST_NUMERIC, TEST_DEFAULTS)
    for key, allowed in _CHOICES.items():
        if key in raw:
            val = str(raw[key] or '').lower()
            if val not in allowed:
                errors.append(f'{key} must be one of {", ".join(allowed)}')
            else:
                params[key] = val
    warnings = []
    if params['signal_type'] == 'hopping' and not errors:
        lo_b, hi_b = params['band_low_mhz'], params['band_high_mhz']
        if lo_b is None or hi_b is None:
            errors.append('band_low_mhz and band_high_mhz are required for a frequency-hopping test')
        elif lo_b >= hi_b:
            errors.append('band_low_mhz must be below band_high_mhz')
        elif hi_b - lo_b > MAX_HOP_BAND_MHZ:
            errors.append(f'The hopping band can be at most {MAX_HOP_BAND_MHZ:g} MHz wide '
                          '(it must fit one analyzer measurement with margin)')
        else:
            # The centre is only the sweep centre for a hopper, never a target.
            params['frequency_mhz'] = round((lo_b + hi_b) / 2, 6)
            # An error, not a warning: the hop width sizes the measurement window,
            # the guard either side of the band and the harmonic search. Set to
            # 20 MHz on a 901-930 MHz RFID reader it pulled an 869 MHz LTE downlink
            # in as a "spur", a PCS phone in as the "2nd harmonic", and dragged the
            # measured band edge 21 MHz below the band.
            if params['channel_bw_khz'] * 1e3 >= (hi_b - lo_b) * 1e6 / 2:
                errors.append(f'Hop channel width {params["channel_bw_khz"]:g} kHz is more than half the '
                              'band. It is the width of ONE hop channel (e.g. ~500 kHz for 902-928 MHz '
                              'RFID), not the whole band.')
    if params['frequency_mhz'] is None:
        if not errors:
            errors.append('frequency_mhz is required')
        return params, errors, warnings
    if errors:
        return params, errors, warnings

    lo, hi = params['power_min_dbm'], params['power_max_dbm']
    if lo is not None and hi is not None and lo > hi:
        errors.append('power_min_dbm must not exceed power_max_dbm')
    worst = hi if hi is not None else lo
    at_input = level_at_analyzer(worst, params['path_loss_db'])
    if at_input is not None and at_input > MAX_OPERATING_INPUT_DBM:
        need = math.ceil(worst - MAX_OPERATING_INPUT_DBM + 10)
        errors.append(
            f'Up to {worst:g} dBm with {params["path_loss_db"]:g} dB of attenuation would put '
            f'{at_input:+.1f} dBm into the analyzer (operating limit {MAX_OPERATING_INPUT_DBM:+g} dBm, '
            f'damage above {MAX_SAFE_INPUT_DBM:+g} dBm). Use at least {need} dB of attenuation.')
    elif at_input is not None and at_input > ACCURATE_INPUT_DBM[1]:
        warnings.append(f'Expected level at the analyzer is {at_input:+.1f} dBm, above the '
                        f'{ACCURATE_INPUT_DBM[1]:g} dBm accuracy range -- add attenuation for '
                        'best power accuracy and to keep the analyzer\'s own harmonics down.')
    if hi is None and lo is None:
        warnings.append('No expected power set: the input overload guard is the only protection '
                        'for the analyzer. Use an attenuator sized for the transmitter.')

    tol = tolerance_hz(params)
    unc = params['frequency_mhz'] * INTERNAL_REF_PPM
    if tol < unc:
        warnings.append(f'Tolerance {tol:.0f} Hz is tighter than the analyzer\'s own frequency '
                        f'uncertainty (~{unc:.0f} Hz at {INTERNAL_REF_PPM} ppm on the internal '
                        'reference). Connect an external 10 MHz reference for this test.')
    if params['frequency_mhz'] * 1e6 + test_span_hz(params) / 2 > ANALYZER_MAX_MHZ * 1e6 or \
            params['frequency_mhz'] * 1e6 - test_span_hz(params) / 2 < ANALYZER_MIN_MHZ * 1e6:
        warnings.append('Part of the test span is outside the analyzer\'s 5-6730 MHz range.')
    return params, errors, warnings


def validate_locate_params(raw):
    raw = raw if isinstance(raw, dict) else {}
    params, errors = _numeric(raw, _LOCATE_NUMERIC, LOCATE_DEFAULTS)
    if not errors and params['low_mhz'] >= params['high_mhz']:
        errors.append('low_mhz must be below high_mhz')
    return params, errors, []


def validate_equipment(raw):
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for key, limit in (('name', 120), ('serial', 120), ('notes', 2000)):
        out[key] = str(raw.get(key) or '').strip()[:limit]
    return out


# What the Settings page may change: general limits and timing. Frequency, band
# and power limits are per test (or per preset), so they stay out.
USER_TEST_KEYS = ('tolerance', 'tolerance_unit', 'channel_bw_khz', 'freq_method', 'path_loss_db',
                  'min_hop_channels', 'max_power_variation_db', 'min_presence_pct', 'max_spurious_dbc',
                  'harmonic_count', 'max_harmonic_dbc', 'duration_s', 'wait_timeout_s', 'background_s')
USER_LOCATE_KEYS = ('threshold_db', 'wait_timeout_s', 'background_s')


def validate_user_defaults(raw):
    """{test: {...}, locate: {...}} -> (doc, errors), keeping only editable keys."""
    if not isinstance(raw, dict):
        return {'test': {}, 'locate': {}}, ['Body must be a JSON object']
    errors = []
    test_raw = {k: v for k, v in (raw.get('test') or {}).items() if k in USER_TEST_KEYS}
    loc_raw = {k: v for k, v in (raw.get('locate') or {}).items() if k in USER_LOCATE_KEYS}
    test, e1 = _numeric(test_raw, {k: v for k, v in _TEST_NUMERIC.items() if k in USER_TEST_KEYS}, {})
    loc, e2 = _numeric(loc_raw, {k: v for k, v in _LOCATE_NUMERIC.items() if k in USER_LOCATE_KEYS}, {})
    errors += e1 + [f'locate {e}' for e in e2]
    for key, allowed in _CHOICES.items():
        if key in test_raw:
            val = str(test_raw[key] or '').lower()
            if val not in allowed:
                errors.append(f'{key} must be one of {", ".join(allowed)}')
            else:
                test[key] = val
    return {'test': test, 'locate': loc}, errors


def effective_defaults(user_doc):
    """(test_defaults, locate_defaults): the built-in ones with the site's saved overrides."""
    doc = user_doc if isinstance(user_doc, dict) else {}
    test = dict(TEST_DEFAULTS)
    test.update({k: v for k, v in (doc.get('test') or {}).items() if k in USER_TEST_KEYS})
    loc = dict(LOCATE_DEFAULTS)
    loc.update({k: v for k, v in (doc.get('locate') or {}).items() if k in USER_LOCATE_KEYS})
    return test, loc


def validate_profile(raw):
    """A saved preset: a name plus a full set of test params. Returns (profile, errors)."""
    if not isinstance(raw, dict):
        return None, ['Body must be a JSON object']
    name = str(raw.get('name') or '').strip()[:120]
    errors = [] if name else ['name is required']
    params, perr, _ = validate_test_params(raw.get('params'))
    errors += perr
    profile = {
        'name': name,
        'description': str(raw.get('description') or '').strip()[:500],
        'equipment_name': str(raw.get('equipment_name') or '').strip()[:120],
        'params': params,
    }
    return profile, errors


# --------------------------------------------------------------- measurement

def test_span_hz(params):
    if params.get('span_khz'):
        return float(params['span_khz']) * 1e3
    bw = float(params['channel_bw_khz']) * 1e3
    tol = tolerance_hz(params)
    if params.get('signal_type') == 'hopping' and params.get('band_low_mhz') is not None \
            and params.get('band_high_mhz') is not None:
        width = (params['band_high_mhz'] - params['band_low_mhz']) * 1e6
        # Room either side of the band, so a hop that strays out is seen and
        # failed rather than missed.
        guard = max(2 * bw, 0.15 * width, 1e6, 2 * tol)
        return min(width + 2 * guard, MAX_SINGLE_SPAN_HZ)
    # Wide enough that a radio well off its tolerance is still *found* (and
    # failed with a number) rather than reported as "no carrier", and that the
    # spurious check sees a couple of channels either side.
    half = max(2.5 * bw, 3 * tol + bw, 5e3)
    return min(2 * half, MAX_SINGLE_SPAN_HZ)


def _freqs(start, delta, n):
    return start + np.arange(n, dtype=np.float64) * delta


def _lin(dbm):
    return np.power(10.0, np.asarray(dbm, dtype=np.float64) / 10.0)


def _db(mw):
    return 10.0 * math.log10(mw) if mw > 0 else -math.inf


class _Reference:
    """Background for one span: per-bin max-hold (detection) and mean (subtraction)."""

    def __init__(self):
        self.freqs = None
        self.maxhold = None
        self.sum_lin = None
        self.count = 0

    def add(self, freqs, power):
        if self.freqs is None:
            self.freqs = freqs
            self.maxhold = power.astype(np.float64).copy()
            self.sum_lin = _lin(power)
        else:
            p = np.interp(self.freqs, freqs, power)
            self.maxhold = np.maximum(self.maxhold, p)
            self.sum_lin += _lin(p)
        self.count += 1

    def on(self, freqs):
        """(threshold dBm, noise mW) per bin on another sweep's grid."""
        if self.count == 0:
            return None
        mh = np.interp(freqs, self.freqs, self.maxhold)
        mean = np.interp(freqs, self.freqs, self.sum_lin / self.count)
        return mh + DETECT_OVER_BG_DB, mean


def _threshold(ref, freqs, power):
    if ref is not None:
        got = ref.on(freqs)
        if got is not None:
            return got
    floor = float(np.median(power))
    return np.full(power.shape, floor + DETECT_OVER_FLOOR_DB), np.full(power.shape, _lin(floor))


def measure_emission(freqs, power, thr, noise_mw, channel_bw_hz):
    """The strongest emission above ``thr`` in one sweep, or None.

    Occupied bandwidth is the 99 % power bandwidth (0.5 % cut each side) of the
    noise-subtracted spectrum in a window of +/-1.5 channel bandwidths around
    the peak; total power is that window's sum, ENBW-corrected.
    """
    power = np.asarray(power, dtype=np.float64)
    over = power > thr
    if not over.any():
        return None
    delta = float(freqs[1] - freqs[0])
    pk = int(np.argmax(np.where(over, power, -np.inf)))
    half = max(int(math.ceil(1.5 * channel_bw_hz / delta)), 4)
    lo_w, hi_w = max(0, pk - half), min(power.size, pk + half + 1)
    # Signed, not clipped at zero: clipping turns every noise bin into a small
    # positive contribution, which on a weak signal in a wide window inflated
    # the bandwidth and dragged the centre (seen live on an FM station: 321 kHz
    # and +12.6 kHz instead of ~196 kHz and +3 kHz). Signed residue averages out.
    sig = _lin(power[lo_w:hi_w]) - noise_mw[lo_w:hi_w]
    total = float(sig.sum())
    if total <= 0:
        return None
    cum = np.cumsum(sig) / total
    lo = lo_w + int(np.argmax(cum >= 0.005))
    hi = lo_w + int(np.argmax(cum >= 0.995))

    # The contiguous above-threshold run around the peak (gaps of <= 2 bins
    # bridged): where this emission actually is. A hopper's band edges come
    # from this, not the 99 % bandwidth, whose window holds other hops and
    # noise residue and so wanders up to 1.5 channel widths from the hop.
    c_lo = pk
    while c_lo > 0 and over[max(0, c_lo - 3):c_lo].any():
        c_lo -= 1
    c_hi = pk
    while c_hi < power.size - 1 and over[c_hi + 1:c_hi + 4].any():
        c_hi += 1
    # ...and its 99 % bandwidth inside that run (+2 bins of skirt), so a strong
    # hop's edges don't widen with how far its skirt clears the threshold.
    a, b = max(0, c_lo - 2), min(power.size - 1, c_hi + 2)
    csig = np.clip(_lin(power[a:b + 1]) - noise_mw[a:b + 1], 0, None)
    ctot = float(csig.sum())
    if ctot > 0:
        ccum = np.cumsum(csig) / ctot
        c_lo, c_hi = a + int(np.argmax(ccum >= 0.005)), a + int(np.argmax(ccum >= 0.995))

    off = 0.0
    if 0 < pk < power.size - 1:
        a, b, c = power[pk - 1], power[pk], power[pk + 1]
        den = a - 2 * b + c
        if den < 0:
            off = max(-0.5, min(0.5, 0.5 * (a - c) / den))
    return {
        'peak_hz': float(freqs[pk] + off * delta),
        'center_hz': float((freqs[lo] + freqs[hi]) / 2),
        'obw_hz': float((hi - lo + 1) * delta),
        'peak_dbm': float(power[pk]),
        'power_dbm': _db(total / ENBW_BINS),
        'lo_hz': float(freqs[lo]),
        'hi_hz': float(freqs[hi]),
        'lo_bin': lo,
        'hi_bin': hi,
        'peak_bin': pk,
        'cl_lo_hz': float(freqs[c_lo]),
        'cl_hi_hz': float(freqs[c_hi]),
    }


def hot_clusters(freqs, power, thr, noise_mw, mask=None, gap_bins=2, limit=5):
    """Emissions above ``thr`` (inside ``mask``), strongest first.

    Each one's power is integrated over its own above-threshold bins (+2 bins
    each side for the skirts), noise-subtracted. Not over a fixed window: a
    window laid over a strong wideband ambient signal (an LTE downlink) turns
    that signal's ordinary sweep-to-sweep wobble into a large "emission" --
    which is exactly how the 869 MHz cellular downlink read as a -33 dBc spur
    of a 900 MHz RFID reader on the bench.
    """
    power = np.asarray(power, dtype=np.float64)
    over = power > thr
    if mask is not None:
        over &= mask
    idx = np.flatnonzero(over)
    if idx.size == 0:
        return []
    breaks = np.flatnonzero(np.diff(idx) > gap_bins + 1)
    out = []
    for g in np.split(idx, breaks + 1):
        lo, hi = int(g[0]), int(g[-1])
        a, b = max(0, lo - 2), min(power.size - 1, hi + 2)
        total = float(np.sum(_lin(power[a:b + 1]) - noise_mw[a:b + 1]))
        if total <= 0:
            continue
        pk = lo + int(np.argmax(power[lo:hi + 1]))
        out.append({'peak_hz': float(freqs[pk]), 'lo_hz': float(freqs[lo]), 'hi_hz': float(freqs[hi]),
                    'peak_dbm': float(power[pk]), 'power_dbm': _db(total / ENBW_BINS)})
    out.sort(key=lambda c: c['power_dbm'], reverse=True)
    return out[:limit]


def spurious_candidates(freqs, power, thr, noise_mw, outside, carrier_dbm):
    """Emissions outside the carrier's channel/band in one sweep, plus the
    detection floor (dBc): how weak a spur could be and still be seen.

    A median floor, because one ambient signal parked in the span raises only
    its own bins' threshold, not the whole span's sensitivity.
    """
    if not outside.any():
        return [], None
    floor_dbc = float(np.median(thr[outside])) - carrier_dbm
    spurs = [{'freq_hz': c['peak_hz'], 'dbm': c['power_dbm'], 'dbc': c['power_dbm'] - carrier_dbm}
             for c in hot_clusters(freqs, power, thr, noise_mw, outside)]
    return spurs, floor_dbc


def own_emissions(hits):
    """(own, others): split per-sweep emissions by level. A sweep that misses
    a hop still reports the strongest thing in the span -- on the bench, an
    ambient signal at 930.7 MHz next to -30 dBm RFID hops -- and that must not
    move the transmitter's band edges or channel count."""
    if not hits:
        return [], []
    typical = float(np.median([m['peak_dbm'] for m in hits]))
    own = [m for m in hits if m['peak_dbm'] >= typical - OWN_LEVEL_WINDOW_DB]
    return own, [m for m in hits if m['peak_dbm'] < typical - OWN_LEVEL_WINDOW_DB]


def distinct_channels(peaks_hz, spacing_hz):
    """How many separate channels a set of per-sweep peak frequencies covers."""
    if not peaks_hz:
        return 0
    v = np.sort(np.asarray(peaks_hz, dtype=np.float64))
    return int(1 + np.count_nonzero(np.diff(v) > spacing_hz))


def group_persistent(observations, spacing_hz, min_share):
    """Spurs that keep coming back at one frequency.

    ``observations`` is one list of spur dicts per carrier sweep. Returns
    (persistent groups, transient groups); a group is persistent when it shows
    up in at least ``min_share`` of sweeps (and at least twice). A transmitter's
    own spur is there whenever the carrier is; ambient bursts are not.
    """
    groups = []
    for i, spurs in enumerate(observations):
        for sp in spurs:
            g = next((g for g in groups if abs(g['freq_hz'] - sp['freq_hz']) <= spacing_hz), None)
            if g is None:
                g = {'freq_hz': sp['freq_hz'], 'sweeps': set(), 'dbcs': []}
                groups.append(g)
            g['sweeps'].add(i)
            g['dbcs'].append(sp['dbc'])
    need = max(2, math.ceil(min_share * len(observations)))
    persistent = [g for g in groups if len(g['sweeps']) >= need]
    transient = [g for g in groups if len(g['sweeps']) < need]
    return persistent, transient


def _pct(values, q):
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def _r(v, nd=1):
    return None if v is None or not math.isfinite(v) else round(float(v), nd)


def _iso(t):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _trace(freqs, series, points):
    """Max-pool several aligned series onto one shared x axis for display."""
    out = {}
    factor = 1
    for name, values in series.items():
        if values is None:
            out[name] = None
            continue
        pooled, factor = sc.downsample_max(np.asarray(values, dtype=np.float32), points)
        out[name] = np.round(pooled, 1).tolist()
    delta = float(freqs[1] - freqs[0]) if freqs.size > 1 else 0.0
    out.update({'start_mhz': round(float(freqs[0]) / 1e6, 6),
                'step_mhz': round(delta * factor / 1e6, 9),
                'stop_mhz': round(float(freqs[-1]) / 1e6, 6)})
    return out


# ------------------------------------------------------------- the test itself

ACTIVE_PHASES = ('background', 'waiting', 'measuring', 'harmonics', 'refining')
DONE_PHASES = ('done', 'cancelled', 'error')


class _BaseTest:
    mode = None

    def __init__(self, test_id, params, equipment, requested_by, now, analyzer=None):
        self.id = test_id
        self.params = params
        self.equipment = equipment or {}
        self.requested_by = requested_by or ''
        self.analyzer = analyzer or {}
        self.started = now
        self.phase = None
        self.phase_started = now
        self.phase_ends = None
        self.error = None
        self.result = None
        self.notes = []
        self.last = None          # (kind, freqs, power, thr) of the latest sweep, for display
        self.sweeps = 0

    @property
    def finished(self):
        return self.phase in DONE_PHASES

    def _enter(self, phase, now, duration=None):
        self.phase = phase
        self.phase_started = now
        self.phase_ends = now + duration if duration is not None else None

    def cancel(self, now, reason='Cancelled by operator'):
        if not self.finished:
            self.error = reason
            self._enter('cancelled', now)

    def abort(self, now, message):
        if not self.finished:
            self.error = message
            self._enter('error', now)

    def _overload(self, power, now):
        top = float(np.max(power))
        if top > OVERLOAD_ABORT_DBM:
            self.abort(now, f'Input overload: {top:+.1f} dBm at the analyzer. Unkey now and add '
                            f'attenuation -- the analyzer is damaged above {MAX_SAFE_INPUT_DBM:+g} dBm.')
            return True
        return False


class EquipmentTest(_BaseTest):
    """One transmitter test. Drive it with next_request()/feed()/tick()."""

    mode = 'test'

    def __init__(self, test_id, params, equipment=None, requested_by='', now=0.0,
                 analyzer=None, profile=None):
        super().__init__(test_id, params, equipment, requested_by, now, analyzer)
        self.profile = profile
        self.hopping = params.get('signal_type') == 'hopping'
        self.band = ((params['band_low_mhz'] * 1e6, params['band_high_mhz'] * 1e6)
                     if self.hopping else None)
        self.averages = HOP_AVERAGES if self.hopping else TEST_AVERAGES
        self.f0 = params['frequency_mhz'] * 1e6
        self.bw = params['channel_bw_khz'] * 1e3
        self.tol = tolerance_hz(params)
        self.span = test_span_hz(params)
        self.ref_ppm = float(self.analyzer.get('accuracy_ppm') or INTERNAL_REF_PPM)
        self.harmonics = [n for n in range(2, 2 + int(params['harmonic_count']))
                          if (n * self.f0 + n * self.span / 2) <= ANALYZER_MAX_MHZ * 1e6]
        self.skipped_harmonics = [n for n in range(2, 2 + int(params['harmonic_count']))
                                  if n not in self.harmonics]
        self.refs = {k: _Reference() for k in self._kinds()}
        self._bg_cycle = 0
        self.meas = []            # per measuring sweep: emission dict or None
        self.meas_t = []          # ...and when it was taken
        self.spur_obs = []        # per carrier sweep: list of out-of-channel emissions
        self.spur_floor = None
        self.maxhold = None
        self.sum_lin = None
        self.meas_freqs = None
        self.harm = {n: {'sweeps': 0, 'best': None, 'floor_dbc': None, 'carrier_ok': None}
                     for n in self.harmonics}
        self._harm_queue = []
        if params['background_s'] > 0:
            self._enter('background', now, params['background_s'])
        else:
            self._enter('waiting', now, params['wait_timeout_s'])

    def _kinds(self):
        return ['fund'] + [f'h{n}' for n in self.harmonics]

    def _span_for(self, kind):
        if kind == 'fund':
            return self.f0, self.span
        n = int(kind[1:])
        return n * self.f0, min(n * self.span, MAX_SINGLE_SPAN_HZ)

    def ignore_ranges_mhz(self):
        """Bands the anomaly monitor must not alarm on while this test transmits."""
        out = []
        for k in self._kinds():
            c, s = self._span_for(k)
            out.append([(c - s / 2) / 1e6, (c + s / 2) / 1e6])
        return out

    # -- driving

    def next_request(self):
        if self.phase == 'background':
            kinds = self._kinds()
            kind = kinds[self._bg_cycle % len(kinds)]
        elif self.phase == 'harmonics' and self._harm_queue and self._harm_queue[0].startswith('h'):
            kind = self._harm_queue[0]
        else:  # waiting, measuring, and the carrier check between harmonics
            kind = 'fund'
        c, s = self._span_for(kind)
        return {'kind': kind, 'center_hz': c, 'span_hz': s,
                'points': TEST_POINTS, 'averages': self.averages}

    def tick(self, now):
        if self.phase == 'background' and now >= self.phase_ends and self._bg_complete():
            self._check_background(now)
            if not self.finished:
                self._enter('waiting', now, self.params['wait_timeout_s'])
        elif self.phase == 'waiting' and now >= self.phase_ends:
            self.notes.append(f'No carrier detected within {self.params["wait_timeout_s"]:.0f} s.')
            self._finish(now)
        elif self.phase == 'measuring' and now >= self.phase_ends:
            if self.harmonics:
                self._harm_queue = []
                looks = HOP_HARMONIC_SWEEPS if self.hopping else HARMONIC_SWEEPS
                # A hopper may be between hops on any one check sweep: take three,
                # and any sighting counts as still transmitting.
                checks = 3 if self.hopping else 1
                for n in self.harmonics:
                    self._harm_queue += [f'h{n}'] * looks + [f'check{n}'] * checks
                self._enter('harmonics', now)
            else:
                self._finish(now)

    def _bg_complete(self):
        return all(r.count >= 2 for r in self.refs.values())

    def _check_background(self, now):
        ref = self.refs['fund']
        freqs = ref.freqs
        if self.hopping:
            near = (freqs >= self.band[0] - self.bw) & (freqs <= self.band[1] + self.bw)
        else:
            # The channel itself (half its width either side), not a full
            # bandwidth out -- that reached a neighbouring band's always-on
            # signal and aborted good tests.
            near = np.abs(freqs - self.f0) <= self.tol + self.bw / 2
        floor = float(np.median(ref.maxhold))
        if near.any() and float(np.max(ref.maxhold[near])) > floor + KEYED_IN_BACKGROUND_DB:
            self.abort(now, 'A strong signal was already on the test frequency during the background '
                            'capture. Make sure the transmitter is OFF until prompted, then retry. '
                            '(If this is a fixed always-on source, set Background to 0 s.)')

    def feed(self, req, start, delta, power, now):
        if self.finished:
            return
        power = np.asarray(power, dtype=np.float64)
        freqs = _freqs(start, delta, power.size)
        self.sweeps += 1
        if self._overload(power, now):
            return
        kind = req['kind']
        if self.phase == 'background':
            self.refs[kind].add(freqs, power)
            self._bg_cycle += 1
            self.last = (kind, freqs, power, None)
            self.tick(now)
            return

        thr, noise = _threshold(self.refs[kind] if self.params['background_s'] > 0 else None,
                                freqs, power)
        self.last = (kind, freqs, power, thr)
        bw = self.bw if kind == 'fund' else int(kind[1:]) * self.bw
        em = measure_emission(freqs, power, thr, noise, bw)
        if self.phase == 'waiting' and kind == 'fund':
            if em is not None:
                self._enter('measuring', now, self.params['duration_s'])
                self._record(freqs, power, thr, noise, em, now)
        elif self.phase == 'measuring' and kind == 'fund':
            self._record(freqs, power, thr, noise, em, now)
        elif self.phase == 'harmonics' and self._harm_queue:
            head = self._harm_queue[0]
            if head.startswith('h') and kind == head:
                self._record_harmonic(int(kind[1:]), freqs, power, thr, noise)
                self._harm_queue.pop(0)
            elif head.startswith('check') and kind == 'fund':
                n = int(head[5:])
                self.harm[n]['carrier_ok'] = bool(self.harm[n]['carrier_ok']) or em is not None
                self._harm_queue.pop(0)
            if not self._harm_queue:
                self._finish(now)
                return
        self.tick(now)

    def _record(self, freqs, power, thr, noise, em, now=0.0):
        self.meas.append(em)
        self.meas_t.append(now)
        if self.meas_freqs is None:
            self.meas_freqs = freqs
            self.maxhold = power.copy()
            self.sum_lin = _lin(power)
        else:
            p = np.interp(self.meas_freqs, freqs, power)
            self.maxhold = np.maximum(self.maxhold, p)
            self.sum_lin += _lin(p)
        if em is not None and self.params['max_spurious_dbc'] is not None:
            if self.hopping:
                # Every channel in the band is the transmitter's own.
                outside = (freqs < self.band[0] - self.bw) | (freqs > self.band[1] + self.bw)
            else:
                outside = np.abs(freqs - em['center_hz']) > max(1.5 * self.bw, em['obw_hz'])
            spurs, floor = spurious_candidates(freqs, power, thr, noise, outside, em['power_dbm'])
            if floor is not None:
                self.spur_floor = floor if self.spur_floor is None else min(self.spur_floor, floor)
            self.spur_obs.append(spurs)

    def _hop_powers(self, hits):
        """Per-sweep power, for a hopper only the strongest half: a sweep that
        catches a hop part-way through its dwell reads low by design."""
        pw = np.array([m['power_dbm'] for m in hits])
        if self.hopping and pw.size > 1:
            pw = np.sort(pw)[pw.size // 2:]
        return pw

    def _carrier_power(self):
        hits = [m for m in self.meas if m]
        return float(np.median(self._hop_powers(hits))) if hits else None

    def _harmonic_region(self, n):
        """Where the n-th harmonic of *this* transmitter can be: n x its own
        frequencies, not the whole harmonic span (a PCS phone at 1866 MHz is
        not the 2nd harmonic of a 910 MHz transmitter)."""
        if self.hopping:
            # n x the hops actually seen, not n x (band +/- a configured width):
            # a PCS downlink at 1872 MHz is not the 2nd harmonic of hops that
            # stop at 926 MHz.
            lo, hi = self._hop_extent()
            return n * (lo - self.tol), n * (hi + self.tol)
        hits = [m for m in self.meas if m]
        fc = float(np.median([m['center_hz'] for m in hits])) if hits else self.f0
        width = max(float(np.median([m['obw_hz'] for m in hits])) if hits else 0.0, self.bw)
        drift = (max(m['center_hz'] for m in hits) - min(m['center_hz'] for m in hits)) if hits else self.tol
        half = n * (width / 2 + drift / 2)
        return n * fc - half, n * fc + half

    def _hop_extent(self):
        """(lowest, highest) Hz any of the transmitter's own hops occupied, or
        the configured band before any were seen."""
        own, _ = own_emissions([m for m in self.meas if m])
        if not own:
            return self.band
        return min(m['cl_lo_hz'] for m in own), max(m['cl_hi_hz'] for m in own)

    def _record_harmonic(self, n, freqs, power, thr, noise):
        h = self.harm[n]
        h['sweeps'] += 1
        carrier = self._carrier_power()
        if carrier is None:
            return
        lo, hi = self._harmonic_region(n)
        delta = float(freqs[1] - freqs[0])
        region = (freqs >= lo - 3 * delta) & (freqs <= hi + 3 * delta)
        if not region.any():
            return
        floor = float(np.median(thr[region])) - carrier
        h['floor_dbc'] = floor if h['floor_dbc'] is None else min(h['floor_dbc'], floor)
        found = hot_clusters(freqs, power, thr, noise, region, limit=1)
        if found:
            em = dict(found[0], dbc=found[0]['power_dbm'] - carrier)
            if h['best'] is None or em['dbc'] > h['best']['dbc']:
                h['best'] = em

    # -- scoring

    def _finish(self, now):
        self.result = self._score(now)
        self._enter('done', now)

    def _score(self, now):
        p = self.params
        hits = [m for m in self.meas if m]
        total = len(self.meas)
        checks = []

        def check(key, label, status, measured=None, limit=None, detail=''):
            checks.append({'key': key, 'label': label, 'status': status,
                           'measured': measured, 'limit': limit, 'detail': detail})

        meas = {'sweeps': total, 'hits': len(hits)}
        spectrum = None
        if self.meas_freqs is not None:
            avg = 10 * np.log10(self.sum_lin / max(total, 1))
            bg = self.refs['fund'].on(self.meas_freqs) if self.refs['fund'].count else None
            spectrum = _trace(self.meas_freqs, {
                'average': avg, 'maxhold': self.maxhold,
                'background': (bg[0] - DETECT_OVER_BG_DB) if bg is not None else None,
            }, REPORT_DISPLAY_POINTS)

        if len(hits) < 2:
            check('carrier', 'Carrier detected', 'fail',
                  detail=('No carrier rose above the background on or near '
                          f'{p["frequency_mhz"]:.6f} MHz.' if not hits else
                          'The carrier appeared in only one sweep -- too brief to measure.'))
            return self._result(now, 'fail', checks, meas, spectrum,
                                f'FAIL -- no carrier detected at {p["frequency_mhz"]:.6f} MHz')
        check('carrier', 'Carrier detected', 'pass', measured=len(hits),
              detail=f'Present in {len(hits)} of {total} measuring sweeps.')

        delta = float(self.meas_freqs[1] - self.meas_freqs[0])
        unc = self.ref_ppm * 1e-6 * self.f0 + delta / 2
        own, others = own_emissions(hits)
        if others:
            weakest = min(others, key=lambda m: m['peak_dbm'])
            self.notes.append(
                f'{len(others)} sweep(s) caught only a much weaker signal (e.g. {weakest["peak_hz"] / 1e6:.3f} MHz '
                f'at {weakest["peak_dbm"]:.0f} dBm, more than {OWN_LEVEL_WINDOW_DB:g} dB below the transmitter) -- '
                'not counted as the transmitter. A background capture with the transmitter off removes these.')
        hop_width = float(np.median([m['obw_hz'] for m in own]))
        spacing = max(hop_width, 3 * delta)
        channels = distinct_channels([m['peak_hz'] for m in own], spacing)
        seems_hopping = False
        meas.update({'channels_seen': channels, 'uncertainty_hz': _r(unc, 1), 'tolerance_hz': _r(self.tol, 1)})
        if self.hopping:
            edge_lo, edge_hi = self._hop_extent()
            b_lo, b_hi = self.band
            worst = max(b_lo - edge_lo, edge_hi - b_hi)   # > 0 = outside the band
            status = 'pass' if worst <= self.tol else 'fail'
            if status == 'pass' and worst > self.tol - unc:
                status = 'marginal'
            check('band', 'Stays inside its band', status, measured=_r(worst, 1), limit=_r(self.tol, 1),
                  detail=f'Hops seen from {edge_lo / 1e6:.4f} to {edge_hi / 1e6:.4f} MHz; allowed '
                         f'{b_lo / 1e6:g}-{b_hi / 1e6:g} MHz (+/-{self.tol:.0f} Hz); measurement '
                         f'uncertainty +/-{unc:.0f} Hz.')
            min_hop = p.get('min_hop_channels')
            if min_hop:
                check('hopping', 'Hopping', 'pass' if channels >= min_hop else 'fail',
                      measured=channels, limit=min_hop,
                      detail=f'{channels} distinct channels used in {p["duration_s"]:g} s (needs >= {min_hop}); '
                             'a hopping transmitter stuck on one channel fails here.')
            meas.update({'frequency_mhz': None, 'band_edge_low_mhz': round(edge_lo / 1e6, 6),
                         'band_edge_high_mhz': round(edge_hi / 1e6, 6)})
            err = None
        else:
            f_key = 'center_hz' if p['freq_method'] == 'center' else 'peak_hz'
            f_vals = np.array([m[f_key] for m in hits])
            errs = f_vals - self.f0
            err = float(np.median(errs))
            status = 'pass' if abs(err) <= self.tol else 'fail'
            if status == 'pass' and abs(err) > self.tol - unc:
                status = 'marginal'
            check('frequency', 'Frequency error', status, measured=_r(err, 1), limit=_r(self.tol, 1),
                  detail=f'{err:+.0f} Hz ({err / self.f0 * 1e6:+.2f} ppm); tolerance +/-{self.tol:.0f} Hz; '
                         f'measurement uncertainty +/-{unc:.0f} Hz.')
            meas.update({
                'frequency_mhz': round(float(np.median(f_vals)) / 1e6, 7),
                'freq_error_hz': _r(err, 1),
                'freq_error_ppm': _r(err / self.f0 * 1e6, 3),
                'freq_error_min_hz': _r(float(errs.min()), 1),
                'freq_error_max_hz': _r(float(errs.max()), 1),
                'drift_hz': _r(float(errs.max() - errs.min()), 1),
            })
            peaks = [m['peak_hz'] for m in own]
            # Judged against the measured per-sweep width, not the configured
            # channel: a hopper's per-sweep emission is one narrow channel.
            if channels >= 4 and max(peaks) - min(peaks) > 4 * hop_width:
                seems_hopping = True
                self.notes.append(
                    f'The emission jumped between {channels} channels across {min(peaks) / 1e6:.3f}-'
                    f'{max(peaks) / 1e6:.3f} MHz: this looks like a frequency-hopping transmitter. '
                    'Re-test with Signal type "Frequency hopping" and its band edges -- the frequency '
                    'and power-stability checks here assume one fixed carrier.')

        pw_all = np.array([m['power_dbm'] for m in hits])
        pw = self._hop_powers(hits)
        at_input = float(np.median(pw))
        tx = at_input + p['path_loss_db']
        spread = _pct(pw_all, 95) - _pct(pw_all, 5)
        meas.update({
            'power_at_analyzer_dbm': _r(at_input, 2),
            'power_dbm': _r(tx, 2),
            'power_w': _r(10 ** ((tx - 30) / 10), 4),
            'power_min_dbm': _r(float(pw_all.min()) + p['path_loss_db'], 2),
            'power_max_dbm': _r(float(pw_all.max()) + p['path_loss_db'], 2),
            'power_spread_db': _r(spread, 2),
            'peak_dbm': _r(float(np.median([m['peak_dbm'] for m in hits])) + p['path_loss_db'], 2),
        })
        lo_lim, hi_lim = p['power_min_dbm'], p['power_max_dbm']
        if lo_lim is None and hi_lim is None:
            check('power', 'Output power', 'skipped', measured=_r(tx, 1), detail='No power limits set.')
        else:
            ok = (lo_lim is None or tx >= lo_lim) and (hi_lim is None or tx <= hi_lim)
            margin = min([abs(tx - x) for x in (lo_lim, hi_lim) if x is not None])
            status = 'pass' if ok else 'fail'
            if ok and margin < 1.0:
                status = 'marginal'
            rng = (f'{lo_lim:g} to {hi_lim:g} dBm' if lo_lim is not None and hi_lim is not None
                   else (f'>= {lo_lim:g} dBm' if lo_lim is not None else f'<= {hi_lim:g} dBm'))
            check('power', 'Output power', status, measured=_r(tx, 1), limit=rng,
                  detail=f'{tx:.1f} dBm ({10 ** ((tx - 30) / 10):.3g} W) at the transmitter = '
                         f'{at_input:.1f} dBm measured + {p["path_loss_db"]:g} dB path loss'
                         + (' (strongest half of sweeps: each hop fully captured).' if self.hopping else '.'))
        if not ACCURATE_INPUT_DBM[0] <= at_input <= ACCURATE_INPUT_DBM[1]:
            self.notes.append(f'Level at the analyzer was {at_input:.1f} dBm, outside its specified '
                              f'accuracy range ({ACCURATE_INPUT_DBM[0]:g} to {ACCURATE_INPUT_DBM[1]:g} dBm); '
                              'power readings are less certain.')

        if p['max_power_variation_db'] is not None:
            if self.hopping:
                check('stability', 'Power stability', 'skipped', measured=_r(spread, 1),
                      detail='Not meaningful for a hopping transmitter: each sweep catches a hop part-way '
                             f'through its dwell, so the per-sweep level varies by design ({spread:.1f} dB here).')
            else:
                check('stability', 'Power stability', 'pass' if spread <= p['max_power_variation_db'] else 'fail',
                      measured=_r(spread, 1), limit=p['max_power_variation_db'],
                      detail=f'{spread:.1f} dB between the 5th and 95th percentile sweep.')

        presence = 100.0 * len(hits) / total
        meas['presence_pct'] = _r(presence, 1)
        if self.hopping:
            # A sweep that lands while the transmitter changes channel sees
            # nothing; that is hopping, not dropping out. What matters is
            # whether it ever goes quiet for longer than a hop or two.
            # Only stretches of misses count, so a slow sweep is not "silence".
            gap, last_hit, missed = 0.0, None, False
            for t_m, m in zip(self.meas_t, self.meas):
                if m:
                    if missed and last_hit is not None:
                        gap = max(gap, t_m - last_hit)
                    last_hit, missed = t_m, False
                else:
                    missed = True
            if missed and last_hit is not None:
                gap = max(gap, self.meas_t[-1] - last_hit)
            # Scaled to the sweep rate actually achieved: a narrow, unaveraged
            # span can take ~0.5 s a sweep, and two unlucky sweeps in a row
            # between hops are still not a dropout.
            steps = np.diff(self.meas_t)
            limit = max(HOP_MAX_GAP_S, 3.5 * float(np.median(steps))) if steps.size else HOP_MAX_GAP_S
            meas['longest_gap_s'] = _r(gap, 2)
            check('presence', 'Transmitting continuity', 'pass' if gap <= limit else 'fail',
                  measured=_r(gap, 2), limit=_r(limit, 2),
                  detail=f'Longest silence {gap:.2f} s (limit {limit:.1f} s); seen in {presence:.0f} % of '
                         f'sweeps over {p["duration_s"]:g} s -- sweeps that land between hops are normal.')
        else:
            check('presence', 'Carrier continuity', 'pass' if presence >= p['min_presence_pct'] else 'fail',
                  measured=_r(presence, 1), limit=p['min_presence_pct'],
                  detail=f'Carrier present in {presence:.0f} % of sweeps over {p["duration_s"]:g} s '
                         '(drops out = intermittent transmitter, PTT released, or a loose connection).')

        obw = hop_width
        meas['obw_khz'] = _r(obw / 1e3, 3)
        if p['max_obw_khz'] is not None:
            check('obw', 'Hop channel width (99 %)' if self.hopping else 'Occupied bandwidth (99 %)', 'pass' if obw <= p['max_obw_khz'] * 1e3 else 'fail',
                  measured=_r(obw / 1e3, 2), limit=p['max_obw_khz'],
                  detail=f'{obw / 1e3:.2f} kHz vs a {p["max_obw_khz"]:g} kHz limit.')

        if p['max_spurious_dbc'] is not None:
            lim = p['max_spurious_dbc']
            persistent, transient = group_persistent(self.spur_obs, max(self.bw / 2, 3 * delta),
                                                     SPUR_MIN_PRESENCE)
            if transient:
                loudest = max(transient, key=lambda g: max(g['dbcs']))
                self.notes.append(
                    f'Ignored {len(transient)} out-of-channel emission(s) that came and went independently of '
                    f'the transmitter (loudest near {loudest["freq_hz"] / 1e6:.3f} MHz) -- ambient signals, '
                    'not spurs.')
            if persistent:
                worst = max(persistent, key=lambda g: float(np.median(g['dbcs'])))
                dbc = float(np.median(worst['dbcs']))
                meas['spurious'] = {'freq_mhz': round(worst['freq_hz'] / 1e6, 6), 'dbc': _r(dbc, 1)}
                check('spurious', 'In-span spurious', 'pass' if dbc <= lim else 'fail',
                      measured=_r(dbc, 1), limit=lim,
                      detail=f'Worst emission outside the {"band" if self.hopping else "channel"}: {dbc:.1f} dBc '
                             f'at {worst["freq_hz"] / 1e6:.6f} MHz, present in {len(worst["sweeps"])} of '
                             f'{len(self.spur_obs)} sweeps.')
            else:
                floor = self.spur_floor
                status = 'pass' if floor is not None and floor <= lim else 'inconclusive'
                check('spurious', 'In-span spurious', status, measured=None, limit=lim,
                      detail=(f'Nothing above the background; could have seen spurs down to '
                              f'{floor:.0f} dBc.' if floor is not None else 'Span too narrow to check.')
                      + ('' if status == 'pass' else ' Raise the level at the analyzer to verify this limit.'))

        harmonics = []
        for n in self.harmonics:
            h = self.harm[n]
            lim = p['max_harmonic_dbc']
            label = f'{_ordinal(n)} harmonic'
            r_lo, r_hi = self._harmonic_region(n)
            entry = {'n': n, 'freq_mhz': round(n * self.f0 / 1e6, 6), 'dbc': None,
                     'floor_dbc': _r(h['floor_dbc'], 1),
                     'region_mhz': [round(r_lo / 1e6, 4), round(r_hi / 1e6, 4)]}
            if h['carrier_ok'] is False or h['sweeps'] == 0:
                check(f'h{n}', label, 'inconclusive', limit=lim,
                      detail='The carrier dropped before this harmonic was measured -- keep transmitting '
                             'until the test says Done.')
            elif h['best'] is not None:
                entry['dbc'] = _r(h['best']['dbc'], 1)
                entry['freq_mhz'] = round(h['best']['peak_hz'] / 1e6, 6)
                check(f'h{n}', label, 'pass' if h['best']['dbc'] <= lim else 'fail',
                      measured=entry['dbc'], limit=lim,
                      detail=f'{h["best"]["dbc"]:.1f} dBc at {h["best"]["peak_hz"] / 1e6:.4f} MHz.')
            else:
                fl = h['floor_dbc']
                status = 'pass' if fl is not None and fl <= lim else 'inconclusive'
                check(f'h{n}', label, status, limit=lim,
                      detail=(f'Not detected between {r_lo / 1e6:.2f} and {r_hi / 1e6:.2f} MHz '
                              f'(below {fl:.0f} dBc).' if fl is not None else 'Not detected.'))
            harmonics.append(entry)
        for n in self.skipped_harmonics:
            check(f'h{n}', f'{_ordinal(n)} harmonic', 'skipped',
                  detail=f'{n * self.f0 / 1e6:.1f} MHz is above the analyzer\'s {ANALYZER_MAX_MHZ:g} MHz range.')
        meas['harmonics'] = harmonics

        if not self.hopping and seems_hopping:
            # Checks built on "one fixed carrier" can't be trusted on a hopper:
            # the stability spread is hop timing, and the harmonic window was
            # sized by the hop spread. Frequency error stays failed -- the
            # transmitter really isn't on one frequency.
            for c in checks:
                if c['status'] == 'fail' and (c['key'] == 'stability' or c['key'].startswith('h')):
                    c['status'] = 'inconclusive'
                    c['detail'] += ' Not trusted here: the transmitter is hopping -- re-test in hopping mode.'

        failed = [c for c in checks if c['status'] == 'fail']
        verdict = 'fail' if failed else 'pass'
        if self.hopping:
            summary = (f'{verdict.upper()} -- hopping {meas["band_edge_low_mhz"]:.3f}-'
                       f'{meas["band_edge_high_mhz"]:.3f} MHz on {channels} channels, {tx:.1f} dBm, '
                       f'hop width {obw / 1e3:.0f} kHz')
        else:
            summary = (f'{verdict.upper()} -- {meas["frequency_mhz"]:.6f} MHz '
                       f'({err:+.0f} Hz), {tx:.1f} dBm, OBW {obw / 1e3:.2f} kHz')
        if failed:
            summary += '; failed: ' + ', '.join(c['label'].lower() for c in failed)
        return self._result(now, verdict, checks, meas, spectrum, summary)

    def _result(self, now, verdict, checks, meas, spectrum, summary):
        return {
            'id': self.id,
            'mode': 'test',
            'started_at': _iso(self.started),
            'finished_at': _iso(now),
            'requested_by': self.requested_by,
            'equipment': self.equipment,
            'profile': self.profile,
            'params': self.params,
            'analyzer': self.analyzer,
            'verdict': verdict,
            'attention': any(c['status'] in ('marginal', 'inconclusive') for c in checks),
            'summary': summary,
            'checks': checks,
            'measurements': meas,
            'spectrum': spectrum,
            'notes': list(self.notes),
        }

    # -- display

    def _prompt(self, now):
        left = max(0, math.ceil((self.phase_ends or now) - now))
        return {
            'background': f'Keep the transmitter OFF -- capturing the background ({left} s)',
            'waiting': f'Key the transmitter now (waiting up to {left} s)',
            'measuring': f'Keep transmitting -- measuring ({left} s left)',
            'harmonics': 'Keep transmitting -- checking harmonics',
            'done': 'Test complete -- you can unkey the transmitter',
            'cancelled': 'Test cancelled -- unkey the transmitter',
            'error': 'Test stopped -- unkey the transmitter',
        }.get(self.phase, '')

    def live(self, now):
        hits = [m for m in self.meas if m]
        latest = hits[-1] if hits else None
        stats = None
        if latest and self.hopping:
            own, _ = own_emissions(hits)
            lo_e = min(m['lo_hz'] for m in own)
            hi_e = max(m['hi_hz'] for m in own)
            spacing = max(float(np.median([m['obw_hz'] for m in own])), 1.0)
            stats = {
                'hopping': True,
                'frequency_mhz': round(latest['peak_hz'] / 1e6, 6),
                'band_edge_low_mhz': round(lo_e / 1e6, 6),
                'band_edge_high_mhz': round(hi_e / 1e6, 6),
                'channels_seen': distinct_channels([m['peak_hz'] for m in own], spacing),
                'power_dbm': _r(float(np.median(self._hop_powers(hits))) + self.params['path_loss_db'], 2),
                'obw_khz': _r(latest['obw_hz'] / 1e3, 3),
                'presence_pct': _r(100.0 * len(hits) / len(self.meas), 1),
                'in_tolerance': lo_e >= self.band[0] - self.tol and hi_e <= self.band[1] + self.tol,
            }
        elif latest:
            f_key = 'center_hz' if self.params['freq_method'] == 'center' else 'peak_hz'
            err = latest[f_key] - self.f0
            tx = latest['power_dbm'] + self.params['path_loss_db']
            stats = {
                'frequency_mhz': round(latest[f_key] / 1e6, 7),
                'freq_error_hz': _r(err, 1),
                'freq_error_ppm': _r(err / self.f0 * 1e6, 3),
                'power_dbm': _r(tx, 2),
                'power_at_analyzer_dbm': _r(latest['power_dbm'], 2),
                'obw_khz': _r(latest['obw_hz'] / 1e3, 3),
                'presence_pct': _r(100.0 * len(hits) / len(self.meas), 1),
                'in_tolerance': abs(err) <= self.tol,
            }
        trace = None
        if self.last is not None:
            kind, freqs, power, thr = self.last
            series = {'current': power, 'threshold': thr}
            if kind == 'fund' and self.maxhold is not None and self.meas_freqs is not None \
                    and self.meas_freqs.size == freqs.size:
                series['maxhold'] = self.maxhold
            trace = dict(_trace(freqs, series, LIVE_DISPLAY_POINTS), kind=kind)
        return {
            'id': self.id,
            'mode': self.mode,
            'phase': self.phase,
            'phase_started': _iso(self.phase_started),
            'phase_ends': _iso(self.phase_ends) if self.phase_ends else None,
            'prompt': self._prompt(now),
            'started_at': _iso(self.started),
            'requested_by': self.requested_by,
            'equipment': self.equipment,
            'profile': self.profile,
            'params': self.params,
            'target': {'frequency_mhz': self.params['frequency_mhz'], 'tolerance_hz': _r(self.tol, 1),
                       'channel_bw_khz': self.params['channel_bw_khz'], 'span_khz': _r(self.span / 1e3, 3),
                       'signal_type': 'hopping' if self.hopping else 'carrier',
                       'band_low_mhz': self.params.get('band_low_mhz') if self.hopping else None,
                       'band_high_mhz': self.params.get('band_high_mhz') if self.hopping else None},
            'harmonics_planned': self.harmonics,
            'sweeps': self.sweeps,
            'stats': stats,
            'trace': trace,
            'error': self.error,
            'result': self.result,
        }


def _ordinal(n):
    return {2: '2nd', 3: '3rd'}.get(n, f'{n}th')


class LocateTest(_BaseTest):
    """"Where is this thing transmitting?" -- background over a range, wait for a
    new emission, then zoom in on it. Nothing is stored; the UI offers the found
    frequency as the test frequency."""

    mode = 'locate'
    REFINE_SPAN_HZ = 2e6
    REFINE_SWEEPS = 3
    CONFIRM_SWEEPS = 2

    def __init__(self, test_id, params, requested_by='', now=0.0, analyzer=None):
        super().__init__(test_id, params, {}, requested_by, now, analyzer)
        lo, hi = params['low_mhz'] * 1e6, params['high_mhz'] * 1e6
        self.center, self.span = (lo + hi) / 2, hi - lo
        self.points = 8001 if self.span > 50e6 else 4001
        self.ref = _Reference()
        self.candidate = None
        self.confirms = 0
        self.refine = []
        self._enter('background', now, params['background_s'])

    def ignore_ranges_mhz(self):
        if self.candidate is None:
            return []
        c = self.candidate['freq_hz']
        return [[(c - self.REFINE_SPAN_HZ) / 1e6, (c + self.REFINE_SPAN_HZ) / 1e6]]

    def next_request(self):
        if self.phase == 'refining':
            return {'kind': 'refine', 'center_hz': self.candidate['freq_hz'], 'span_hz': self.REFINE_SPAN_HZ,
                    'points': TEST_POINTS, 'averages': TEST_AVERAGES}
        return {'kind': 'wide', 'center_hz': self.center, 'span_hz': self.span,
                'points': self.points, 'averages': TEST_AVERAGES}

    def tick(self, now):
        if self.phase == 'background' and now >= self.phase_ends and self.ref.count >= 2:
            self._enter('waiting', now, self.params['wait_timeout_s'])
        elif self.phase == 'waiting' and now >= self.phase_ends:
            self.result = {'found': False, 'message': f'No new transmission seen between '
                           f'{self.params["low_mhz"]:g} and {self.params["high_mhz"]:g} MHz within '
                           f'{self.params["wait_timeout_s"]:.0f} s.'}
            self._enter('done', now)

    def feed(self, req, start, delta, power, now):
        if self.finished:
            return
        power = np.asarray(power, dtype=np.float64)
        freqs = _freqs(start, delta, power.size)
        self.sweeps += 1
        if self._overload(power, now):
            return
        if req['kind'] == 'wide':
            if self.phase == 'background':
                self.ref.add(freqs, power)
                self.last = ('wide', freqs, power, None)
            elif self.phase == 'waiting':
                mh, _ = self.ref.on(freqs)
                thr = mh - DETECT_OVER_BG_DB + self.params['threshold_db']
                self.last = ('wide', freqs, power, thr)
                excess = power - thr
                i = int(np.argmax(excess))
                if excess[i] > 0:
                    f = float(freqs[i])
                    if self.candidate and abs(f - self.candidate['freq_hz']) <= max(3 * delta, 1e6):
                        self.confirms += 1
                    else:
                        self.confirms = 1
                    self.candidate = {'freq_hz': f, 'dbm': float(power[i]),
                                      'over_bg_db': float(excess[i] + self.params['threshold_db'])}
                    if self.confirms >= self.CONFIRM_SWEEPS:
                        self._enter('refining', now)
                else:
                    self.confirms = 0
        elif req['kind'] == 'refine' and self.phase == 'refining':
            floor = float(np.median(power))
            thr = np.full(power.shape, floor + DETECT_OVER_FLOOR_DB)
            self.last = ('refine', freqs, power, thr)
            em = measure_emission(freqs, power, thr, np.full(power.shape, _lin(floor)), 25e3)
            self.refine.append(em)
            if len(self.refine) >= self.REFINE_SWEEPS:
                self._finish_refine(now)
                return
        self.tick(now)

    def _finish_refine(self, now):
        got = [e for e in self.refine if e]
        if got:
            best = max(got, key=lambda e: e['peak_dbm'])
            self.result = {
                'found': True,
                'frequency_mhz': round(float(np.median([e['center_hz'] for e in got])) / 1e6, 6),
                'peak_mhz': round(best['peak_hz'] / 1e6, 6),
                'level_dbm': _r(float(np.median([e['power_dbm'] for e in got])), 1),
                'obw_khz': _r(float(np.median([e['obw_hz'] for e in got])) / 1e3, 2),
                'message': 'Transmission found.',
            }
        else:
            c = self.candidate
            self.result = {
                'found': True,
                'frequency_mhz': round(c['freq_hz'] / 1e6, 4),
                'peak_mhz': round(c['freq_hz'] / 1e6, 4),
                'level_dbm': _r(c['dbm'], 1),
                'obw_khz': None,
                'message': 'Seen on the wide sweep but it was gone by the zoom-in; the frequency is '
                           'only as precise as the wide sweep\'s bin width.',
            }
        self._enter('done', now)

    def _prompt(self, now):
        left = max(0, math.ceil((self.phase_ends or now) - now))
        return {
            'background': f'Keep the transmitter OFF -- learning the band ({left} s)',
            'waiting': f'Key the transmitter now (waiting up to {left} s)',
            'refining': 'Keep transmitting -- zooming in',
            'done': 'Done -- you can unkey the transmitter',
            'cancelled': 'Cancelled -- unkey the transmitter',
            'error': 'Stopped -- unkey the transmitter',
        }.get(self.phase, '')

    def live(self, now):
        trace = None
        if self.last is not None:
            kind, freqs, power, thr = self.last
            trace = dict(_trace(freqs, {'current': power, 'threshold': thr}, LIVE_DISPLAY_POINTS), kind=kind)
        return {
            'id': self.id,
            'mode': self.mode,
            'phase': self.phase,
            'phase_started': _iso(self.phase_started),
            'phase_ends': _iso(self.phase_ends) if self.phase_ends else None,
            'prompt': self._prompt(now),
            'started_at': _iso(self.started),
            'requested_by': self.requested_by,
            'params': self.params,
            'candidate': ({'frequency_mhz': round(self.candidate['freq_hz'] / 1e6, 4),
                           'level_dbm': _r(self.candidate['dbm'], 1)} if self.candidate else None),
            'sweeps': self.sweeps,
            'trace': trace,
            'error': self.error,
            'result': self.result,
        }


# ------------------------------------------------------------ results storage

def result_path(result_id):
    """Caller must have matched ``RESULT_ID_RE`` first."""
    return os.path.join(RESULTS_DIR, f'{result_id}.json')


def index_entry(result):
    m = result.get('measurements') or {}
    eq = result.get('equipment') or {}
    return {
        'id': result['id'],
        'started_at': result.get('started_at'),
        'finished_at': result.get('finished_at'),
        'verdict': result.get('verdict'),
        'attention': bool(result.get('attention')),
        'summary': result.get('summary', ''),
        'requested_by': result.get('requested_by', ''),
        'equipment_name': eq.get('name', ''),
        'serial': eq.get('serial', ''),
        'profile_name': (result.get('profile') or {}).get('name', ''),
        'frequency_mhz': (result.get('params') or {}).get('frequency_mhz'),
        'signal_type': (result.get('params') or {}).get('signal_type', 'carrier'),
        'band_low_mhz': (result.get('params') or {}).get('band_low_mhz'),
        'band_high_mhz': (result.get('params') or {}).get('band_high_mhz'),
        'channels_seen': m.get('channels_seen'),
        'measured_mhz': m.get('frequency_mhz'),
        'freq_error_hz': m.get('freq_error_hz'),
        'freq_error_ppm': m.get('freq_error_ppm'),
        'power_dbm': m.get('power_dbm'),
        'obw_khz': m.get('obw_khz'),
        'failed_checks': [c['label'] for c in result.get('checks') or [] if c.get('status') == 'fail'],
    }
