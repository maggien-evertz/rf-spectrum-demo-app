"""RF Spectrum Monitor -- standalone web server.

One process serves the web pages and a small JSON API, and starts
spectrum_monitor.py as a child: the one process that drives the 7881SA.
Everything is kept in ..\\data as JSON files (the same contract the monitor
already uses), so stopping and starting loses nothing.

    START.bat                    (portable Python, opens the browser)
    python server.py [--port N] [--no-browser]

No login: anyone who can reach the port can use it. Bind address and port can
be set with RF_DEMO_HOST / RF_DEMO_PORT, or --host / --port.
"""
import argparse
import atexit
import logging
import os
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(APP_DIR)
DATA_DIR = os.environ.get('SPECTRUM_DIR') or os.path.join(ROOT_DIR, 'data')
DEFAULTS_DIR = os.path.join(ROOT_DIR, 'defaults')
os.makedirs(DATA_DIR, exist_ok=True)


def _computer_id():
    """Stable id of this Windows install (MachineGuid); the host name elsewhere."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Cryptography', 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return 'guid:' + str(winreg.QueryValueEx(k, 'MachineGuid')[0])
    except (ImportError, OSError):
        import platform
        return 'host:' + platform.node()


def _fresh_start_if_moved():
    """The folder copied to another computer starts like a fresh install: the
    data\\ it brought (incidents, events, baseline, recordings, test results,
    settings) is moved aside to data_archive\\<old computer>-<time>\\ -- not
    deleted -- and the shipped defaults are used. data\\computer.json records
    which computer the data belongs to; data without it (from before this
    check existed) is adopted by the computer that first runs this version."""
    import json
    import platform
    import re
    import shutil
    marker = os.path.join(DATA_DIR, 'computer.json')
    me = {'id': _computer_id(), 'name': platform.node()}
    try:
        with open(marker, encoding='utf-8') as f:
            prev = json.load(f)
    except (OSError, ValueError):
        prev = None
    entries = [n for n in os.listdir(DATA_DIR) if n != 'computer.json']
    if isinstance(prev, dict) and prev.get('id') != me['id'] and entries:
        old = re.sub(r'[^A-Za-z0-9_-]+', '_', str(prev.get('name') or 'other-computer'))
        dest = os.path.join(ROOT_DIR, 'data_archive', f'{old}-{datetime.now():%Y%m%d-%H%M%S}')
        os.makedirs(dest, exist_ok=True)
        for n in entries:
            shutil.move(os.path.join(DATA_DIR, n), os.path.join(dest, n))
        print(f'This folder was copied from another computer ({prev.get("name") or "unknown"}): '
              f'starting fresh. Its data was moved to {dest}', flush=True)
    if prev != me:
        with open(marker, 'w', encoding='utf-8') as f:
            json.dump(me, f, indent=2)


_fresh_start_if_moved()
# First run (or after deleting data\ to reset): start from the shipped settings
# and presets rather than empty ones.
for _name in ('spectrum.json', 'rftest_profiles.json'):
    _src, _dst = os.path.join(DEFAULTS_DIR, _name), os.path.join(DATA_DIR, _name)
    if os.path.isfile(_src) and not os.path.exists(_dst):
        import shutil
        shutil.copyfile(_src, _dst)
# The core modules resolve every file path from SPECTRUM_DIR at import time,
# and the monitor child inherits it, so both sides agree on the same folder.
os.environ['SPECTRUM_DIR'] = DATA_DIR

from flask import Flask, Response, jsonify, request, send_from_directory  # noqa: E402

import analysis_core  # noqa: E402
import blindscan_core  # noqa: E402
import demod_core  # noqa: E402
import recording_core  # noqa: E402
import rftest_core  # noqa: E402
import spectrum_core  # noqa: E402
import waterfall_core  # noqa: E402

WEB_DIR = os.path.join(APP_DIR, 'web')
INCIDENTS_PATH = os.path.join(DATA_DIR, 'incidents.json')
INCIDENT_LIMIT = 1000

logging.basicConfig(level=logging.INFO, format='%(asctime)s [server] %(message)s',
                    datefmt='%Y-%m-%dT%H:%M:%S')
logger = logging.getLogger('rf-demo')
logging.getLogger('waitress').setLevel(logging.WARNING)

app = Flask(__name__, static_folder=None)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

_lock = threading.Lock()


def _who():
    """Shown wherever the eVISR version showed a username (focus/analyzer
    'set by', test 'requested by'): there is no login here, so the address."""
    addr = request.remote_addr or ''
    return 'this PC' if addr in ('127.0.0.1', '::1') else addr


def _body():
    return request.get_json(silent=True) or {}


# ------------------------------------------------------------------ shared

_json_cache = {}


def _cached_json(path):
    """A monitor-written file, re-parsed only when it changes (pages poll it
    several times a second). Callers must not mutate the result."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    cached = _json_cache.get(path)
    if cached and cached[0] == key:
        return cached[1]
    doc = spectrum_core.read_json(path)
    if isinstance(doc, dict):
        _json_cache[path] = (key, doc)
    return doc


def _monitor_online(cfg, state):
    if not isinstance(state, dict) or state.get('status') in (None, 'stopped'):
        return False
    # The monitor rewrites its state every sweep (or every backoff, at most
    # 30 s apart while the analyzer is unreachable).
    age = time.time() - float(state.get('updated_epoch') or 0)
    return age < max(45.0, float(cfg['scan']['interval_s']) * 5)


def _token_ok(cfg):
    token = request.headers.get('X-Spectrum-Token', '')
    return bool(token) and secrets.compare_digest(token, cfg['monitor_token'])


# ------------------------------------------------------------ spectrum monitor

@app.get('/api/spectrum/status')
def spectrum_status():
    cfg = spectrum_core.load_config()
    state = _cached_json(spectrum_core.STATE_PATH)
    out = {'success': True, 'monitor_online': _monitor_online(cfg, state),
           'config': spectrum_core.public_config(cfg)}
    since = request.args.get('since')
    if since and isinstance(state, dict) and str(state.get('updated_epoch')) == since:
        out['unchanged'] = True
    else:
        out['state'] = state
    # Chart lines (spectrum_lines.json) only when the page's copy is out of date.
    lines = _cached_json(spectrum_core.LINES_PATH) or {}
    send = {}
    for part, arg in (('base', 'base_rev'), ('cfar', 'cfar_rev')):
        doc = lines.get(part)
        if isinstance(doc, dict) and str(doc.get('rev')) != request.args.get(arg):
            send[part] = doc
    if send:
        out['lines'] = send
    return jsonify(out)


@app.post('/api/spectrum/config')
def spectrum_update_config():
    cfg = spectrum_core.load_config()
    new_cfg, errors = spectrum_core.apply_config_update(cfg, _body())
    if errors:
        return jsonify({'success': False, 'message': '; '.join(errors)}), 400
    new_cfg['server_url'] = cfg['server_url']   # this process's own address, never the browser's
    try:
        spectrum_core.save_config(new_cfg)
    except OSError as e:
        return jsonify({'success': False, 'message': f'Failed to write spectrum.json: {e}'}), 500
    return jsonify({'success': True, 'config': spectrum_core.public_config(new_cfg)})


@app.post('/api/spectrum/baseline')
def spectrum_request_baseline():
    # The monitor relearns when this stamp is newer than its baseline.
    cfg = spectrum_core.load_config()
    cfg['baseline_requested_at'] = spectrum_core.utc_now_iso()
    try:
        spectrum_core.save_config(cfg)
    except OSError as e:
        return jsonify({'success': False, 'message': f'Failed to write spectrum.json: {e}'}), 500
    logger.info(f'baseline relearn requested by {_who()}')
    return jsonify({'success': True, 'requested_at': cfg['baseline_requested_at']})


# The analyzer's OWN IP address: read it from the unit, push a change with the
# unit's setNetwork (+ resetHardware when it asks for one), then point `host`
# at the new address so the monitor follows it.

