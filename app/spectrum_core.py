"""RF spectrum monitoring for the Evertz 7881SA -- shared core.

Holds the config file contract, the analyzer's
REST client and the baseline/anomaly detector. No Flask in here, so the detector
is testable on its own (``tests/test_spectrum_core.py``).

The 7881SA REST API is undocumented in the user manual. Everything the client
sends was taken from the unit's own web GUI bundle and verified against a live
unit (DecimatorD4/C-5S, software 3.0.0):

* auth header      ``Authorization: BasicSED base64(user:pass)`` on every call
* status           ``GET  /api/decimator/getStatus/``
* one sweep        ``POST /api/decimator/getTrace/`` with the GUI's full state
                   (``desiredSettings`` + ``markers`` + ``overviewBars``); the
                   server 400s with "Key not found" if any of the three is absent
* trace result     ``traces[0].tracePoints = {startFreq Hz, deltaFreq Hz, power[] dBm}``
"""
import base64
import copy
import json
import math
import os
import secrets
import time
from collections import deque
from datetime import datetime, timezone

import numpy as np
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SPECTRUM_DIR = os.environ.get('SPECTRUM_DIR') or os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SPECTRUM_DIR, 'spectrum.json')
BASELINE_PATH = os.path.join(SPECTRUM_DIR, 'spectrum_baseline.json')
STATE_PATH = os.path.join(SPECTRUM_DIR, 'spectrum_state.json')
# Held (locked) by the running monitor for its whole life. The OS drops the
# lock the moment that process ends, however it ends (window closed, killed),
# so it says for certain whether a monitor is running -- unlike the age of the
# state file, which still looks fresh for a while after a hard stop.
MONITOR_LOCK_PATH = os.path.join(SPECTRUM_DIR, 'spectrum_monitor.lock')
# Written by server.py to ask the monitor to empty its event log.
HISTORY_CLEAR_PATH = os.path.join(SPECTRUM_DIR, 'history_clear.json')


def _lock_file(f):
    f.seek(0)
    if os.name == 'nt':
        import msvcrt
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def acquire_monitor_lock():
    """The open, locked file (keep it open while running), or None if another
    monitor holds it."""
    f = open(MONITOR_LOCK_PATH, 'a+')
    try:
        _lock_file(f)
    except OSError:
        f.close()
        return None
    return f


def monitor_running():
    f = acquire_monitor_lock()
    if f is None:
        return True
    f.close()   # closing releases the lock
    return False

# Used until the unit has answered once; afterwards the sweep is sized from the
# limits the unit itself reports (readOnly.maxSpan / maxCenterFrequency), so the
# "full range" follows the hardware rather than the manual's 5-6730 MHz figure.
FALLBACK_CENTER_HZ = 3367.5e6
FALLBACK_SPAN_HZ = 6725e6

DISPLAY_POINTS = 1500
HISTORY_LIMIT = 200

DEFAULT_CONFIG = {
    'version': 1,
    'enabled': True,
    'host': '192.168.10.25',
    'username': 'Admin',
    'password': '',
    'verify_tls': False,
    # 10 MHz reference. External only when one is actually cabled to the unit's
    # REF input; accuracy_ppm is what equipment tests quote as their frequency
    # uncertainty (2.6 ppm is the internal reference's spec).
    'reference': {'external': False, 'accuracy_ppm': 2.6},
    # Spectrum alerts have no asset, but every alert consumer (map popup, search,
    # statistics) dereferences coordinates/pip_details -- so they are pinned here.
    'location': {'name': 'RF Spectrum Monitor', 'lat': None, 'lon': None},
    # attenuation_db: the analyzer's input attenuation for every sweep, or None
    # for the unit's automatic attenuation. Auto steps ~10 dB when a strong burst
    # arrives, which lifts the whole noise floor for a sweep or two (the live
    # trace jumping up and down); a fixed value keeps the floor steady.
    'scan': {'points': 8001, 'averages': 5, 'interval_s': 2.0, 'attenuation_db': 0},
    # Live view only (trace + full-span waterfall): averages for the extra
    # display-only sweeps, and how many recent sweeps each update averages.
    # Detection always uses scan.* sweeps, so these never change what alerts.
    'display': {'averages': 1, 'smooth_sweeps': 4},
    'baseline': {'sweeps': 150},
    'detection': {
        'margin_db': 8.0,
        'k_sigma': 6.0,
        'baseline_percentile': 99.0,
        'window_sweeps': 15,
        'min_hit_ratio': 0.8,
        'min_duration_s': 60.0,
        'clear_after_s': 60.0,
        'merge_gap_bins': 2,
        'min_width_bins': 1,
        'realert_cooldown_s': 600.0,
        # Hot spots this close together are one signal. Frequency hoppers (ISM
        # telemetry, drone control links) land on a different channel every
        # sweep; matched only bin-to-bin, each hop looked like a new signal and
        # nothing ever stayed consistent long enough to register.
        'track_merge_mhz': 30.0,
        # A dip below min_hit_ratio shorter than this pauses the consistency
        # clock instead of restarting it. Registering still requires being
        # consistent at that moment.
        'dropout_grace_s': 15.0,
    },
    'ignore_ranges_mhz': [],
    # CFAR signal detection on each analysed sweep (cfar_core.py).
    'cfar': {'enabled': True, 'method': 'os', 'ref_bins': 64, 'guard_bins': 4, 'percentile': 25.0,
             'margin_db': 10.0, 'merge_gap_bins': 1, 'confirm_anomalies': False},
    'alert': {'priority': 'High', 'assign_to': ''},
    'server_url': 'http://127.0.0.1:8081',
    'baseline_requested_at': None,
    'monitor_token': '',
}

