"""Blind scan for the 7881SA -- find every carrier in a band and demodulate it.

Pure logic; ``spectrum_monitor.py`` makes the analyzer calls one at a time,
interleaved with monitoring sweeps (each demodulator call holds the analyzer
~4.5 s, like the signal analyzer and Carrier watch).

  find        the band is split into analyzer spans of up to 200 MHz,
              overlapping by 70 MHz so a carrier up to ~60 MHz wide
              (45 Msym/s x 1.35) lies whole in at least one span. Each span:
              the unit's Automatic Carrier Extraction (ACE) for the carriers,
              plus one sweep for the page's plot. Carriers cut by a span edge
              are left to the neighbouring span; duplicates are merged.
  demodulate  each carrier in turn: symbol rate estimated from its ACE width
              (width / (1 + roll-off)), then tried as DVB-S2 (roll-off 20%)
              and DVB-S (35%), in the order chosen. Once locked, the unit's
              own symbol-rate and frequency error estimates are applied and
              the carrier analysed again (refine), which tightens the
              constellation.

"Locked" needs more than the unit's lock flag: it reports lock on plain
noise at ~4.4 dB SNR, so a lock counts only with SNR >= NOISE_SNR_DB and a
frequency error inside a quarter of the symbol rate. The page also measures
MER from the kept symbols.

Contract (files in SPECTRUM_DIR):
  blindscan_command.json   start/stop -- written by server.py
  blindscan_state.json     progress and results -- written by the monitor
"""
import math
import os
import secrets
import time

import demod_core as dm
import spectrum_core as sc
import waterfall_core as wf

COMMAND_PATH = os.path.join(sc.SPECTRUM_DIR, 'blindscan_command.json')
STATE_PATH = os.path.join(sc.SPECTRUM_DIR, 'blindscan_state.json')

CHUNK_MHZ = wf.FOCUS_MAX_SPAN_MHZ
OVERLAP_MHZ = 70.0
MAX_BAND_MHZ = 3000.0
MAX_CARRIERS = 40
NOISE_SNR_DB = 6.0
IQ_KEEP = 1024              # symbols kept per locked carrier (enough for MER / modulation)
EDGE_MARGIN_MHZ = 1.0
POINTS = 2001
STANDARDS = ('DVB-S2', 'DVB-S')
ROLL_OFF = {'DVB-S2': '20', 'DVB-S': '35'}

DEFAULT_PARAMS = {'low_mhz': 950.0, 'high_mhz': 2150.0, 'peak_excursion_db': 10.0, 'standards': list(STANDARDS),
                  'min_symbol_rate_msps': 1.0, 'refine': True, 'averages': 3}


def new_id():
    return f'scan-{time.strftime("%Y%m%d-%H%M%S")}-{secrets.token_hex(2)}'


def validate_params(raw, caps=None):
    """Page form -> (params, errors)."""
    caps = caps or dm.DEFAULT_CAPABILITIES
    raw = raw if isinstance(raw, dict) else {}
    p = dict(DEFAULT_PARAMS)
    errors = []

    def num(key, cast=float):
        if raw.get(key) in (None, ''):
            return p[key]
        try:
            v = cast(raw[key])
            if isinstance(v, float) and not math.isfinite(v):
                raise ValueError
            return v
        except (TypeError, ValueError):
            errors.append(f'{key} must be a number')
            return p[key]

    lo, hi = num('low_mhz'), num('high_mhz')
    if lo > hi:
        lo, hi = hi, lo
    f_lo = max(wf.ANALYZER_MIN_MHZ, float(caps.get('min_mhz') or 0))
    f_hi = min(wf.ANALYZER_MAX_MHZ, float(caps.get('max_mhz') or wf.ANALYZER_MAX_MHZ))
    if lo < f_lo or hi > f_hi:
        errors.append(f'The band must lie within {f_lo:g}-{f_hi:g} MHz')
    if not 2.0 <= hi - lo <= MAX_BAND_MHZ:
        errors.append(f'The band must be 2 to {MAX_BAND_MHZ:g} MHz wide')
    p['low_mhz'], p['high_mhz'] = lo, hi
    p['peak_excursion_db'] = num('peak_excursion_db')
    if not 3 <= p['peak_excursion_db'] <= 40:
        errors.append('Peak excursion must be 3-40 dB')
    max_sr = float(caps.get('max_symbol_rate_msps') or 45.0)
    p['min_symbol_rate_msps'] = num('min_symbol_rate_msps')
    if not 1.0 <= p['min_symbol_rate_msps'] <= max_sr:
        errors.append(f'Minimum symbol rate must be 1-{max_sr:g} Msym/s')
    p['averages'] = num('averages', int)
    if not 1 <= p['averages'] <= 32:
        errors.append('Averages must be 1-32')
    stds = raw.get('standards', p['standards'])
    if not isinstance(stds, list):
        stds = []
    have = set(caps.get('modulation_standards') or STANDARDS)
    p['standards'] = [s for s in stds if s in STANDARDS and s in have]
    if not p['standards']:
        errors.append('Choose at least one standard (DVB-S2, DVB-S)')
    p['refine'] = bool(raw.get('refine', True))
    p['max_symbol_rate_msps'] = max_sr
    return p, errors