def _analyzer_client(cfg):
    return spectrum_core.SpectrumAnalyzerClient(
        cfg['host'], cfg['username'], cfg['password'],
        verify_tls=cfg.get('verify_tls', False), timeout=15)


def _network_view(net):
    iface = net['interface'][0]
    return {'hostname': net.get('hostname', ''),
            'network_type': iface.get('network_type', ''),
            'address': iface.get('address', ''),
            'netmask': iface.get('netmask', ''),
            'gateway': iface.get('gateway', ''),
            'restart_required': bool(net.get('restartRequired'))}


@app.post('/api/settings/reset')
def settings_reset():
    """Settings page "Reset All to Defaults": spectrum.json back to the defaults (keeping
    the analyzer connection) and the equipment-test defaults back to built-in."""
    with _lock:
        try:
            cfg = spectrum_core.reset_config(spectrum_core.load_config())
            spectrum_core.save_config(cfg)
            doc, errors = rftest_core.validate_user_defaults({})
            if not errors:
                spectrum_core.write_json_atomic(rftest_core.USER_DEFAULTS_PATH, doc)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to save: {e}'}), 500
    logger.info(f'all settings reset to defaults by {_who()}')
    return jsonify({'success': True, 'config': spectrum_core.public_config(cfg)})


@app.post('/api/spectrum/history/clear')
def spectrum_clear_history():
    """Empties the RF Spectrum page's event log (the monitor holds it in memory)."""
    try:
        spectrum_core.write_json_atomic(spectrum_core.HISTORY_CLEAR_PATH, {
            'id': secrets.token_hex(8), 'requested_at': spectrum_core.utc_now_iso(), 'requested_by': _who()})
    except OSError as e:
        return jsonify({'success': False, 'message': f'Failed to save: {e}'}), 500
    logger.info(f'event log clear requested by {_who()}')
    return jsonify({'success': True})


@app.get('/api/spectrum/network')
def spectrum_get_network():
    cfg = spectrum_core.load_config()
    try:
        net = _analyzer_client(cfg).get_network()
    except spectrum_core.AnalyzerError as e:
        return jsonify({'success': False, 'message': str(e)}), 502
    return jsonify({'success': True, 'host': cfg['host'], 'network': _network_view(net)})


@app.post('/api/spectrum/network')
def spectrum_set_network():
    body = _body()
    try:
        address, netmask, gateway = spectrum_core.validate_ipv4_network(
            body.get('address'), body.get('netmask'), body.get('gateway'))
    except ValueError as e:
        return jsonify({'success': False, 'message': str(e)}), 400

    cfg = spectrum_core.load_config()
    old_host = cfg['host']
    client = _analyzer_client(cfg)
    try:
        net = client.get_network()
    except spectrum_core.AnalyzerError as e:
        return jsonify({'success': False, 'message': str(e)}), 502
    iface = net['interface'][0]
    if (iface.get('network_type') == 'STATIC_IP' and iface.get('address') == address
            and iface.get('netmask') == netmask and iface.get('gateway') == gateway):
        return jsonify({'success': True, 'unchanged': True, 'host': old_host,
                        'network': _network_view(net)})

    # Everything else (IPv6, MTU, hostname, static routes) goes back as read,
    # exactly as the unit's own Network panel does.
    new_net = {
        'hostname': net.get('hostname', ''),
        'interface': [{**iface, 'network_type': 'STATIC_IP',
                       'address': address, 'netmask': netmask, 'gateway': gateway}],
        'staticRoutes': net.get('staticRoutes', []),
    }
    logger.warning(f'{_who()} changing analyzer {old_host} to {address}/{netmask} gw {gateway}')
    try:
        result = client.set_network(new_net)
    except spectrum_core.AnalyzerError as e:
        return jsonify({'success': False, 'message': str(e)}), 502

    restarted = False
    note = ''
    if isinstance(result, dict) and result.get('restartRequired'):
        try:
            client.restart_hardware()
        except spectrum_core.AnalyzerError as e:
            # The reboot can cut the connection before the reply arrives.
            logger.warning(f'resetHardware on {old_host}: {e}')
            note = 'The analyzer did not confirm the restart; it may already be rebooting.'
        restarted = True

    cfg['host'] = address
    try:
        spectrum_core.save_config(cfg)
    except OSError as e:
        return jsonify({'success': False, 'message':
                        f'The analyzer is moving to {address}, but spectrum.json could not be '
                        f'updated ({e}). Set the analyzer address to {address} in Settings.'}), 500
    return jsonify({'success': True, 'host': address, 'old_host': old_host,
                    'restarted': restarted, 'note': note,
                    'config': spectrum_core.public_config(cfg)})


# ------------------------------------------------------------------ incidents

def _incident_text(track):
    freq = f'{track["center_mhz"]:.3f} MHz'
    if track.get('hopping'):
        reason = f'Frequency-hopping RF signal across {track["low_mhz"]:.1f}-{track["high_mhz"]:.1f} MHz'
    elif track.get('kind') == 'new_signal':
        reason = f'Unauthorized RF signal at {freq}'
    else:
        reason = f'RF anomaly at {freq} (+{track["excess_db"]:.0f} dB over baseline)'
    first = (track.get('first_seen') or '')[:19].replace('T', ' ')
    confirmed = (track.get('confirmed_at') or '')[:19].replace('T', ' ')
    description = (
        f'Frequency: {track["center_mhz"]:.3f} MHz (peak at {track["peak_mhz"]:.3f} MHz), '
        f'occupying {track["low_mhz"]:.3f}-{track["high_mhz"]:.3f} MHz '
        f'(~{track["bandwidth_mhz"]:.2f} MHz wide).\n'
        + ('Behaviour: frequency-hopping -- lands on a different channel from sweep to sweep '
           'across this band.\n' if track.get('hopping') else '') +
        f'Level: {track["peak_dbm"]:.1f} dBm peak, baseline {track["baseline_dbm"]:.1f} dBm '
        f'(+{track["excess_db"]:.1f} dB; alarm threshold {track["threshold_dbm"]:.1f} dBm).\n'
        f'First detected: {first} UTC. Registered: {confirmed} UTC, after being present in '
        f'{track["hits"]}/{track["window"]} sweeps for {track["consistent_for_s"]:.0f} s.'
    )
    return reason, description


def _load_incidents():
    data = spectrum_core.read_json(INCIDENTS_PATH, default=None)
    return data if isinstance(data, dict) and isinstance(data.get('incidents'), list) else {'incidents': []}


@app.post('/api/spectrum/alert')
def spectrum_create_alert():
    """Called by spectrum_monitor.py only (X-Spectrum-Token, no browser)."""
    cfg = spectrum_core.load_config()
    if not _token_ok(cfg):
        return jsonify({'success': False, 'message': 'Invalid monitor token'}), 403
    data = _body()
    track = data.get('track')
    required = ('center_mhz', 'peak_mhz', 'low_mhz', 'high_mhz', 'bandwidth_mhz', 'peak_dbm',
                'baseline_dbm', 'threshold_dbm', 'excess_db', 'hits', 'window', 'consistent_for_s')
    try:
        for key in required:
            float(track[key])
    except (TypeError, KeyError, ValueError):
        return jsonify({'success': False, 'message': 'Malformed track'}), 400

    reason, description = _incident_text(track)
    loc = cfg['location']
    with _lock:
        store = _load_incidents()
        items = store['incidents']
        new_id = max([i.get('id', 0) for i in items] + [0]) + 1
        incident = {
            'id': new_id,
            'title': reason,
            'description': description,
            'severity': cfg['alert']['priority'].lower(),
            'status': 'active',
            # The clock starts when the signal was first seen, not when the
            # persistence rules finally let it register.
            'timestamp': track.get('first_seen') or spectrum_core.utc_now_iso(),
            'location': loc.get('name') or 'RF Spectrum Monitor',
            'analyzer_host': data.get('analyzer_host') or cfg['host'],
            'track': {k: track.get(k) for k in required + ('kind', 'hopping', 'first_seen', 'confirmed_at')},
            'acknowledged_at': '', 'acknowledged_by': '',
            'closed_at': '', 'closed_by': '',
        }
        items.append(incident)
        store['incidents'] = items[-INCIDENT_LIMIT:]
        spectrum_core.write_json_atomic(INCIDENTS_PATH, store)
    logger.info(f'incident #{new_id}: {reason}')
    return jsonify({'success': True, 'alert': incident}), 201


