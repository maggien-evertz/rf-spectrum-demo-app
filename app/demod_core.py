"""Signal analyzer (constellation) for the 7881SA -- shared core.

The unit has a built-in DVB-S/S2/S2X/DSS demodulator behind
``POST /api/demod/getAnalysis/`` (taken from its web GUI bundle, like the rest
of this API; not in the user manual). One call tunes it to a carrier, runs the
analysis and returns 4096 I/Q symbols plus SNR, carrier frequency error,
symbol-rate error and a lock flag.

Two properties of that call shape everything here, both measured on the unit:

* It takes ~4.5 s and the analyzer can't sweep meanwhile (a getTrace sent
  during one waited ~9 s). So, like the waterfall focus, analysis runs only
  while someone is watching -- the page renews a request file (``TTL_S``) --
  and ``spectrum_monitor.py`` (the analyzer's only driver) interleaves it with
  monitoring sweeps rather than starving detection.
* ``lock`` is not proof of a carrier: on plain noise at 915 MHz it reported
  lock with ~4.4 dB SNR and a wandering frequency error. Only a tight
  constellation with a steady SNR well above that means a real demodulation.

Contract (files in SPECTRUM_DIR):
  spectrum_demod.json        request -- written by server.py, read by the monitor
  spectrum_demod_state.json  results + the unit's capabilities -- written by the monitor
"""
import math
import os
import time

import spectrum_core as sc

REQUEST_PATH = os.path.join(sc.SPECTRUM_DIR, 'spectrum_demod.json')
STATE_PATH = os.path.join(sc.SPECTRUM_DIR, 'spectrum_demod_state.json')

TTL_S = 30.0
SERIES_LIMIT = 120              # measurements kept for the SNR / error history
IQ_DECIMALS = 4

ROLL_OFFS = ('5', '10', '15', '20', '25', '30', '35')       # percent, as the unit names them
FRAME_LENGTHS = ('NORMAL', 'SHORT')
ON_OFF = ('ENABLE', 'DISABLE')

# What this deployment's unit reported (getStatus hardware.demodulator.configuration),
# used until the monitor has asked the unit itself.
DEFAULT_CAPABILITIES = {
    'min_mhz': 1.5,
    'max_mhz': 6730.0,
    'max_symbol_rate_msps': 45.0,
    'max_scrambling_code': 262142,
    'modulation_standards': ['DVB-S', 'DVB-S2', 'DVB-S2X', 'DSS'],
    'modulation_codings': [
        'DVB-S QPSK-1/2', 'DVB-S QPSK-2/3', 'DVB-S QPSK-3/4', 'DVB-S QPSK-5/6', 'DVB-S QPSK-7/8',
        'DSS QPSK-1/2', 'DSS QPSK-2/3', 'DSS QPSK-6/7',
        'DVB-S2 QPSK-1/4', 'DVB-S2 QPSK-1/3', 'DVB-S2 QPSK-2/5', 'DVB-S2 QPSK-1/2', 'DVB-S2 QPSK-3/5',
        'DVB-S2 QPSK-2/3', 'DVB-S2 QPSK-3/4', 'DVB-S2 QPSK-4/5', 'DVB-S2 QPSK-5/6', 'DVB-S2 QPSK-8/9',
        'DVB-S2 QPSK-9/10', 'DVB-S2 8PSK-3/5', 'DVB-S2 8PSK-2/3', 'DVB-S2 8PSK-3/4', 'DVB-S2 8PSK-5/6',
        'DVB-S2 8PSK-8/9', 'DVB-S2 8PSK-9/10', 'DVB-S2 16APSK-2/3', 'DVB-S2 16APSK-3/4',
        'DVB-S2 16APSK-4/5', 'DVB-S2 16APSK-5/6', 'DVB-S2 16APSK-8/9', 'DVB-S2 16APSK-9/10',
        'DVB-S2 32APSK-3/4', 'DVB-S2 32APSK-4/5', 'DVB-S2 32APSK-5/6', 'DVB-S2 32APSK-8/9',
        'DVB-S2 32APSK-9/10'],
}

DEFAULT_SETTINGS = {
    'frequency_mhz': 1550.0,
    'modulation_standard': 'DVB-S',
    'modcod': 'DVB-S QPSK-1/2',
    'symbol_rate_msps': 20.0,
    'roll_off': '35',
    'scrambling_code': 0,
    'frame_length': 'NORMAL',
    'pilots': 'DISABLE',
    'delete_sync': 'DISABLE',
}


def capabilities_from_status(status):
    """The unit's getStatus -> capabilities dict, or None when it has no demodulator."""
    try:
        conf = status['hardware']['demodulator']['configuration']
        caps = {
            'min_mhz': float(conf['minimumFrequency']) / 1e6,
            'max_mhz': float(conf['maximumFrequency']) / 1e6,
            'max_symbol_rate_msps': float(conf['maximumSymbolRate']) / 1e6,
            'max_scrambling_code': int(conf['maximumScramblingCode']),
            'modulation_standards': [str(s) for s in conf['modulationStandards']],
            'modulation_codings': [str(s) for s in conf['modulationCodings']],
        }
    except (KeyError, TypeError, ValueError):
        return None
    return caps if caps['modulation_standards'] and caps['modulation_codings'] else None