def chunks(lo, hi, size=CHUNK_MHZ, overlap=OVERLAP_MHZ):
    """[(lo, hi)] analyzer spans covering the band."""
    if hi - lo <= size:
        return [(lo, hi)]
    out = []
    step = size - overlap
    a = lo
    while True:
        b = a + size
        if b >= hi:
            out.append((max(lo, hi - size), hi))
            break
        out.append((a, b))
        a += step
    return out


def keep_carrier(c, chunk, band):
    """False for a carrier cut by an inner span edge (the neighbouring span has it whole)."""
    lo, hi = c['center_mhz'] - c['span_mhz'] / 2, c['center_mhz'] + c['span_mhz'] / 2
    if chunk[0] > band[0] + 1e-9 and lo < chunk[0] + EDGE_MARGIN_MHZ:
        return False
    if chunk[1] < band[1] - 1e-9 and hi > chunk[1] - EDGE_MARGIN_MHZ:
        return False
    return band[0] <= c['center_mhz'] <= band[1]


def merge_carriers(have, new):
    """Add carriers not already found (same centre within 30% of the wider one's width)."""
    out = list(have)
    for c in new:
        dup = next((h for h in out if abs(h['center_mhz'] - c['center_mhz']) < 0.3 * max(h['span_mhz'], c['span_mhz'], 0.1)), None)
        if dup is None:
            out.append(c)
        elif c['span_mhz'] > dup['span_mhz']:
            out[out.index(dup)] = c
    return sorted(out, key=lambda x: x['center_mhz'])


def _modcod_for(standard, caps):
    codings = dm.modcods_for(standard, caps)
    qpsk = [m for m in codings if 'QPSK' in m]
    pref = f'{standard} QPSK-3/4'
    return pref if pref in codings else (qpsk[0] if qpsk else (codings[0] if codings else None))


def plan_tries(c, params, caps=None):
    """Demodulator settings to try for one carrier, in order."""
    caps = caps or dm.DEFAULT_CAPABILITIES
    out = []
    for std in params['standards']:
        mc = _modcod_for(std, caps)
        if mc is None:
            continue
        alpha = int(ROLL_OFF[std]) / 100
        sr = min(params['max_symbol_rate_msps'], max(1.0, c['span_mhz'] / (1 + alpha)))
        s = dict(dm.DEFAULT_SETTINGS, frequency_mhz=round(c['center_mhz'], 4), modulation_standard=std, modcod=mc,
                 symbol_rate_msps=round(sr, 4), roll_off=ROLL_OFF[std])
        out.append(s)
    return out


def is_locked(m, symbol_rate_msps):
    if not m.get('lock') or m.get('snr_db') is None or m['snr_db'] < NOISE_SNR_DB:
        return False
    fe = m.get('frequency_error_hz')
    return fe is None or abs(fe) < symbol_rate_msps * 1e6 / 4