@app.get('/api/incidents')
def list_incidents():
    items = sorted(_load_incidents()['incidents'], key=lambda i: i.get('id', 0), reverse=True)
    return jsonify({'success': True, 'incidents': items})


@app.post('/api/incidents/<int:incident_id>')
def update_incident(incident_id):
    """{status} and/or {severity}."""
    body = _body()
    status, severity = body.get('status'), body.get('severity')
    if status is None and severity is None:
        return jsonify({'success': False, 'message': 'nothing to change (status or severity)'}), 400
    if status is not None and status not in ('active', 'acknowledged', 'closed'):
        return jsonify({'success': False, 'message': 'status must be active, acknowledged or closed'}), 400
    severities = [p.lower() for p in spectrum_core._PRIORITIES]
    if severity is not None:
        severity = str(severity).lower()
        if severity not in severities:
            return jsonify({'success': False, 'message': f'severity must be one of {", ".join(severities)}'}), 400
    with _lock:
        store = _load_incidents()
        item = next((i for i in store['incidents'] if i.get('id') == incident_id), None)
        if item is None:
            return jsonify({'success': False, 'message': 'Incident not found'}), 404
        now, who = spectrum_core.utc_now_iso(), _who()
        if severity is not None and severity != item.get('severity'):
            item['severity'] = severity
            item['severity_changed_at'], item['severity_changed_by'] = now, who
        if status is not None:
            item['status'] = status
            if status == 'acknowledged':
                item['acknowledged_at'], item['acknowledged_by'] = now, who
            elif status == 'closed':
                item['closed_at'], item['closed_by'] = now, who
            else:
                item['acknowledged_at'] = item['acknowledged_by'] = item['closed_at'] = item['closed_by'] = ''
        spectrum_core.write_json_atomic(INCIDENTS_PATH, store)
    return jsonify({'success': True, 'incident': item})


@app.delete('/api/incidents')
def clear_incidents():
    """Removes closed incidents (all of them with ?all=1) -- a clean slate before a demo."""
    everything = request.args.get('all') == '1'
    with _lock:
        store = _load_incidents()
        before = len(store['incidents'])
        store['incidents'] = [] if everything else [i for i in store['incidents'] if i.get('status') != 'closed']
        spectrum_core.write_json_atomic(INCIDENTS_PATH, store)
    return jsonify({'success': True, 'removed': before - len(store['incidents'])})


# ------------------------------------------------------------- equipment test
# The test runs inside spectrum_monitor.py; these routes write its command
# file, read its live state, keep presets, and store the results it posts.

def _rftest_live():
    live = spectrum_core.read_json(rftest_core.LIVE_PATH)
    return live if isinstance(live, dict) else {}


def _rftest_running(live):
    # A start the monitor hasn't picked up yet counts as running: the command
    # file holds one command, so a second start would silently replace it.
    cmd = spectrum_core.read_json(rftest_core.COMMAND_PATH)
    if isinstance(cmd, dict) and cmd.get('action') == 'start' and cmd.get('id') != live.get('last_command_id'):
        age = time.time() - (spectrum_core.parse_iso(cmd.get('requested_at')) or 0)
        if age <= rftest_core.COMMAND_MAX_AGE_S:
            return {'mode': cmd.get('mode'), 'requested_by': cmd.get('requested_by'), 'phase': 'starting'}
    test = live.get('test') or {}
    if test.get('phase') not in rftest_core.ACTIVE_PHASES:
        return None
    if time.time() - float(live.get('updated_epoch') or 0) > 30:
        return None
    return test


def _load_profiles():
    data = spectrum_core.read_json(rftest_core.PROFILES_PATH, default=None)
    return data if isinstance(data, dict) and isinstance(data.get('profiles'), list) else {'profiles': []}


def _load_index():
    data = spectrum_core.read_json(rftest_core.RESULTS_INDEX_PATH, default=None)
    return data if isinstance(data, dict) and isinstance(data.get('results'), list) else {'results': []}


@app.get('/api/rftest/status')
def rftest_status():
    cfg = spectrum_core.load_config()
    test_defaults, locate_defaults = rftest_core.effective_defaults(
        _cached_json(rftest_core.USER_DEFAULTS_PATH))
    state = spectrum_core.read_json(spectrum_core.STATE_PATH)
    live = _rftest_live()
    return jsonify({
        'success': True,
        'monitor_online': _monitor_online(cfg, state),
        'analyzer_error': (state or {}).get('error') if (state or {}).get('status') == 'error' else None,
        'test': live.get('test'),
        'rejected': live.get('rejected'),
        'running': _rftest_running(live) is not None,
        'pending_results': live.get('pending_results', 0),
        'limits': {
            'min_mhz': rftest_core.ANALYZER_MIN_MHZ,
            'max_mhz': rftest_core.ANALYZER_MAX_MHZ,
            'max_safe_input_dbm': rftest_core.MAX_SAFE_INPUT_DBM,
            'max_operating_input_dbm': rftest_core.MAX_OPERATING_INPUT_DBM,
            'accurate_input_dbm': list(rftest_core.ACCURATE_INPUT_DBM),
        },
        'reference': cfg['reference'],
        'defaults': test_defaults,
        'locate_defaults': locate_defaults,
    })


@app.get('/api/rftest/defaults')
def rftest_get_defaults():
    """Settings page: the effective defaults, the built-in ones, and which keys it may edit."""
    test, loc = rftest_core.effective_defaults(spectrum_core.read_json(rftest_core.USER_DEFAULTS_PATH))
    return jsonify({'success': True, 'defaults': test, 'locate_defaults': loc,
                    'builtin': {'test': rftest_core.TEST_DEFAULTS, 'locate': rftest_core.LOCATE_DEFAULTS},
                    'editable': {'test': list(rftest_core.USER_TEST_KEYS),
                                 'locate': list(rftest_core.USER_LOCATE_KEYS)}})


@app.post('/api/rftest/defaults')
def rftest_set_defaults():
    """{test: {...}, locate: {...}} replaces the site's saved defaults; {} resets them."""
    doc, errors = rftest_core.validate_user_defaults(_body())
    if errors:
        return jsonify({'success': False, 'message': '; '.join(errors)}), 400
    with _lock:
        try:
            spectrum_core.write_json_atomic(rftest_core.USER_DEFAULTS_PATH, doc)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to save defaults: {e}'}), 500
    logger.info(f'equipment test defaults changed by {_who()}')
    return rftest_get_defaults()


@app.post('/api/rftest/validate')
def rftest_validate():
    params, errors, warnings = rftest_core.validate_test_params(_body().get('params'))
    return jsonify({'success': True, 'params': params, 'errors': errors, 'warnings': warnings,
                    'span_khz': (round(rftest_core.test_span_hz(params) / 1e3, 3)
                                 if not errors and params.get('frequency_mhz') else None),
                    'tolerance_hz': (round(rftest_core.tolerance_hz(params), 1)
                                     if not errors and params.get('frequency_mhz') else None)})