def modcods_for(standard, caps):
    """The codings offered for a standard. The unit lists none of its own for
    DVB-S2X, which demodulates the DVB-S2 set, so that one falls back to it."""
    codings = caps['modulation_codings']
    own = [m for m in codings if m.split(' ', 1)[0] == standard]
    if not own and standard.startswith('DVB-S2'):
        own = [m for m in codings if m.split(' ', 1)[0] == 'DVB-S2']
    return own


def validate_settings(raw, caps=None):
    """Page form -> (settings, errors). Unknown keys are dropped."""
    caps = caps or DEFAULT_CAPABILITIES
    if not isinstance(raw, dict):
        return None, ['Settings must be a JSON object']
    s = dict(DEFAULT_SETTINGS)
    errors = []

    def number(key, cast=float):
        if raw.get(key) in (None, ''):
            return s[key]
        try:
            v = cast(raw[key])
        except (TypeError, ValueError):
            errors.append(f'{key} must be a number')
            return s[key]
        if isinstance(v, float) and not math.isfinite(v):
            errors.append(f'{key} must be a number')
            return s[key]
        return v

    s['frequency_mhz'] = number('frequency_mhz')
    if not caps['min_mhz'] <= s['frequency_mhz'] <= caps['max_mhz']:
        errors.append(f'Frequency must be between {caps["min_mhz"]:g} and {caps["max_mhz"]:g} MHz')
    s['symbol_rate_msps'] = number('symbol_rate_msps')
    if not 1.0 <= s['symbol_rate_msps'] <= caps['max_symbol_rate_msps']:
        errors.append(f'Symbol rate must be between 1 and {caps["max_symbol_rate_msps"]:g} Msym/s')
    if raw.get('scrambling_code') not in (None, '') and \
            not str(raw['scrambling_code']).strip().lstrip('-').isdigit():
        errors.append('Scrambling code must be a whole number')
    else:
        s['scrambling_code'] = number('scrambling_code', int)
        if not 0 <= s['scrambling_code'] <= caps['max_scrambling_code']:
            errors.append(f'Scrambling code must be between 0 and {caps["max_scrambling_code"]}')

    for key, allowed in (('modulation_standard', caps['modulation_standards']), ('roll_off', ROLL_OFFS),
                         ('frame_length', FRAME_LENGTHS), ('pilots', ON_OFF), ('delete_sync', ON_OFF)):
        if raw.get(key) not in (None, ''):
            v = str(raw[key]).upper() if key in ('frame_length', 'pilots', 'delete_sync') else str(raw[key])
            if v in allowed:
                s[key] = v
            else:
                errors.append(f'{key} must be one of: {", ".join(allowed)}')
    offered = modcods_for(s['modulation_standard'], caps)
    if raw.get('modcod') not in (None, ''):
        s['modcod'] = str(raw['modcod'])
    if s['modcod'] not in offered:
        if raw.get('modcod') in (None, '') and offered:
            s['modcod'] = offered[0]
        else:
            errors.append(f'Modulation/coding "{s["modcod"]}" is not offered for {s["modulation_standard"]}')
    return s, errors


def to_api(settings, switch_port=1):
    """Validated settings -> the getAnalysis body the unit's own GUI sends."""
    return {
        'modulationStandard': settings['modulation_standard'],
        'modCod': settings['modcod'],
        'symbolRateHz': round(settings['symbol_rate_msps'] * 1e6),
        'rollOff': settings['roll_off'],
        'scramblingCode': int(settings['scrambling_code']),
        'frameLength': settings['frame_length'],
        'pilots': settings['pilots'],
        'deleteSync': settings['delete_sync'],
        'switchPort': int(switch_port),
        'frequencyHz': settings['frequency_mhz'] * 1e6,
    }


def settings_key(settings):
    return tuple(sorted((settings or {}).items()))


def parse_analysis(resp):
    """getAnalysis JSON -> (measurement dict, flat [i0, q0, i1, q1, ...]).

    The count fields (correctedBlocks, badBlocks, ...) are per-call deltas the
    GUI sums; they are passed through as-is when present.
    """
    if not isinstance(resp, dict):
        raise ValueError('response is not an object')
    iq = []
    for p in resp.get('iqData') or []:
        i, q = float(p['i']), float(p['q'])
        if math.isfinite(i) and math.isfinite(q):
            iq.append(round(i, IQ_DECIMALS))
            iq.append(round(q, IQ_DECIMALS))

    def num(key):
        v = resp.get(key)
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) else None

    m = {
        'lock': bool(resp.get('lock')) if resp.get('lock') is not None else None,
        'snr_db': num('snrDb'),
        'frequency_error_hz': num('frequencyErrorHz'),
        'symbol_rate_error_hz': num('symbolRateErrorHz'),
        'points': len(iq) // 2,
    }
    for src, dst in (('totalBlocks', 'total_blocks'), ('correctedBlocks', 'corrected_blocks'),
                     ('badBlocks', 'bad_blocks'), ('viterbiErrorCount', 'viterbi_errors')):
        if num(src) is not None:
            m[dst] = int(num(src))
    return m, iq


def read_request(now=None):
    """The live analysis request, or None when there is none or it has lapsed."""
    req = sc.read_json(REQUEST_PATH)
    if not isinstance(req, dict) or not isinstance(req.get('settings'), dict):
        return None
    if float(req.get('expires_epoch') or 0) < (time.time() if now is None else now):
        return None
    return req


def public_request(req):
    if not req:
        return None
    return {'settings': req['settings'], 'requested_by': req.get('requested_by', ''),
            'requested_at': req.get('requested_at'), 'expires_epoch': req.get('expires_epoch')}