# (section, key) -> (type, min, max). The only fields the UI may change; anything
# else in a config POST is ignored, so a client cannot overwrite the token.
_NUMERIC_FIELDS = {
    ('scan', 'points'): (int, 401, 40001),
    ('scan', 'averages'): (int, 1, 255),
    ('scan', 'interval_s'): (float, 0.5, 3600.0),
    ('display', 'averages'): (int, 1, 255),
    ('display', 'smooth_sweeps'): (int, 1, 10),
    ('baseline', 'sweeps'): (int, 10, 5000),
    ('detection', 'margin_db'): (float, 0.0, 60.0),
    ('detection', 'k_sigma'): (float, 0.0, 20.0),
    ('detection', 'baseline_percentile'): (float, 50.0, 100.0),
    ('detection', 'window_sweeps'): (int, 1, 500),
    ('detection', 'min_hit_ratio'): (float, 0.05, 1.0),
    ('detection', 'min_duration_s'): (float, 0.0, 86400.0),
    ('detection', 'clear_after_s'): (float, 0.0, 86400.0),
    ('detection', 'merge_gap_bins'): (int, 0, 100),
    ('detection', 'min_width_bins'): (int, 1, 1000),
    ('detection', 'realert_cooldown_s'): (float, 0.0, 604800.0),
    ('detection', 'track_merge_mhz'): (float, 0.0, 1000.0),
    ('detection', 'dropout_grace_s'): (float, 0.0, 3600.0),
    ('reference', 'accuracy_ppm'): (float, 0.0001, 100.0),
}
_PRIORITIES = ('Low', 'Medium', 'High', 'Critical')
ATTENUATION_MAX_DB = 45   # the unit clamps above this


def utc_now_iso():
    return datetime.now(timezone.utc).isoformat()


def parse_iso(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


# ---------------------------------------------------------------- file helpers

def write_json_atomic(path, obj):
    """``.tmp`` + ``os.replace``, like every other persisted file here.

    Retried because on Windows the replace fails while another process holds the
    target open -- the server reads the state file every couple of seconds.
    """
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, separators=(',', ':'))
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def read_json(path, default=None):
    for attempt in range(5):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except (PermissionError, json.JSONDecodeError):
            # Mid-replace on Windows, or a torn read; the next attempt sees the new file.
            time.sleep(0.05)
    return default


def _deep_merge(base, override):
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path=CONFIG_PATH):
    """Config merged over the defaults, so a key added later always has a value.

    Creates the file (with a fresh monitor token) when it is missing or has no
    token, because the token is what lets the monitor post alerts to the server.
    """
    raw = read_json(path, default=None)
    cfg = _deep_merge(DEFAULT_CONFIG, raw if isinstance(raw, dict) else {})
    if not cfg.get('monitor_token'):
        cfg['monitor_token'] = secrets.token_urlsafe(32)
        write_json_atomic(path, cfg)
    return cfg


def save_config(cfg, path=CONFIG_PATH):
    write_json_atomic(path, cfg)


# Kept by "reset all settings": without them the app would lose its analyzer.
RESET_KEEPS = ('host', 'username', 'password', 'verify_tls', 'server_url', 'monitor_token', 'baseline_requested_at')


def reset_config(cfg):
    """The default config, keeping the analyzer connection and the server's own keys."""
    new = copy.deepcopy(DEFAULT_CONFIG)
    for key in RESET_KEEPS:
        if key in cfg:
            new[key] = copy.deepcopy(cfg[key])
    return new


def public_config(cfg):
    """What the browser may see: never the analyzer password or the monitor token."""
    out = copy.deepcopy(cfg)
    out['has_password'] = bool(out.pop('password', ''))
    out.pop('monitor_token', None)
    return out