@app.post('/api/rftest/start')
def rftest_start():
    data = _body()
    mode = data.get('mode') or 'test'
    if mode not in ('test', 'locate'):
        return jsonify({'success': False, 'message': 'mode must be test or locate'}), 400
    validate = rftest_core.validate_locate_params if mode == 'locate' else rftest_core.validate_test_params
    params, errors, warnings = validate(data.get('params'))
    if errors:
        return jsonify({'success': False, 'message': '; '.join(errors), 'errors': errors}), 400

    cfg = spectrum_core.load_config()
    if not _monitor_online(cfg, spectrum_core.read_json(spectrum_core.STATE_PATH)):
        return jsonify({'success': False, 'message': 'The spectrum monitor is not running, so the '
                        'analyzer cannot be driven. Restart the app with START.bat.'}), 503

    profile = None
    if data.get('profile_id'):
        match = next((p for p in _load_profiles()['profiles'] if p.get('id') == data['profile_id']), None)
        if match:
            profile = {'id': match['id'], 'name': match['name']}

    with _lock:
        running = _rftest_running(_rftest_live())
        if running:
            return jsonify({'success': False, 'message': 'A test is already running '
                            f'({running.get("mode")} started by {running.get("requested_by") or "someone"}). '
                            'Wait for it or cancel it first.'}), 409
        test_id = rftest_core.new_result_id()
        cmd = {'id': secrets.token_hex(8), 'action': 'start', 'mode': mode, 'test_id': test_id,
               'params': params, 'equipment': rftest_core.validate_equipment(data.get('equipment')),
               'profile': profile, 'requested_by': _who(), 'requested_at': spectrum_core.utc_now_iso()}
        try:
            spectrum_core.write_json_atomic(rftest_core.COMMAND_PATH, cmd)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to write the test command: {e}'}), 500
    logger.info(f'equipment {mode} {test_id} requested by {cmd["requested_by"]}')
    return jsonify({'success': True, 'test_id': test_id, 'warnings': warnings}), 202


@app.post('/api/rftest/cancel')
def rftest_cancel():
    cmd = {'id': secrets.token_hex(8), 'action': 'cancel', 'test_id': _body().get('test_id'),
           'requested_by': _who(), 'requested_at': spectrum_core.utc_now_iso()}
    with _lock:
        try:
            spectrum_core.write_json_atomic(rftest_core.COMMAND_PATH, cmd)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to write the test command: {e}'}), 500
    return jsonify({'success': True})


@app.get('/api/rftest/profiles')
def rftest_list_profiles():
    profiles = sorted(_load_profiles()['profiles'], key=lambda p: p.get('name', '').lower())
    return jsonify({'success': True, 'profiles': profiles})


@app.post('/api/rftest/profiles')
def rftest_save_profile():
    """Create, or update when the body carries an existing id."""
    data = _body()
    profile, errors = rftest_core.validate_profile(data)
    if errors:
        return jsonify({'success': False, 'message': '; '.join(errors)}), 400
    now, who = spectrum_core.utc_now_iso(), _who()
    with _lock:
        store = _load_profiles()
        profiles = store['profiles']
        pid = data.get('id')
        existing = next((p for p in profiles if pid and p.get('id') == pid), None)
        if pid and not existing:
            return jsonify({'success': False, 'message': 'Preset not found'}), 404
        if any(p['name'].lower() == profile['name'].lower() and p.get('id') != pid for p in profiles):
            return jsonify({'success': False, 'message': f'A preset named "{profile["name"]}" already exists'}), 409
        if existing:
            existing.update(profile, updated_at=now, updated_by=who)
            saved = existing
        else:
            saved = dict(profile, id=rftest_core.new_profile_id(), created_at=now, updated_at=now,
                         created_by=who, updated_by=who)
            profiles.append(saved)
        try:
            spectrum_core.write_json_atomic(rftest_core.PROFILES_PATH, store)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to save presets: {e}'}), 500
    return jsonify({'success': True, 'profile': saved}), (200 if existing else 201)


@app.delete('/api/rftest/profiles/<profile_id>')
def rftest_delete_profile(profile_id):
    with _lock:
        store = _load_profiles()
        keep = [p for p in store['profiles'] if p.get('id') != profile_id]
        if len(keep) == len(store['profiles']):
            return jsonify({'success': False, 'message': 'Preset not found'}), 404
        store['profiles'] = keep
        try:
            spectrum_core.write_json_atomic(rftest_core.PROFILES_PATH, store)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to save presets: {e}'}), 500
    return jsonify({'success': True})


@app.get('/api/rftest/results')
def rftest_list_results():
    results = sorted(_load_index()['results'], key=lambda r: r.get('started_at') or '', reverse=True)
    return jsonify({'success': True, 'results': results})


@app.get('/api/rftest/results/<result_id>')
def rftest_get_result(result_id):
    if not rftest_core.RESULT_ID_RE.match(result_id or ''):
        return jsonify({'success': False, 'message': 'Invalid result id'}), 400
    doc = spectrum_core.read_json(rftest_core.result_path(result_id))
    if not isinstance(doc, dict):
        return jsonify({'success': False, 'message': 'Result not found'}), 404
    return jsonify({'success': True, 'result': doc})


@app.delete('/api/rftest/results/<result_id>')
def rftest_delete_result(result_id):
    if not rftest_core.RESULT_ID_RE.match(result_id or ''):
        return jsonify({'success': False, 'message': 'Invalid result id'}), 400
    with _lock:
        index = _load_index()
        keep = [r for r in index['results'] if r.get('id') != result_id]
        if len(keep) == len(index['results']):
            return jsonify({'success': False, 'message': 'Result not found'}), 404
        index['results'] = keep
        try:
            # Index first: a crash in between leaves an orphan file, never a
            # history row pointing at nothing.
            spectrum_core.write_json_atomic(rftest_core.RESULTS_INDEX_PATH, index)
            os.remove(rftest_core.result_path(result_id))
        except FileNotFoundError:
            pass
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to delete: {e}'}), 500
    return jsonify({'success': True})


@app.post('/api/rftest/result')
def rftest_store_result():
    """Called by spectrum_monitor.py only (X-Spectrum-Token)."""
    cfg = spectrum_core.load_config()
    if not _token_ok(cfg):
        return jsonify({'success': False, 'message': 'Invalid monitor token'}), 403
    result = _body().get('result')
    if not isinstance(result, dict) or not rftest_core.RESULT_ID_RE.match(str(result.get('id') or '')) \
            or result.get('verdict') not in ('pass', 'fail') or not isinstance(result.get('checks'), list):
        return jsonify({'success': False, 'message': 'Malformed result'}), 400
    with _lock:
        try:
            os.makedirs(rftest_core.RESULTS_DIR, exist_ok=True)
            # Document first, then index.
            spectrum_core.write_json_atomic(rftest_core.result_path(result['id']), result)
            index = _load_index()
            index['results'] = [r for r in index['results'] if r.get('id') != result['id']]
            index['results'].append(rftest_core.index_entry(result))
            spectrum_core.write_json_atomic(rftest_core.RESULTS_INDEX_PATH, index)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to store result: {e}'}), 500
    logger.info(f'equipment test stored {result["id"]} {result.get("summary", "")}')
    return jsonify({'success': True, 'id': result['id']}), 201


# ------------------------------------------------------------------ waterfall