def refined(settings, m, caps=None):
    """Settings corrected by the unit's own error estimates, or None when they are already close."""
    caps = caps or dm.DEFAULT_CAPABILITIES
    sr = settings['symbol_rate_msps']
    fe = m.get('frequency_error_hz') or 0.0
    se = m.get('symbol_rate_error_hz') or 0.0
    if abs(se) < sr * 1e6 * 1e-3 and abs(fe) < sr * 1e6 * 1e-2:
        return None
    new_sr = min(float(caps.get('max_symbol_rate_msps') or 45.0), max(1.0, sr + se / 1e6))
    return dict(settings, symbol_rate_msps=round(new_sr, 6), frequency_mhz=round(settings['frequency_mhz'] + fe / 1e6, 6))


class Scan:
    """One blind scan. ``next_action()`` says what to ask the analyzer next;
    the ``on_*`` methods take the answers. ``state()`` is what the page sees."""

    def __init__(self, scan_id, params, caps=None, requested_by='', now=None):
        self.id = scan_id
        self.p = params
        self.caps = caps or dm.DEFAULT_CAPABILITIES
        self.requested_by = requested_by
        self.started = now if now is not None else time.time()
        self.finished = None
        self.status = 'finding'
        self.error = None
        self.band = (params['low_mhz'], params['high_mhz'])
        self.chunks = chunks(*self.band)
        self.chunk_i = 0
        self.traces = []
        self.carriers = []
        self.cur = None            # index of the carrier being demodulated
        self.queue = []
        self.refining = False
        self.demod_calls = 0

    # ----------------------------------------------------------- planning
    def next_action(self):
        if self.status in ('done', 'stopped', 'error'):
            return None
        if self.status == 'finding':
            if self.chunk_i < len(self.chunks):
                return ('find', self.chunks[self.chunk_i])
            self._start_demod()
        while self.status == 'demodulating':
            if self.cur is not None and self.queue:
                return ('demod', self.cur, self.queue[0])
            if self.cur is not None:
                self._finish_carrier()
            nxt = next((i for i, c in enumerate(self.carriers) if c['status'] == 'pending'), None)
            if nxt is None:
                self._done('done')
                return None
            self.cur = nxt
            self.queue = plan_tries(self.carriers[nxt], self.p, self.caps)
            self.refining = False
            self.carriers[nxt]['status'] = 'trying'
            if not self.queue:
                self.carriers[nxt].update(status='skipped', reason='No demodulator coding for the chosen standards')
                self.cur = None
        return None

    def _start_demod(self):
        self.status = 'demodulating'
        min_w = self.p['min_symbol_rate_msps'] * 1.05
        max_w = self.p['max_symbol_rate_msps'] * 1.4
        f_lo, f_hi = float(self.caps.get('min_mhz') or 0), float(self.caps.get('max_mhz') or 1e9)
        demodulable = 0
        for c in self.carriers:
            if c['span_mhz'] < min_w:
                c.update(status='skipped', reason=f'Narrower than {self.p["min_symbol_rate_msps"]:g} Msym/s (the minimum to try)')
            elif c['span_mhz'] > max_w:
                c.update(status='skipped', reason=f'Wider than the demodulator\'s {self.p["max_symbol_rate_msps"]:g} Msym/s')
            elif not f_lo <= c['center_mhz'] <= f_hi:
                c.update(status='skipped', reason='Outside the demodulator\'s frequency range')
            elif demodulable >= MAX_CARRIERS:
                c.update(status='skipped', reason=f'More than {MAX_CARRIERS} carriers in the band')
            else:
                demodulable += 1

    # ------------------------------------------------------------ results
    def on_find(self, chunk, carriers, trace):
        if trace:
            self.traces.append(trace)
        found = []
        for c in carriers:
            if keep_carrier(c, chunk, self.band):
                found.append(dict(c, status='pending', reason=None, tries=[], result=None, settings=None, iq=None))
        self.carriers = merge_carriers(self.carriers, found)
        self.chunk_i += 1

    def on_demod(self, settings, m, iq):
        self.demod_calls += 1
        c = self.carriers[self.cur]
        locked = is_locked(m, settings['symbol_rate_msps'])
        c['tries'].append({'standard': settings['modulation_standard'], 'symbol_rate_msps': settings['symbol_rate_msps'],
                           'frequency_mhz': settings['frequency_mhz'], 'lock': m.get('lock'), 'snr_db': m.get('snr_db'),
                           'frequency_error_hz': m.get('frequency_error_hz'),
                           'symbol_rate_error_hz': m.get('symbol_rate_error_hz'), 'locked': locked, 'refine': self.refining})
        self.queue.pop(0)
        if locked:
            c['result'] = {'standard': settings['modulation_standard'], 'modcod': settings['modcod'],
                           'roll_off': settings['roll_off'], 'frequency_mhz': settings['frequency_mhz'],
                           'symbol_rate_msps': settings['symbol_rate_msps'], 'snr_db': m.get('snr_db'),
                           'frequency_error_hz': m.get('frequency_error_hz'),
                           'symbol_rate_error_hz': m.get('symbol_rate_error_hz'), 'refined': self.refining}
            c['settings'] = settings
            c['iq'] = list(iq[:IQ_KEEP * 2])
            nxt = refined(settings, m, self.caps) if (self.p['refine'] and not self.refining) else None
            if nxt is not None:
                self.queue = [nxt]
                self.refining = True
            else:
                self.queue = []
        elif self.refining:
            self.queue = []        # keep the first (unrefined) lock

    def on_error(self, message, during=None):
        if during == 'demod' and self.cur is not None:
            c = self.carriers[self.cur]
            c['tries'].append({'error': message})
            if self.queue:
                self.queue.pop(0)
            return
        self.error = message
        self._done('error')

    def _finish_carrier(self):
        c = self.carriers[self.cur]
        if c['result']:
            c['status'] = 'locked'
            r = c['result']
            c['corrected_mhz'] = round(r['frequency_mhz'] + (r['frequency_error_hz'] or 0) / 1e6, 6)
        else:
            best = max((t for t in c['tries'] if t.get('snr_db') is not None), key=lambda t: t['snr_db'], default=None)
            c['status'] = 'no_lock'
            c['reason'] = ('Not DVB-S/S2, or a symbol rate the width does not suggest'
                           if best is None or best['snr_db'] < NOISE_SNR_DB
                           else 'Lock reported but frequency error too large')
        self.cur = None
        self.queue = []

    def stop(self, now=None):
        if self.status in ('finding', 'demodulating'):
            if self.cur is not None and self.carriers[self.cur]['status'] == 'trying':
                self.carriers[self.cur]['status'] = 'pending'
            self._done('stopped', now)

    def _done(self, status, now=None):
        self.status = status
        self.finished = now if now is not None else time.time()
        self.cur = None
        self.queue = []

    # --------------------------------------------------------------- page
    def progress(self):
        todo = [c for c in self.carriers if c['status'] in ('pending', 'trying')]
        per = max(1, len(self.p['standards'])) + (1 if self.p['refine'] else 0)
        est_left = (len(self.chunks) - self.chunk_i) + len(todo) * per
        done = self.chunk_i + self.demod_calls
        return {'chunks': len(self.chunks), 'chunks_done': self.chunk_i,
                'carriers': len(self.carriers),
                'carriers_done': sum(1 for c in self.carriers if c['status'] in ('locked', 'no_lock', 'skipped')),
                'locked': sum(1 for c in self.carriers if c['status'] == 'locked'),
                'demod_calls': self.demod_calls,
                'fraction': round(done / max(1, done + est_left), 3) if self.status in ('finding', 'demodulating') else 1.0,
                'eta_s': round(len(todo) * per * 5.5 + (len(self.chunks) - self.chunk_i) * 3)}

    def state(self):
        return {'version': 1, 'id': self.id, 'status': self.status, 'error': self.error, 'params': self.p,
                'requested_by': self.requested_by, 'started_epoch': self.started, 'finished_epoch': self.finished,
                'current': self.cur, 'progress': self.progress(), 'traces': self.traces,
                'carriers': [dict(c, n=i + 1) for i, c in enumerate(self.carriers)]}