def apply_config_update(cfg, update):
    """Validate a partial update from the UI. Returns (new_cfg, errors)."""
    new = copy.deepcopy(cfg)
    errors = []
    if not isinstance(update, dict):
        return new, ['Body must be a JSON object']

    if 'enabled' in update:
        new['enabled'] = bool(update['enabled'])
    if 'verify_tls' in update:
        new['verify_tls'] = bool(update['verify_tls'])
    for key in ('host', 'username', 'server_url'):
        if key in update:
            val = str(update[key] or '').strip()
            if not val and key != 'username':
                errors.append(f'{key} cannot be empty')
            else:
                new[key] = val
    # Blank means "keep the stored one": the UI never receives the password back.
    if update.get('password'):
        new['password'] = str(update['password'])

    for (section, key), (typ, lo, hi) in _NUMERIC_FIELDS.items():
        sect = update.get(section)
        if not isinstance(sect, dict) or key not in sect:
            continue
        try:
            val = typ(sect[key])
            if isinstance(val, float) and not math.isfinite(val):
                raise ValueError
        except (TypeError, ValueError):
            errors.append(f'{section}.{key} must be a number')
            continue
        if not lo <= val <= hi:
            errors.append(f'{section}.{key} must be between {lo} and {hi}')
            continue
        new[section][key] = val

    scan = update.get('scan')
    if isinstance(scan, dict) and 'attenuation_db' in scan:
        val = scan['attenuation_db']
        if val in (None, '', 'auto'):
            new['scan']['attenuation_db'] = None
        else:
            try:
                val = int(val)
            except (TypeError, ValueError):
                errors.append('scan.attenuation_db must be a number or auto')
            else:
                if 0 <= val <= ATTENUATION_MAX_DB:
                    new['scan']['attenuation_db'] = val
                else:
                    errors.append(f'scan.attenuation_db must be between 0 and {ATTENUATION_MAX_DB}')

    ref = update.get('reference')
    if isinstance(ref, dict) and 'external' in ref:
        new['reference']['external'] = bool(ref['external'])

    loc = update.get('location')
    if isinstance(loc, dict):
        if 'name' in loc:
            new['location']['name'] = str(loc['name'] or '').strip() or 'RF Spectrum Monitor'
        for key, lim in (('lat', 90.0), ('lon', 180.0)):
            if key not in loc:
                continue
            if loc[key] in (None, ''):
                new['location'][key] = None
                continue
            try:
                val = float(loc[key])
            except (TypeError, ValueError):
                errors.append(f'location.{key} must be a number')
                continue
            if not -lim <= val <= lim:
                errors.append(f'location.{key} must be between -{lim} and {lim}')
                continue
            new['location'][key] = val

    alert = update.get('alert')
    if isinstance(alert, dict):
        if 'priority' in alert:
            pri = str(alert['priority'] or '').capitalize()
            if pri not in _PRIORITIES:
                errors.append(f'alert.priority must be one of {", ".join(_PRIORITIES)}')
            else:
                new['alert']['priority'] = pri
        if 'assign_to' in alert:
            new['alert']['assign_to'] = str(alert['assign_to'] or '').strip()

    if 'cfar' in update:
        import cfar_core   # imports this module; loaded lazily to avoid the cycle
        block, errs = cfar_core.validate_settings(update['cfar'], new.get('cfar'))
        errors.extend(errs)
        if not errs:
            new['cfar'] = block

    if 'ignore_ranges_mhz' in update:
        ranges, bad = [], False
        for item in update['ignore_ranges_mhz'] or []:
            try:
                lo, hi = float(item[0]), float(item[1])
            except (TypeError, ValueError, IndexError, KeyError):
                bad = True
                continue
            if lo > hi:
                lo, hi = hi, lo
            ranges.append([lo, hi])
        if bad:
            errors.append('ignore_ranges_mhz must be a list of [low, high] pairs in MHz')
        else:
            new['ignore_ranges_mhz'] = ranges

    return new, errors


# ------------------------------------------------------------------ the client

class AnalyzerError(Exception):
    pass