@app.get('/api/spectrum/waterfall')
def spectrum_waterfall():
    stream = request.args.get('stream', 'full')
    if stream not in ('full', 'focus'):
        return jsonify({'success': False, 'message': 'stream must be full or focus'}), 400
    try:
        since = int(request.args['since']) if request.args.get('since') not in (None, '') else None
    except ValueError:
        return jsonify({'success': False, 'message': 'since must be an integer'}), 400
    if stream == 'full':
        doc = waterfall_core.merge_tail(_cached_json(waterfall_core.FULL_PATH),
                                        _cached_json(waterfall_core.FULL_TAIL_PATH))
    else:
        doc = _cached_json(waterfall_core.FOCUS_PATH)
    rows, reset = waterfall_core.rows_since(doc, since)
    state = _cached_json(spectrum_core.STATE_PATH) or {}
    return jsonify({
        'success': True, 'stream': stream, 'rows': rows, 'reset': reset,
        'latest_seq': rows[-1]['seq'] if rows else since,
        'max_rows': waterfall_core.FULL_ROWS if stream == 'full' else waterfall_core.FOCUS_ROWS,
        'quant': {'offset_dbm': waterfall_core.QUANT_OFFSET_DBM, 'step_db': waterfall_core.QUANT_STEP_DB},
        'focus': waterfall_core.public_focus(waterfall_core.read_focus_request()),
        'focus_state': state.get('focus'),
        'equipment_test': state.get('equipment_test'),
        'scan_interval_s': spectrum_core.load_config()['scan']['interval_s'],
        'focus_interval_s': waterfall_core.FOCUS_INTERVAL_S,
    })


@app.post('/api/spectrum/focus')
def spectrum_set_focus():
    """{low_mhz, high_mhz} sets the focus span; {keepalive: true} renews it."""
    data = _body()
    now = time.time()
    with _lock:
        if data.get('keepalive'):
            req = spectrum_core.read_json(waterfall_core.FOCUS_REQUEST_PATH)
            if not isinstance(req, dict) or not req.get('center_hz') or \
                    float(req.get('expires_epoch') or 0) < now:
                return jsonify({'success': True, 'focus': None})
        else:
            got, errors = waterfall_core.validate_focus(data)
            if errors:
                return jsonify({'success': False, 'message': '; '.join(errors)}), 400
            req = {'center_hz': got[0], 'span_hz': got[1], 'requested_by': _who(),
                   'requested_at': spectrum_core.utc_now_iso()}
        req['expires_epoch'] = now + waterfall_core.FOCUS_TTL_S
        try:
            spectrum_core.write_json_atomic(waterfall_core.FOCUS_REQUEST_PATH, req)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to write the focus request: {e}'}), 500
    return jsonify({'success': True, 'focus': waterfall_core.public_focus(req)})


@app.delete('/api/spectrum/focus')
def spectrum_clear_focus():
    with _lock:
        try:
            os.remove(waterfall_core.FOCUS_REQUEST_PATH)
        except FileNotFoundError:
            pass
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to clear the focus: {e}'}), 500
    return jsonify({'success': True})


# ------------------------------------------------------------ signal analyzer

def _demod_capabilities(state):
    return state.get('capabilities') or demod_core.DEFAULT_CAPABILITIES


@app.get('/api/spectrum/demod')
def spectrum_demod():
    try:
        since = int(request.args['since']) if request.args.get('since') not in (None, '') else None
    except ValueError:
        return jsonify({'success': False, 'message': 'since must be an integer'}), 400
    state = _cached_json(demod_core.STATE_PATH) or {}
    latest = state.get('latest')
    if latest and since is not None and latest.get('seq') == since:
        latest = {k: v for k, v in latest.items() if k != 'iq'}
    spec_state = _cached_json(spectrum_core.STATE_PATH) or {}
    return jsonify({
        'success': True,
        'request': demod_core.public_request(demod_core.read_request()),
        'available': state.get('available', True),
        'capabilities': _demod_capabilities(state),
        'defaults': demod_core.DEFAULT_SETTINGS,
        'roll_offs': list(demod_core.ROLL_OFFS),
        'result_settings': state.get('settings'),
        'error': state.get('error'),
        'analysis_ms': state.get('analysis_ms'),
        'latest': latest,
        'series': state.get('series') or [],
        'updated_epoch': state.get('updated_epoch'),
        'equipment_test': spec_state.get('equipment_test'),
    })


@app.post('/api/spectrum/demod')
def spectrum_set_demod():
    """{settings: {...}} starts/changes the analysis; {keepalive: true} renews it."""
    data = _body()
    now = time.time()
    with _lock:
        if data.get('keepalive'):
            req = demod_core.read_request(now)
            if req is None:
                return jsonify({'success': True, 'request': None})
        else:
            state = spectrum_core.read_json(demod_core.STATE_PATH) or {}
            settings, errors = demod_core.validate_settings(data.get('settings'), _demod_capabilities(state))
            if errors:
                return jsonify({'success': False, 'message': '; '.join(errors)}), 400
            req = {'settings': settings, 'requested_by': _who(), 'requested_at': spectrum_core.utc_now_iso()}
        req['expires_epoch'] = now + demod_core.TTL_S
        try:
            spectrum_core.write_json_atomic(demod_core.REQUEST_PATH, req)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to write the analyzer request: {e}'}), 500
    return jsonify({'success': True, 'request': demod_core.public_request(req)})


@app.delete('/api/spectrum/demod')
def spectrum_clear_demod():
    with _lock:
        try:
            os.remove(demod_core.REQUEST_PATH)
        except FileNotFoundError:
            pass
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to stop the analyzer: {e}'}), 500
    return jsonify({'success': True})


# ------------------------------------------------------------ analysis tools

@app.post('/api/analysis/job')
def analysis_start_job():
    """{kind: measure|ace|mask_learn, params} -> the monitor runs it between sweeps."""
    data = _body()
    job, errors = analysis_core.validate_job(data)
    if errors:
        return jsonify({'success': False, 'message': '; '.join(errors)}), 400
    doc = {'id': analysis_core.new_id('job'), 'kind': job['kind'], 'params': data.get('params') or {},
           'requested_by': _who(), 'requested_at': spectrum_core.utc_now_iso()}
    with _lock:
        try:
            spectrum_core.write_json_atomic(analysis_core.JOB_PATH, doc)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to write the request: {e}'}), 500
    return jsonify({'success': True, 'id': doc['id']}), 202


@app.get('/api/analysis/job/<job_id>')
def analysis_job_result(job_id):
    res = _cached_json(analysis_core.JOB_RESULT_PATH) or {}
    if res.get('id') != job_id:
        pending = (_cached_json(analysis_core.JOB_PATH) or {}).get('id') == job_id
        if not pending:
            return jsonify({'success': False, 'message': 'Superseded by a newer measurement'}), 410
        return jsonify({'success': True, 'status': 'queued'})
    return jsonify({'success': True, 'status': res.get('status'), 'error': res.get('error'),
                    'result': res.get('result'), 'finished_at': res.get('finished_at')})


@app.get('/api/analysis/lab')
def analysis_lab_get():
    req = analysis_core.read_lab_request()
    state = _cached_json(analysis_core.LAB_STATE_PATH) or {}
    spec_state = _cached_json(spectrum_core.STATE_PATH) or {}
    return jsonify({'success': True, 'request': req, 'state': state if req else None,
                    'equipment_test': spec_state.get('equipment_test'),
                    'recording': (_cached_json(recording_core.LIVE_PATH) or {}).get('active'),
                    'limits': {'detectors': list(analysis_core.DETECTORS),
                               'optimizations': list(analysis_core.OPTIMIZATIONS),
                               'max_attenuation_db': analysis_core.MAX_ATTENUATION_DB,
                               'max_averages': analysis_core.MAX_AVERAGES,
                               'rbw_min_khz': analysis_core.RBW_MIN_KHZ, 'rbw_max_khz': analysis_core.RBW_MAX_KHZ,
                               'points': list(analysis_core.POINTS_CHOICES)}})


@app.post('/api/analysis/lab')
def analysis_lab_set():
    """{params} starts/changes the A/B sweeps; {keepalive: true} renews them."""
    data = _body()
    now = time.time()
    with _lock:
        if data.get('keepalive'):
            req = analysis_core.read_lab_request(now)
            if req is None:
                return jsonify({'success': True, 'request': None})
        else:
            _, errors = analysis_core.validate_lab(data.get('params'))
            if errors:
                return jsonify({'success': False, 'message': '; '.join(errors)}), 400
            req = {'params': data['params'], 'requested_by': _who(), 'requested_at': spectrum_core.utc_now_iso()}
        req['expires_epoch'] = now + analysis_core.LAB_TTL_S
        try:
            spectrum_core.write_json_atomic(analysis_core.LAB_REQUEST_PATH, req)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to write the request: {e}'}), 500
    return jsonify({'success': True, 'request': req})


@app.delete('/api/analysis/lab')
def analysis_lab_stop():
    with _lock:
        try:
            os.remove(analysis_core.LAB_REQUEST_PATH)
        except FileNotFoundError:
            pass
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to stop: {e}'}), 500
    return jsonify({'success': True})


@app.get('/api/analysis/occupancy')
def analysis_occupancy():
    mode = request.args.get('mode', 'baseline')
    if mode not in ('baseline', 'absolute'):
        return jsonify({'success': False, 'message': 'mode must be baseline or absolute'}), 400
    view = analysis_core.occupancy_view(_cached_json(analysis_core.OCCUPANCY_PATH), mode=mode)
    if view and view.get('overall'):
        view['busiest'] = analysis_core.busiest_bands(view['overall'], view['grid'])
    return jsonify({'success': True, 'occupancy': view})


@app.get('/api/analysis/masks')
def analysis_masks_get():
    doc = _cached_json(analysis_core.MASKS_PATH) or {}
    state = _cached_json(analysis_core.MASKS_STATE_PATH) or {}
    return jsonify({'success': True, 'masks': doc.get('masks') or [], 'state': state.get('masks') or {},
                    'updated_epoch': state.get('updated_epoch')})


@app.post('/api/analysis/masks')
def analysis_masks_set():
    masks, errors = analysis_core.validate_masks(_body())
    if errors:
        return jsonify({'success': False, 'message': '; '.join(errors)}), 400
    with _lock:
        try:
            spectrum_core.write_json_atomic(analysis_core.MASKS_PATH, {'version': 1, 'masks': masks,
                                                                       'updated_at': spectrum_core.utc_now_iso()})
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to save: {e}'}), 500
    return jsonify({'success': True, 'masks': masks})


@app.get('/api/analysis/carriers')
def analysis_carriers_get():
    doc = _cached_json(analysis_core.CARRIERS_PATH) or {}
    state = _cached_json(analysis_core.CARRIERS_STATE_PATH) or {}
    demod_state = _cached_json(demod_core.STATE_PATH) or {}
    return jsonify({'success': True, 'carriers': doc.get('carriers') or [], 'state': state.get('carriers') or {},
                    'capabilities': _demod_capabilities(demod_state), 'defaults': demod_core.DEFAULT_SETTINGS,
                    'roll_offs': list(demod_core.ROLL_OFFS), 'available': demod_state.get('available', True)})


@app.post('/api/analysis/carriers')
def analysis_carriers_set():
    caps = _demod_capabilities(_cached_json(demod_core.STATE_PATH) or {})
    carriers, errors = analysis_core.validate_carriers(_body(), caps)
    if errors:
        return jsonify({'success': False, 'message': '; '.join(errors)}), 400
    with _lock:
        try:
            spectrum_core.write_json_atomic(analysis_core.CARRIERS_PATH, {'version': 1, 'carriers': carriers,
                                                                          'updated_at': spectrum_core.utc_now_iso()})
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to save: {e}'}), 500
    return jsonify({'success': True, 'carriers': carriers})


@app.get('/api/analysis/health')
def analysis_health():
    doc = _cached_json(analysis_core.HEALTH_PATH) or {}
    return jsonify({'success': True, 'health': doc.get('health'), 'error': doc.get('error'),
                    'updated_epoch': doc.get('updated_epoch')})


@app.get('/api/analysis/blindscan')
def analysis_blindscan_get():
    state = _cached_json(blindscan_core.STATE_PATH) or {}
    caps = _demod_capabilities(_cached_json(demod_core.STATE_PATH) or {})
    return jsonify({'success': True, 'state': state, 'defaults': blindscan_core.DEFAULT_PARAMS,
                    'capabilities': caps, 'monitor_online': spectrum_core.monitor_running()})


@app.post('/api/analysis/blindscan')
def analysis_blindscan_post():
    """{action: start, params} or {action: stop} -> the monitor runs it between sweeps."""
    data = _body()
    action = data.get('action')
    cmd = {'id': secrets.token_hex(8), 'action': action, 'requested_at': spectrum_core.utc_now_iso(),
           'requested_by': request.remote_addr or ''}
    if action == 'start':
        caps = _demod_capabilities(_cached_json(demod_core.STATE_PATH) or {})
        params, errors = blindscan_core.validate_params(data.get('params') or {}, caps)
        if errors:
            return jsonify({'success': False, 'message': '; '.join(errors)}), 400
        cmd.update(params=params, scan_id=blindscan_core.new_id())
    elif action != 'stop':
        return jsonify({'success': False, 'message': 'action must be start or stop'}), 400
    try:
        spectrum_core.write_json_atomic(blindscan_core.COMMAND_PATH, cmd)
    except OSError as e:
        return jsonify({'success': False, 'message': f'Failed to save: {e}'}), 500
    return jsonify({'success': True, 'scan_id': cmd.get('scan_id')})


@app.post('/api/spectrum/event')
def spectrum_create_event():
    """Mask breaches and carrier alarms from spectrum_monitor.py (X-Spectrum-Token)."""
    cfg = spectrum_core.load_config()
    if not _token_ok(cfg):
        return jsonify({'success': False, 'message': 'Invalid monitor token'}), 403
    data = _body()
    try:
        title = str(data['title'])[:200]
        description = str(data.get('description') or '')[:4000]
        lo, hi = float(data['low_mhz']), float(data['high_mhz'])
        kind = str(data.get('kind') or 'event')
    except (TypeError, KeyError, ValueError):
        return jsonify({'success': False, 'message': 'Malformed event'}), 400
    severity = str(data.get('severity') or 'medium').lower()
    if severity not in ('low', 'medium', 'high', 'critical'):
        severity = 'medium'
    extra = data.get('extra') if isinstance(data.get('extra'), dict) else {}
    with _lock:
        store = _load_incidents()
        items = store['incidents']
        new_id = max([i.get('id', 0) for i in items] + [0]) + 1
        incident = {
            'id': new_id, 'title': title, 'description': description, 'severity': severity, 'status': 'active',
            'timestamp': data.get('at') or spectrum_core.utc_now_iso(),
            'location': cfg['location'].get('name') or 'RF Spectrum Monitor',
            'analyzer_host': cfg['host'],
            # A mask breach is listed at its worst point, not the mask's centre.
            'track': {'kind': kind, 'low_mhz': lo, 'high_mhz': hi,
                      'center_mhz': extra.get('worst_mhz') if isinstance(extra.get('worst_mhz'), (int, float)) else (lo + hi) / 2,
                      'peak_dbm': extra.get('worst_dbm') if isinstance(extra.get('worst_dbm'), (int, float)) else None,
                      'bandwidth_mhz': hi - lo},
            'snapshot': extra.get('snapshot'), 'limit': extra.get('limit'),
            'source': {k: v for k, v in extra.items() if k not in ('snapshot', 'limit')},
            'acknowledged_at': '', 'acknowledged_by': '', 'closed_at': '', 'closed_by': '',
        }
        items.append(incident)
        store['incidents'] = items[-INCIDENT_LIMIT:]
        spectrum_core.write_json_atomic(INCIDENTS_PATH, store)
    logger.info(f'incident #{new_id}: {title}')
    return jsonify({'success': True, 'alert': incident}), 201