class SpectrumAnalyzerClient:
    def __init__(self, host, username, password, verify_tls=False, timeout=30,
                 reference_external=False):
        self.base = f'https://{host}'
        self.reference = 'External' if reference_external else 'Internal'
        self.host = host
        self.verify = verify_tls
        self.timeout = timeout
        token = base64.b64encode(f'{username}:{password}'.encode()).decode()
        self.session = requests.Session()
        self.session.headers.update({'Content-Type': 'application/json',
                                     'Authorization': f'BasicSED {token}'})
        self.limits = None  # (center_hz, span_hz) once the unit has reported them
        self.attenuation = None  # default input attenuation (dB) for every sweep; None = auto
        self.last_settings = None  # desiredSettings echoed by the last getTrace

    def _check(self, resp, what):
        if resp.status_code == 401:
            raise AnalyzerError(f'{what}: login rejected by the analyzer (check username/password)')
        if not resp.ok:
            try:
                msg = resp.json().get('userMessage') or resp.text[:200]
            except ValueError:
                msg = resp.text[:200]
            raise AnalyzerError(f'{what}: HTTP {resp.status_code} {msg}')
        try:
            return resp.json()
        except ValueError as e:
            raise AnalyzerError(f'{what}: response was not JSON') from e

    def status(self):
        try:
            resp = self.session.get(f'{self.base}/api/decimator/getStatus/',
                                    verify=self.verify, timeout=self.timeout)
        except requests.RequestException as e:
            raise AnalyzerError(f'getStatus: cannot reach {self.host}: {e}') from e
        return self._check(resp, 'getStatus')

    def _trace_body(self, points, averages, center_hz=None, span_hz=None, detector='Normal'):
        full_center, full_span = self.limits or (FALLBACK_CENTER_HZ, FALLBACK_SPAN_HZ)
        center = full_center if center_hz is None else float(center_hz)
        span = full_span if span_hz is None else float(span_hz)
        rbw_mhz = span / points / 1e6
        marker = lambda i: {
            'id': str(i), 'frequency': 0, 'frequencyRef': 0, 'power': 0, 'powerRef': 0,
            'tableBandPower': 0, 'tableFrequency': 0, 'tablePower': 0, 'traceId': 'ActiveTrace',
            'type': 'Off', 'visible': 'Hide', 'markerFunction': '', 'markerRefFunction': '',
            'frequencyAdjust': '', 'frequencyRefAdjust': '', 'lowestValueLocated': False}
        return {
            'desiredSettings': {
                'hardware': {
                    'attenuation': int(self.attenuation or 0), 'autoAttenuation': self.attenuation is None,
                    'centerFrequency': {'freq': center / 1e6, 'units': 'MHz'},
                    'crossPolMode': 'Off', 'crossPolPeakMarkerMode': 'Peak Lock', 'crossPolSwitchPort': 2,
                    'dataFormat': 'Log Domain', 'detectorMode': detector, 'fftLength': 0, 'fftOverlap': 0.5,
                    'fftWindow': 'Blackman-Harris', 'holdMode': 'Normal', 'hardwareControl': '',
                    'numAverages': int(averages), 'optimization': 'Speed',
                    'rbw': {'freq': rbw_mhz, 'units': 'MHz'}, 'referenceSelect': self.reference,
                    'span': {'freq': span / 1e6, 'units': 'MHz'}, 'spectralInversion': 'Off',
                    'switchPort': 1, 'vbw': {'freq': rbw_mhz * 1.25, 'units': 'MHz'},
                    'vbwMode': 'Averages'},
                'client': {
                    'autoYaxis': True, 'captureMode': 'Single',
                    'cardId': {'ipAddress': self.host, 'port': 9784}, 'colorScheme': 'Normal',
                    'connectionTimeout': self.timeout, 'dbPerDiv': 10, 'overviewMode': 'Off',
                    'ratio': int(points), 'rbwMode': 'Auto', 'referenceLevel': -20,
                    'sessionName': 'rf-spectrum-demo', 'virtualKeyboardMode': 'Off'},
                'readOnly': {
                    'maxCenterFrequency': {'freq': 6729999950, 'units': 'Hz'},
                    'maxDecimatorSpan': {'freq': 6725e6, 'units': 'Hz'},
                    'maxSpan': {'freq': 6725e6, 'units': 'Hz'},
                    'minCenterFrequency': {'freq': 5000050, 'units': 'Hz'},
                    'minSpan': {'freq': 100, 'units': 'Hz'}, 'switchCount': 1,
                    'portNames': [{'index': 1, 'name': ''}]}},
            'markers': [marker(i) for i in range(1, 11)],
            'overviewBars': [{'id': i, 'name': 'Full Span' if i == 0 else '',
                              'desiredSettings': {}, 'trace': {}} for i in range(9)],
        }

    @staticmethod
    def _hz(obj):
        mult = {'Hz': 1, 'kHz': 1e3, 'KHz': 1e3, 'MHz': 1e6, 'GHz': 1e9}
        return float(obj['freq']) * mult.get(obj.get('units', 'Hz'), 1)

    def full_range_hz(self):
        """(low, high) Hz the unit can tune, from its own reported limits once known."""
        center, span = self.limits or (FALLBACK_CENTER_HZ, FALLBACK_SPAN_HZ)
        return center - span / 2, center + span / 2

    def sweep(self, points, averages, center_hz=None, span_hz=None, detector='Normal', overrides=None):
        """One sweep -- full span unless ``center_hz``/``span_hz`` narrow it.

        Every getTrace carries its own complete settings, so narrow (equipment
        test) and full-span (monitoring) sweeps interleave freely from this one
        process. Returns (start_hz, delta_hz, np.ndarray dBm).
        """
        body = self._trace_body(points, averages, center_hz, span_hz, detector)
        self._apply_overrides(body, overrides)
        try:
            resp = self.session.post(f'{self.base}/api/decimator/getTrace/', json=body,
                                     verify=self.verify, timeout=self.timeout)
        except requests.RequestException as e:
            raise AnalyzerError(f'getTrace: cannot reach {self.host}: {e}') from e
        data = self._check(resp, 'getTrace')
        try:
            tp = data['traces'][0]['tracePoints']
            start, delta = float(tp['startFreq']), float(tp['deltaFreq'])
            power = np.asarray(tp['power'], dtype=np.float32)
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise AnalyzerError(f'getTrace: unexpected response shape ({e})') from e
        if power.size < 2 or not np.all(np.isfinite(power)):
            raise AnalyzerError('getTrace: trace contained no usable points')

        ro = (data.get('desiredSettings') or {}).get('readOnly') or {}
        try:
            max_span = self._hz(ro['maxSpan'])
            max_center = self._hz(ro['maxCenterFrequency'])
            limits = (max_center - max_span / 2, max_span)
            if limits != self.limits:
                self.limits = limits
        except (KeyError, TypeError, ValueError):
            pass
        # What the unit says it used (e.g. the RBW it chose), for analysis tools.
        self.last_settings = data.get('desiredSettings')
        return start, delta, power

    @staticmethod
    def _apply_overrides(body, overrides):
        """overrides = {'hardware': {...}, 'client': {...}} merged into the
        desiredSettings (analysis_core.overrides builds it)."""
        for part in ('hardware', 'client'):
            body['desiredSettings'][part].update((overrides or {}).get(part) or {})

    def ace(self, points, averages, center_hz, span_hz, optional, overrides=None):
        """The unit's Automatic Carrier Extraction over one span -> its JSON
        ({'carriers': [...]} with measured centre/span/peak and band power)."""
        body = self._trace_body(points, averages, center_hz, span_hz)
        self._apply_overrides(body, overrides)
        body['optional'] = optional
        try:
            resp = self.session.post(f'{self.base}/api/decimator/ace/', json=body,
                                     verify=self.verify, timeout=self.timeout)
        except requests.RequestException as e:
            raise AnalyzerError(f'ace: cannot reach {self.host}: {e}') from e
        data = self._check(resp, 'ace')
        if not isinstance(data, dict) or not isinstance(data.get('carriers'), list):
            raise AnalyzerError('ace: unexpected response shape')
        return data

    def demod(self, body):
        """One signal-analyzer run (demod_core.to_api body) -> the unit's JSON.

        Takes ~4.5 s, during which the unit can't sweep -- callers interleave."""
        try:
            resp = self.session.post(f'{self.base}/api/demod/getAnalysis/', json=body,
                                     verify=self.verify, timeout=self.timeout)
        except requests.RequestException as e:
            raise AnalyzerError(f'getAnalysis: cannot reach {self.host}: {e}') from e
        return self._check(resp, 'getAnalysis')

    # The unit's own network settings. Same undocumented API as the rest, taken
    # from the GUI bundle's Network panel: getConfig returns the whole config
    # ('network' = {hostname, interface[1], staticRoutes[10], restartRequired});
    # setNetwork takes {hostname, interface, staticRoutes} back and answers with
    # the new network block, restartRequired true when it only applies after a
    # resetHardware (a GET answering plain text, not JSON).

    def get_network(self):
        try:
            resp = self.session.get(f'{self.base}/api/config/getConfig/',
                                    verify=self.verify, timeout=self.timeout)
        except requests.RequestException as e:
            raise AnalyzerError(f'getConfig: cannot reach {self.host}: {e}') from e
        net = self._check(resp, 'getConfig').get('network')
        if not isinstance(net, dict) or not net.get('interface'):
            raise AnalyzerError('getConfig: the analyzer reported no network interface')
        return net

    def set_network(self, network):
        try:
            resp = self.session.post(f'{self.base}/api/config/setNetwork/', json=network,
                                     verify=self.verify, timeout=self.timeout)
        except requests.RequestException as e:
            raise AnalyzerError(f'setNetwork: cannot reach {self.host}: {e}') from e
        return self._check(resp, 'setNetwork')

    def restart_hardware(self):
        try:
            resp = self.session.get(f'{self.base}/api/config/resetHardware/',
                                    headers={'Accept': 'text/plain'},
                                    verify=self.verify, timeout=self.timeout)
        except requests.RequestException as e:
            raise AnalyzerError(f'resetHardware: cannot reach {self.host}: {e}') from e
        if resp.status_code == 401:
            raise AnalyzerError('resetHardware: login rejected by the analyzer')
        if not resp.ok:
            raise AnalyzerError(f'resetHardware: HTTP {resp.status_code} {resp.text[:200]}')