@app.get('/api/report')
def report():
    """Everything a shift report needs for [from, to] (ISO times; default: last 12 h)."""
    now = time.time()
    t_to = spectrum_core.parse_iso(request.args.get('to')) or now
    t_from = spectrum_core.parse_iso(request.args.get('from')) or (t_to - 12 * 3600)
    if t_from > t_to:
        t_from, t_to = t_to, t_from

    def within(iso):
        t = spectrum_core.parse_iso(iso)
        return t is not None and t_from <= t <= t_to
    incidents = [i for i in _load_incidents()['incidents'] if within(i.get('timestamp'))]
    tests = [r for r in _load_index()['results'] if within(r.get('started_at'))]
    recs = [r for r in recording_core.list_recordings() if t_from <= (r.get('started_epoch') or 0) <= t_to]
    state = _cached_json(spectrum_core.STATE_PATH) or {}
    events = [e for e in state.get('history') or [] if within(e.get('at'))]
    occ_doc = _cached_json(analysis_core.OCCUPANCY_PATH)
    occupancy = None
    if occ_doc and occ_doc.get('days'):
        import numpy as np
        d0 = datetime.fromtimestamp(t_from).strftime('%Y-%m-%d')
        d1 = datetime.fromtimestamp(t_to).strftime('%Y-%m-%d')
        tot, n = None, 0
        for day, e in occ_doc['days'].items():
            if d0 <= day <= d1 and e.get('n'):
                b = np.asarray(e.get('busy_abs') or e['busy'], dtype=np.float64)
                tot = b if tot is None else tot + b
                n += e['n']
        if tot is not None and n:
            occupancy = {'sweeps': n, 'busiest': analysis_core.busiest_bands((tot / n).tolist(), occ_doc['grid'],
                                                                              min_frac=0.3)}
    masks_state = (_cached_json(analysis_core.MASKS_STATE_PATH) or {}).get('masks') or {}
    masks = (_cached_json(analysis_core.MASKS_PATH) or {}).get('masks') or []
    carriers = (_cached_json(analysis_core.CARRIERS_PATH) or {}).get('carriers') or []
    car_state = (_cached_json(analysis_core.CARRIERS_STATE_PATH) or {}).get('carriers') or {}
    car_summary = []
    for c in carriers:
        hist = [p for p in (car_state.get(c['id']) or {}).get('history') or [] if t_from <= p['t'] <= t_to]
        snrs = [p['snr_db'] for p in hist if p.get('snr_db') is not None and p.get('lock')]
        car_summary.append({'name': c['name'], 'frequency_mhz': c['settings']['frequency_mhz'], 'checks': len(hist),
                            'ok': sum(1 for p in hist if p['status'] == 'ok'),
                            'snr_min': min(snrs) if snrs else None, 'snr_avg': (sum(snrs) / len(snrs)) if snrs else None})
    cfg = spectrum_core.load_config()
    return jsonify({
        'success': True, 'from': datetime.fromtimestamp(t_from, timezone.utc).isoformat(),
        'to': datetime.fromtimestamp(t_to, timezone.utc).isoformat(),
        'site': cfg['location'].get('name') or 'RF Spectrum Monitor', 'analyzer': cfg['host'],
        'incidents': incidents, 'tests': tests, 'recordings': recs, 'events': events,
        'occupancy': occupancy,
        'masks': [{'name': m['name'], 'low_mhz': m['low_mhz'], 'high_mhz': m['high_mhz'],
                   'status': (masks_state.get(m['id']) or {}).get('status'),
                   'last_breach_at': (masks_state.get(m['id']) or {}).get('last_breach_at')} for m in masks],
        'carriers': car_summary,
        'health': (_cached_json(analysis_core.HEALTH_PATH) or {}).get('health'),
        'monitor': {'status': state.get('status'), 'baseline': state.get('baseline')},
    })


# --------------------------------------------------------------- recordings

def _rec_live():
    return _cached_json(recording_core.LIVE_PATH) or {}


def _int_arg(name, default):
    raw = request.args.get(name)
    if raw in (None, ''):
        return default
    return int(raw)


def _rec_or_404(rec_id):
    meta = recording_core.load_meta(rec_id)
    if meta is None:
        return None, (jsonify({'success': False, 'message': 'Recording not found'}), 404)
    return meta, None


@app.get('/api/recordings')
def recordings_list():
    cfg = spectrum_core.load_config()
    live = _rec_live()
    return jsonify({
        'success': True,
        'recordings': recording_core.list_recordings(),
        'active': live.get('active'),
        'rejected': live.get('rejected'),
        'last': live.get('last'),
        'last_command_id': live.get('last_command_id'),
        'monitor_online': _monitor_online(cfg, _cached_json(spectrum_core.STATE_PATH)),
        'equipment_test': (_cached_json(spectrum_core.STATE_PATH) or {}).get('equipment_test'),
        'disk_free_bytes': recording_core.disk_free(),
        'limits': {'points': list(recording_core.POINTS_CHOICES), 'max_averages': recording_core.MAX_AVERAGES,
                   'min_interval_s': recording_core.MIN_INTERVAL_S, 'max_minutes': recording_core.MAX_MINUTES,
                   'share_interval_s': recording_core.SHARE_INTERVAL_S, 'max_bytes': recording_core.MAX_BYTES,
                   'min_span_mhz': waterfall_core.FOCUS_MIN_SPAN_MHZ,
                   'max_span_mhz': waterfall_core.FOCUS_MAX_SPAN_MHZ,
                   'min_mhz': waterfall_core.ANALYZER_MIN_MHZ, 'max_mhz': waterfall_core.ANALYZER_MAX_MHZ},
        'defaults': recording_core.DEFAULT_PARAMS,
    })


@app.post('/api/recordings/start')
def recordings_start():
    params, errors = recording_core.validate_params(_body())
    if errors:
        return jsonify({'success': False, 'message': '; '.join(errors)}), 400
    if (_rec_live() or {}).get('active'):
        return jsonify({'success': False, 'message': 'A recording is already running; stop it first'}), 409
    rec_id = recording_core.new_id()
    raw = {k: params[k] for k in ('low_mhz', 'high_mhz', 'points', 'averages', 'interval_s',
                                  'max_minutes', 'name', 'notes')}
    cmd = {'id': secrets.token_hex(8), 'action': 'start', 'rec_id': rec_id, 'params': raw,
           'requested_by': _who(), 'requested_at': spectrum_core.utc_now_iso()}
    with _lock:
        try:
            spectrum_core.write_json_atomic(recording_core.COMMAND_PATH, cmd)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to write the command: {e}'}), 500
    logger.info(f'recording {rec_id} requested: {params["low_mhz"]:g}-{params["high_mhz"]:g} MHz by {_who()}')
    return jsonify({'success': True, 'id': rec_id, 'command_id': cmd['id']}), 202


@app.post('/api/recordings/stop')
def recordings_stop():
    cmd = {'id': secrets.token_hex(8), 'action': 'stop', 'rec_id': _body().get('id'),
           'requested_by': _who(), 'requested_at': spectrum_core.utc_now_iso()}
    with _lock:
        try:
            spectrum_core.write_json_atomic(recording_core.COMMAND_PATH, cmd)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to write the command: {e}'}), 500
    return jsonify({'success': True, 'command_id': cmd['id']})


@app.get('/api/recordings/<rec_id>')
def recordings_get(rec_id):
    meta, err = _rec_or_404(rec_id)
    if err:
        return err
    return jsonify({'success': True, 'recording': recording_core.public_meta(meta)})


@app.post('/api/recordings/<rec_id>')
def recordings_update(rec_id):
    data = _body()
    with _lock:
        meta, err = _rec_or_404(rec_id)
        if err:
            return err
        if 'name' in data:
            name = str(data.get('name') or '').strip()[:recording_core.NAME_MAX]
            if not name:
                return jsonify({'success': False, 'message': 'The name cannot be empty'}), 400
            meta['name'] = name
        if 'notes' in data:
            meta['notes'] = str(data.get('notes') or '').strip()[:recording_core.NOTES_MAX]
        try:
            spectrum_core.write_json_atomic(recording_core.meta_path(rec_id), meta)
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to save: {e}'}), 500
    return jsonify({'success': True, 'recording': recording_core.public_meta(meta)})