def validate_ipv4_network(address, netmask, gateway):
    """(address, netmask, gateway) as clean strings, or raise ValueError with a
    message for the form. Gateway '' / 0.0.0.0 = none; otherwise it must sit on
    the address's own subnet, or the unit would be unreachable off-subnet."""
    import ipaddress
    try:
        addr = ipaddress.IPv4Address(str(address).strip())
    except ValueError:
        raise ValueError(f'"{address}" is not an IPv4 address')
    try:
        net = ipaddress.IPv4Network(f'{addr}/{str(netmask).strip()}', strict=False)
    except ValueError:
        raise ValueError(f'"{netmask}" is not a valid netmask')
    if net.prefixlen == 0 or net.prefixlen > 30:
        raise ValueError('Netmask must be between /1 and /30')
    if addr in (net.network_address, net.broadcast_address):
        raise ValueError(f'{addr} is the network or broadcast address of {net}')
    if addr.is_loopback or addr.is_multicast or addr.is_unspecified:
        raise ValueError(f'{addr} cannot be assigned to the analyzer')
    gw = str(gateway or '').strip() or '0.0.0.0'
    try:
        gw_addr = ipaddress.IPv4Address(gw)
    except ValueError:
        raise ValueError(f'"{gateway}" is not an IPv4 address')
    if not gw_addr.is_unspecified and gw_addr not in net:
        raise ValueError(f'Gateway {gw_addr} is not on the {net} subnet')
    if gw_addr == addr:
        raise ValueError('Gateway cannot be the analyzer\'s own address')
    return str(addr), str(net.netmask), str(gw_addr)


# ------------------------------------------------------------- the detector