@app.delete('/api/recordings/<rec_id>')
def recordings_delete(rec_id):
    with _lock:
        meta, err = _rec_or_404(rec_id)
        if err:
            return err
        if not meta.get('ended_at') or ((_rec_live().get('active') or {}).get('id') == rec_id):
            return jsonify({'success': False, 'message': 'Stop the recording before deleting it'}), 409
        try:
            # Data first: a crash in between leaves metadata showing 0 sweeps,
            # never a data file nobody lists.
            for path in (recording_core.data_path(rec_id), recording_core.meta_path(rec_id)):
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
        except OSError as e:
            return jsonify({'success': False, 'message': f'Failed to delete: {e}'}), 500
    logger.info(f'recording {rec_id} deleted by {_who()}')
    return jsonify({'success': True})


@app.get('/api/recordings/<rec_id>/times')
def recordings_times(rec_id):
    """Row timestamps (epoch s) from row `from` on: the player maps its
    playhead to rows with these, and polls with from=<count> while live."""
    meta, err = _rec_or_404(rec_id)
    if err:
        return err
    try:
        first = max(0, _int_arg('from', 0))
    except ValueError:
        return jsonify({'success': False, 'message': 'from must be an integer'}), 400
    times = recording_core.read_times(meta, first)
    return jsonify({'success': True, 'from': first, 'times': [round(float(t), 3) for t in times],
                    'total': first + len(times), 'active': not meta.get('ended_at')})


@app.get('/api/recordings/<rec_id>/rows')
def recordings_rows(rec_id):
    meta, err = _rec_or_404(rec_id)
    if err:
        return err
    try:
        first = max(0, _int_arg('from', 0))
        count = max(1, min(_int_arg('count', 200), recording_core.ROWS_MAX))
    except ValueError:
        return jsonify({'success': False, 'message': 'from and count must be integers'}), 400
    rows = recording_core.read_rows(meta, first, count)
    return jsonify({'success': True, 'from': first, 'rows': recording_core.wire_rows(meta, rows, first),
                    'total': recording_core.row_count(meta),
                    'quant': {'offset_dbm': waterfall_core.QUANT_OFFSET_DBM,
                              'step_db': waterfall_core.QUANT_STEP_DB}})


@app.get('/api/recordings/<rec_id>/overview')
def recordings_overview(rec_id):
    meta, err = _rec_or_404(rec_id)
    if err:
        return err
    try:
        bins = _int_arg('bins', 300)
    except ValueError:
        return jsonify({'success': False, 'message': 'bins must be an integer'}), 400
    return jsonify(dict(recording_core.overview(meta, bins), success=True,
                        quant={'offset_dbm': waterfall_core.QUANT_OFFSET_DBM,
                               'step_db': waterfall_core.QUANT_STEP_DB}))


@app.get('/api/recordings/<rec_id>/export.csv')
def recordings_csv(rec_id):
    meta, err = _rec_or_404(rec_id)
    if err:
        return err
    if not meta.get('n'):
        return jsonify({'success': False, 'message': 'This recording has no sweeps'}), 404
    safe = ''.join(ch if ch.isalnum() or ch in '-_.' else '_' for ch in meta.get('name') or rec_id)[:60]
    return Response(recording_core.csv_lines(meta), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{safe or rec_id}.csv"'})


# --------------------------------------------------------------- web pages

@app.errorhandler(404)
def _not_found(e):
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'message': 'Not found'}), 404
    return e


@app.get('/')
@app.get('/<path:path>')
def web(path=''):
    # Built assets by path; any other path is a page route, answered with the
    # single-page app so a refresh or a bookmark on /waterfall works.
    if path.startswith('api/'):
        return jsonify({'success': False, 'message': 'Not found'}), 404
    if path and os.path.isfile(os.path.join(WEB_DIR, path)):
        return send_from_directory(WEB_DIR, path)
    if not os.path.isfile(os.path.join(WEB_DIR, 'index.html')):
        return ('The web pages are missing (app\\web\\index.html). Rebuild them from '
                'source\\frontend with "npm run build".'), 500
    resp = send_from_directory(WEB_DIR, 'index.html')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


# ------------------------------------------------------------------ startup

_job = None


def _end_with_this_process(proc):
    """Put the monitor in a Windows job object that is killed when this
    process ends, so it can never outlive the server (e.g. the server ended
    from Task Manager) and keep the analyzer and the monitor lock."""
    global _job
    if os.name != 'nt':
        return
    try:
        import ctypes
        from ctypes import wintypes

        class _Basic(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                        ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                        ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                        ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD),
                        ('SchedulingClass', wintypes.DWORD)]

        class _Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ('ro', 'wo', 'oo', 'rb', 'wb', 'ob')]

        class _Ext(ctypes.Structure):
            _fields_ = [('BasicLimitInformation', _Basic), ('IoInfo', _Io),
                        ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                        ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]

        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), 'CreateJobObject')
        info = _Ext()
        info.BasicLimitInformation.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise OSError(ctypes.get_last_error(), 'SetInformationJobObject')
        if not k32.AssignProcessToJobObject(job, int(proc._handle)):
            raise OSError(ctypes.get_last_error(), 'AssignProcessToJobObject')
        _job = job   # kept open for this process's life; Windows closes it at exit
    except Exception as e:  # noqa: BLE001 -- only a safety net
        print(f'Spectrum monitor: could not tie it to this window ({e!r})')


def _start_monitor():
    """spectrum_monitor.py as a child sharing this console. Skipped when another
    monitor is already writing fresh state: two monitors on one analyzer each
    run at half speed."""
    try:
        # The monitor's lock, not the state file's age: after the window is
        # closed the state still looks fresh for a minute, and a quick restart
        # used to skip the monitor ("already running elsewhere").
        if spectrum_core.monitor_running():
            print('Spectrum monitor: already running elsewhere, not starting another')
            return None
    except Exception as e:  # noqa: BLE001 -- a check that fails must not stop startup
        print(f'Spectrum monitor: could not check for a running one ({e!r}); starting anyway')
    script = os.path.join(APP_DIR, 'spectrum_monitor.py')
    proc = subprocess.Popen([sys.executable, script], cwd=APP_DIR)
    _end_with_this_process(proc)

    def _stop():
        if proc.poll() is not None:
            return
        # Ctrl+C reaches the monitor too (same console) and it exits after its
        # current sweep; only force it if it doesn't.
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
    atexit.register(_stop)
    return proc


def _local_addresses():
    import socket
    addrs = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addrs.add(info[4][0])
    except OSError:
        pass
    return sorted(a for a in addrs if not a.startswith('127.'))


def main():
    parser = argparse.ArgumentParser(description='RF Spectrum Monitor (standalone)')
    parser.add_argument('--host', default=os.environ.get('RF_DEMO_HOST', '0.0.0.0'))
    parser.add_argument('--port', type=int, default=int(os.environ.get('RF_DEMO_PORT', '8090')))
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()

    # The monitor posts incidents and test results back to this process.
    cfg = spectrum_core.load_config()
    cfg['server_url'] = f'http://127.0.0.1:{args.port}'
    spectrum_core.save_config(cfg)

    local = f'http://localhost:{args.port}'
    print()
    print('  RF Spectrum Monitor')
    print(f'  Open:      {local}')
    if args.host == '0.0.0.0':
        for a in _local_addresses():
            print(f'  Network:   http://{a}:{args.port}')
    print(f'  Analyzer:  {cfg["host"]}   (change it in Settings)')
    print(f'  Data:      {DATA_DIR}')
    print('  Close this window (or press Ctrl+C) to stop.')
    print()

    _start_monitor()
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(local)).start()

    from waitress import serve
    serve(app, host=args.host, port=args.port, threads=16, channel_timeout=60)


if __name__ == '__main__':
    main()