def grid_of(start_hz, delta_hz, n):
    # Rounded so float noise in the unit's own arithmetic never reads as a new grid.
    return {'start_hz': round(float(start_hz), 1), 'delta_hz': round(float(delta_hz), 3), 'n': int(n)}


class BaselineLearner:
    """Collects ``target`` sweeps on one frequency grid, then summarises each bin.

    A grid change mid-collection (the unit adopting its own span limits after the
    first sweep, or a settings change) restarts the collection: statistics over
    two different grids would describe neither.
    """

    def __init__(self, target, scan_settings):
        self.target = int(target)
        self.scan = dict(scan_settings)
        self.grid = None
        self.rows = []

    @property
    def count(self):
        return len(self.rows)

    def add(self, start_hz, delta_hz, power):
        grid = grid_of(start_hz, delta_hz, power.size)
        if grid != self.grid:
            self.grid = grid
            self.rows = []
        self.rows.append(np.asarray(power, dtype=np.float32))
        return self.count >= self.target

    def finish(self, percentile):
        data = np.vstack(self.rows)
        median = np.median(data, axis=0)
        mad = np.median(np.abs(data - median), axis=0)
        return {
            'version': 1,
            'created_at': utc_now_iso(),
            'grid': self.grid,
            'scan': self.scan,
            'sweeps': int(data.shape[0]),
            'median': median.round(2).tolist(),
            # MAD scaled to a normal sigma; robust to the bursts that inflate a stdev.
            'sigma': (1.4826 * mad).round(2).tolist(),
            'p_hi': np.percentile(data, percentile, axis=0).round(2).tolist(),
            'percentile': float(percentile),
            'noise_floor_dbm': round(float(np.median(median)), 2),
        }


class _Track:
    __slots__ = ('id', 'lo', 'hi', 'peak_bin', 'peak_dbm', 'last_peak_dbm', 'max_excess_db',
                 'first_seen', 'last_hit', 'streak_start', 'lost_since', 'hits', 'confirmed',
                 'confirmed_at', 'alert_suppressed', 'max_width', 'positions')

    def __init__(self, tid, cluster, now, window):
        self.id = tid
        self.lo, self.hi = cluster['lo'], cluster['hi']
        self.peak_bin, self.peak_dbm = cluster['peak_bin'], cluster['peak_dbm']
        self.last_peak_dbm = cluster['peak_dbm']
        self.max_excess_db = cluster['excess_db']
        self.first_seen = now
        self.last_hit = now
        self.streak_start = None
        self.lost_since = None
        self.hits = deque(maxlen=window)
        self.confirmed = False
        self.confirmed_at = None
        self.alert_suppressed = False
        self.max_width = cluster['hi'] - cluster['lo'] + 1
        self.positions = {cluster['peak_bin']}

    def absorb(self, other, window):
        """Fold another track into this one (they turned out to be one signal)."""
        self.lo, self.hi = min(self.lo, other.lo), max(self.hi, other.hi)
        if other.peak_dbm > self.peak_dbm:
            self.peak_bin, self.peak_dbm = other.peak_bin, other.peak_dbm
        if other.last_hit > self.last_hit:
            self.last_peak_dbm = other.last_peak_dbm
        self.max_excess_db = max(self.max_excess_db, other.max_excess_db)
        self.first_seen = min(self.first_seen, other.first_seen)
        self.last_hit = max(self.last_hit, other.last_hit)
        # Both deques end at the same (latest) sweep, so align them from the right.
        a, b = list(self.hits), list(other.hits)
        n = max(len(a), len(b))
        a, b = [False] * (n - len(a)) + a, [False] * (n - len(b)) + b
        self.hits = deque([x or y for x, y in zip(a, b)], maxlen=window)
        starts = [t for t in (self.streak_start, other.streak_start) if t is not None]
        self.streak_start = min(starts) if starts else None
        self.lost_since = None
        if other.confirmed and not self.confirmed:
            self.confirmed, self.confirmed_at = True, other.confirmed_at
            self.alert_suppressed = other.alert_suppressed
        self.max_width = max(self.max_width, other.max_width)
        self.positions |= other.positions

    @property
    def hopping(self):
        # Hits spread across a band several times wider than any single burst.
        return len(self.positions) >= 3 and (self.hi - self.lo + 1) >= 3 * max(self.max_width, 1)


class AnomalyDetector:
    """Per-bin threshold from the baseline, then persistence rules on top.

    A bin is "hot" when it exceeds ``max(median + k_sigma*sigma, p_hi) + margin_db``:
    p_hi (the 99th percentile seen while learning) already contains each bin's
    normal bursts, so a frequency that was busy during learning has to get louder
    than its own worst-normal before it counts. Hot bins are grouped into signals
    and tracked across sweeps. A signal is only *registered* once it has been hot
    in at least ``min_hit_ratio`` of the last ``window_sweeps`` sweeps,
    continuously, for ``min_duration_s``. A single spike, or a signal that
    flickers below that ratio, never registers.
    """

    def __init__(self, baseline, detection, ignore_ranges_mhz=()):
        self.baseline = baseline
        self.grid = baseline['grid']
        self.p = dict(detection)
        self.median = np.asarray(baseline['median'], dtype=np.float32)
        self.sigma = np.maximum(np.asarray(baseline['sigma'], dtype=np.float32), 1.0)
        self.p_hi = np.asarray(baseline['p_hi'], dtype=np.float32)
        self.noise_floor = float(baseline.get('noise_floor_dbm', np.median(self.median)))
        self.threshold = (np.maximum(self.median + self.p['k_sigma'] * self.sigma, self.p_hi)
                          + self.p['margin_db']).astype(np.float32)
        n = self.grid['n']
        self._freqs = self.grid['start_hz'] + np.arange(n) * self.grid['delta_hz']
        self.base_ignore = self._mask(ignore_ranges_mhz)
        self.ignore = self.base_ignore
        self.extra_ignore = []
        self.require = None      # optional mask a hot bin must also be in (CFAR confirm)
        self.tracks = []
        self.recent_alerts = []  # (center_hz, half_width_hz, time) for the re-alert cooldown
        self._next_id = 1

    def _mask(self, ranges_mhz):
        mask = np.zeros(self._freqs.size, dtype=bool)
        for lo, hi in ranges_mhz or ():
            mask |= (self._freqs >= lo * 1e6) & (self._freqs <= hi * 1e6)
        return mask

    def set_extra_ignore(self, ranges_mhz):
        """Bands to ignore on top of the configured ones -- an equipment test's
        transmitter is a known, deliberate signal and must never raise an
        unauthorized-signal incident. Candidates already forming inside a newly
        ignored band are dropped; registered ones clear normally."""
        ranges = [list(r) for r in ranges_mhz or ()]
        if ranges == self.extra_ignore:
            return
        self.extra_ignore = ranges
        extra = self._mask(ranges)
        self.ignore = self.base_ignore | extra
        self.tracks = [t for t in self.tracks if t.confirmed or not extra[t.lo:t.hi + 1].any()]

    def freq_hz(self, b):
        return self.grid['start_hz'] + b * self.grid['delta_hz']

    def matches_grid(self, start_hz, delta_hz, n):
        return grid_of(start_hz, delta_hz, n) == self.grid

    def _clusters(self, power):
        hot = (power > self.threshold) & ~self.ignore
        if self.require is not None and self.require.shape == hot.shape:
            hot &= self.require
        idx = np.flatnonzero(hot)
        if idx.size == 0:
            return []
        gap = int(self.p['merge_gap_bins'])
        breaks = np.flatnonzero(np.diff(idx) > gap + 1)
        starts = np.concatenate(([0], breaks + 1))
        ends = np.concatenate((breaks, [idx.size - 1]))
        out = []
        for s, e in zip(starts, ends):
            lo, hi = int(idx[s]), int(idx[e])
            if hi - lo + 1 < int(self.p['min_width_bins']):
                continue
            seg = power[lo:hi + 1]
            pk = lo + int(np.argmax(seg))
            out.append({'lo': lo, 'hi': hi, 'peak_bin': pk, 'peak_dbm': float(power[pk]),
                        'excess_db': float(np.max(seg - self.median[lo:hi + 1]))})
        return out

    def _track_tol_bins(self):
        merge_hz = float(self.p.get('track_merge_mhz', 0.0)) * 1e6
        return max(int(self.p['merge_gap_bins']) + 1, int(math.ceil(merge_hz / self.grid['delta_hz'])))

    def _merge_tracks(self, tol, window):
        """Tracks that have grown to within ``tol`` of each other are one signal.
        The older (or the registered) one survives, so an incident already
        raised is not raised again under a new id."""
        self.tracks.sort(key=lambda t: t.lo)
        out = []
        for t in self.tracks:
            if out and t.lo - out[-1].hi <= tol:
                keep, drop = out[-1], t
                if (drop.confirmed and not keep.confirmed) or \
                        (drop.confirmed == keep.confirmed and drop.id < keep.id):
                    keep, drop = drop, keep
                keep.absorb(drop, window)
                out[-1] = keep
            else:
                out.append(t)
        self.tracks = out

    def evaluate(self, power, now):
        """Feed one sweep. Returns (events, clusters); events are confirm/clear dicts."""
        power = np.asarray(power, dtype=np.float32)
        p = self.p
        window = int(p['window_sweeps'])
        need = math.ceil(float(p['min_hit_ratio']) * window)
        tol = self._track_tol_bins()
        grace = float(p.get('dropout_grace_s', 0.0))
        self._merge_tracks(tol, window)
        clusters = self._clusters(power)

        matched = {}
        for c in clusters:
            best, best_overlap = None, -1
            for t in self.tracks:
                overlap = min(t.hi + tol, c['hi']) - max(t.lo - tol, c['lo'])
                if overlap >= 0 and overlap > best_overlap:
                    best, best_overlap = t, overlap
            if best is None:
                best = _Track(self._next_id, c, now, window)
                self._next_id += 1
                self.tracks.append(best)
            matched.setdefault(best.id, []).append(c)

        events = []
        for t in list(self.tracks):
            cs = matched.get(t.id)
            t.hits.append(bool(cs))
            if cs:
                t.last_hit = now
                t.lo = min([t.lo] + [c['lo'] for c in cs])
                t.hi = max([t.hi] + [c['hi'] for c in cs])
                top = max(cs, key=lambda c: c['peak_dbm'])
                t.last_peak_dbm = top['peak_dbm']
                if top['peak_dbm'] > t.peak_dbm:
                    t.peak_bin, t.peak_dbm = top['peak_bin'], top['peak_dbm']
                t.max_excess_db = max(t.max_excess_db, max(c['excess_db'] for c in cs))
                t.max_width = max([t.max_width] + [c['hi'] - c['lo'] + 1 for c in cs])
                if len(t.positions) < 64:
                    t.positions.update(c['peak_bin'] for c in cs)

            consistent = len(t.hits) >= window and sum(t.hits) >= need
            if consistent:
                if t.streak_start is None:
                    t.streak_start = now
                t.lost_since = None
            elif t.streak_start is not None:
                # Brief dips (a hopper's off-air sweep or two) pause, not reset.
                if t.lost_since is None:
                    t.lost_since = now
                if now - t.lost_since > grace:
                    t.streak_start = None
                    t.lost_since = None

            if not t.confirmed:
                if consistent and t.streak_start is not None \
                        and now - t.streak_start >= float(p['min_duration_s']):
                    t.confirmed = True
                    t.confirmed_at = now
                    t.alert_suppressed = self._in_cooldown(t, now)
                    if not t.alert_suppressed:
                        c_hz, hw = self._span_hz(t)
                        self.recent_alerts.append((c_hz, hw, now))
                    events.append({'type': 'confirmed', 'track': self.describe(t, now)})
                elif not any(t.hits) and len(t.hits) >= window:
                    self.tracks.remove(t)  # a candidate that faded before it registered
            elif now - t.last_hit >= float(p['clear_after_s']):
                events.append({'type': 'cleared', 'track': self.describe(t, now)})
                self.tracks.remove(t)

        cutoff = now - float(p['realert_cooldown_s'])
        self.recent_alerts = [r for r in self.recent_alerts if r[2] >= cutoff]
        return events, clusters

    def _span_hz(self, t):
        lo, hi = self.freq_hz(t.lo), self.freq_hz(t.hi)
        return (lo + hi) / 2, max((hi - lo) / 2, self.grid['delta_hz'])

    def _in_cooldown(self, t, now):
        c_hz, hw = self._span_hz(t)
        for rc, rhw, _ in self.recent_alerts:
            if abs(rc - c_hz) <= rhw + hw:
                return True
        return False

    def describe(self, t, now):
        d = self.grid['delta_hz']
        lo_hz, hi_hz = self.freq_hz(t.lo), self.freq_hz(t.hi)
        base_at_peak = float(self.median[t.peak_bin])
        window = int(self.p['window_sweeps'])
        hits = sum(t.hits)
        kind = 'new_signal' if base_at_peak < self.noise_floor + 6.0 else 'power_increase'
        return {
            'id': t.id,
            'kind': kind,
            'confirmed': t.confirmed,
            'low_mhz': round((lo_hz - d / 2) / 1e6, 4),
            'high_mhz': round((hi_hz + d / 2) / 1e6, 4),
            'center_mhz': round((lo_hz + hi_hz) / 2 / 1e6, 4),
            'peak_mhz': round(self.freq_hz(t.peak_bin) / 1e6, 4),
            'bandwidth_mhz': round((t.hi - t.lo + 1) * d / 1e6, 4),
            'peak_dbm': round(t.peak_dbm, 1),
            'last_peak_dbm': round(t.last_peak_dbm, 1),
            'baseline_dbm': round(base_at_peak, 1),
            'threshold_dbm': round(float(self.threshold[t.peak_bin]), 1),
            'excess_db': round(t.max_excess_db, 1),
            'first_seen': datetime.fromtimestamp(t.first_seen, timezone.utc).isoformat(),
            'last_seen': datetime.fromtimestamp(t.last_hit, timezone.utc).isoformat(),
            'confirmed_at': (datetime.fromtimestamp(t.confirmed_at, timezone.utc).isoformat()
                             if t.confirmed_at else None),
            'consistent_for_s': round(now - t.streak_start, 1) if t.streak_start else 0.0,
            'required_s': float(self.p['min_duration_s']),
            'hits': hits,
            'window': window,
            'hits_needed': math.ceil(float(self.p['min_hit_ratio']) * window),
            'alert_suppressed': t.alert_suppressed,
            'hopping': t.hopping,
            'in_grace': t.lost_since is not None,
        }

    def snapshot(self, now):
        return [self.describe(t, now) for t in self.tracks]


def downsample_max(values, target=DISPLAY_POINTS):
    """Max-pool to at most ``target`` points: a narrow carrier must survive the
    zoom-out a plot needs, which an average or a stride would erase."""
    v = np.asarray(values, dtype=np.float32)
    factor = max(1, math.ceil(v.size / target))
    pad = (-v.size) % factor
    if pad:
        v = np.concatenate((v, np.full(pad, -np.inf, dtype=np.float32)))
    return v.reshape(-1, factor).max(axis=1), factor
