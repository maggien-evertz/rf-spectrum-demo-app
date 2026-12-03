"""Equipment-test state machine and measurements, driven by synthetic sweeps.

Run: python -m unittest discover tests
"""
import os
import sys
import tempfile
import unittest

import numpy as np

os.environ.setdefault('SPECTRUM_DIR', tempfile.mkdtemp(prefix='rftest_'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import rftest_core as rt  # noqa: E402

RNG = np.random.default_rng(7)
FLOOR = -110.0


def sweep(req, signals=(), floor=FLOOR, points=None):
    """A fake analyzer trace for ``req``: noise plus Gaussian-shaped emissions.

    ``signals`` holds (freq_hz, total_dbm, sigma_hz). Each is shaped so its
    ENBW-corrected integrated power comes back as ``total_dbm``.
    """
    n = points or req['points']
    start = req['center_hz'] - req['span_hz'] / 2
    delta = req['span_hz'] / (n - 1)
    f = start + np.arange(n) * delta
    lin = 10 ** ((floor + RNG.normal(0, 1.0, n)) / 10)
    for fc, dbm, sigma in signals:
        sigma = max(sigma, delta)
        shape = np.exp(-0.5 * ((f - fc) / sigma) ** 2)
        # Normalised analytically, so a signal only partly inside the span
        # contributes only the part that is inside.
        lin += shape * (delta / (np.sqrt(2 * np.pi) * sigma)) * rt.ENBW_BINS * 10 ** (dbm / 10)
    return start, delta, 10 * np.log10(lin)


def params(**over):
    raw = {'frequency_mhz': 462.5625, 'tolerance': 2.5, 'tolerance_unit': 'khz',
           'channel_bw_khz': 12.5, 'power_min_dbm': 30, 'power_max_dbm': 40,
           'path_loss_db': 50, 'duration_s': 4, 'background_s': 1, 'wait_timeout_s': 10}
    raw.update(over)
    p, errors, _ = rt.validate_test_params(raw)
    assert not errors, errors
    return p


def run(test, signal_fn, t0=0.0, dt=0.25, limit=400):
    """Drive a test to completion. ``signal_fn(t, req)`` -> list of signals."""
    t = t0
    for _ in range(limit):
        if test.finished:
            return test
        req = test.next_request()
        start, delta, power = sweep(req, signal_fn(t, req))
        test.feed(req, start, delta, power, t)
        t += dt
        test.tick(t)
    raise AssertionError(f'test did not finish (phase {test.phase})')


def keyed_after(t_on, freq_hz, at_input_dbm, sigma=2e3, harmonics_dbc=None, t_off=None):
    def fn(t, req):
        if t < t_on or (t_off is not None and t >= t_off):
            return []
        out = [(freq_hz, at_input_dbm, sigma)]
        for n, dbc in (harmonics_dbc or {}).items():
            out.append((n * freq_hz, at_input_dbm + dbc, sigma * n))
        return out
    return fn


class ValidationTests(unittest.TestCase):
    def test_overload_risk_is_rejected(self):
        _, errors, _ = rt.validate_test_params({'frequency_mhz': 450, 'power_max_dbm': 37,
                                                'path_loss_db': 20})
        self.assertTrue(any('attenuation' in e for e in errors), errors)

    def test_safe_setup_is_accepted_and_unknown_keys_dropped(self):
        p, errors, _ = rt.validate_test_params({'frequency_mhz': 450, 'power_max_dbm': 37,
                                                'path_loss_db': 40, 'evil': 1})
        self.assertEqual(errors, [])
        self.assertNotIn('evil', p)

    def test_out_of_range_frequency(self):
        _, errors, _ = rt.validate_test_params({'frequency_mhz': 9000})
        self.assertTrue(errors)

    def test_tolerance_tighter_than_reference_warns(self):
        _, errors, warnings = rt.validate_test_params({'frequency_mhz': 1000, 'tolerance': 1,
                                                       'tolerance_unit': 'ppm'})
        self.assertEqual(errors, [])
        self.assertTrue(any('reference' in w for w in warnings))

    def test_ppm_tolerance(self):
        p = params(tolerance=2, tolerance_unit='ppm', frequency_mhz=500)
        self.assertAlmostEqual(rt.tolerance_hz(p), 1000.0)

    def test_profile_needs_name(self):
        _, errors = rt.validate_profile({'params': {'frequency_mhz': 100}})
        self.assertIn('name is required', errors)


class MeasureTests(unittest.TestCase):
    def test_cw_power_and_frequency(self):
        req = {'center_hz': 100e6, 'span_hz': 100e3, 'points': 2001}
        start, delta, power = sweep(req, [(100.0012e6, -30.0, 1.0)])
        f = start + np.arange(power.size) * delta
        thr = np.full(power.size, FLOOR + 15)
        em = rt.measure_emission(f, power, thr, np.full(power.size, 10 ** (FLOOR / 10)), 12.5e3)
        self.assertAlmostEqual(em['peak_hz'], 100.0012e6, delta=delta)
        self.assertAlmostEqual(em['power_dbm'], -30.0, delta=0.3)

    def test_obw_of_wide_signal(self):
        req = {'center_hz': 100e6, 'span_hz': 100e3, 'points': 2001}
        sigma = 2e3   # 99 % of a Gaussian is +/-2.576 sigma -> ~10.3 kHz
        start, delta, power = sweep(req, [(100e6, -30.0, sigma)])
        f = start + np.arange(power.size) * delta
        em = rt.measure_emission(f, power, np.full(power.size, FLOOR + 15),
                                 np.full(power.size, 10 ** (FLOOR / 10)), 12.5e3)
        self.assertAlmostEqual(em['obw_hz'], 2 * 2.576 * sigma, delta=0.6e3)
        self.assertAlmostEqual(em['center_hz'], 100e6, delta=100)

    def test_nothing_above_threshold(self):
        req = {'center_hz': 100e6, 'span_hz': 100e3, 'points': 2001}
        start, delta, power = sweep(req)
        f = start + np.arange(power.size) * delta
        self.assertIsNone(rt.measure_emission(f, power, np.full(power.size, FLOOR + 15),
                                              np.full(power.size, 10 ** (FLOOR / 10)), 12.5e3))


class EquipmentTestTests(unittest.TestCase):
    def new(self, **over):
        return rt.EquipmentTest('rft_00000001', params(**over), {'name': 'Radio', 'serial': 'A1'},
                                'admin', now=0.0)

    def test_good_radio_passes(self):
        f0 = 462.5625e6
        t = run(self.new(), keyed_after(2.0, f0 + 300, -15.0, harmonics_dbc={2: -60, 3: -65}))
        r = t.result
        self.assertEqual(r['verdict'], 'pass', [c for c in r['checks'] if c['status'] != 'pass'])
        m = r['measurements']
        self.assertAlmostEqual(m['freq_error_hz'], 300, delta=60)
        self.assertAlmostEqual(m['power_dbm'], 35.0, delta=0.5)
        self.assertEqual({c['key'] for c in r['checks']} >= {'carrier', 'frequency', 'power', 'h2', 'h3'}, True)

    def test_off_frequency_radio_fails_with_a_number(self):
        f0 = 462.5625e6
        t = run(self.new(), keyed_after(2.0, f0 + 6000, -15.0))
        r = t.result
        self.assertEqual(r['verdict'], 'fail')
        freq = next(c for c in r['checks'] if c['key'] == 'frequency')
        self.assertEqual(freq['status'], 'fail')
        self.assertAlmostEqual(r['measurements']['freq_error_hz'], 6000, delta=100)

    def test_low_power_fails(self):
        t = run(self.new(), keyed_after(2.0, 462.5625e6, -25.0))  # 25 dBm at the TX
        power = next(c for c in t.result['checks'] if c['key'] == 'power')
        self.assertEqual(power['status'], 'fail')

    def test_strong_harmonic_fails(self):
        t = run(self.new(), keyed_after(2.0, 462.5625e6, -15.0, harmonics_dbc={2: -25, 3: -70}))
        checks = {c['key']: c for c in t.result['checks']}
        self.assertEqual(checks['h2']['status'], 'fail')
        self.assertAlmostEqual(checks['h2']['measured'], -25, delta=1.0)
        self.assertEqual(checks['h3']['status'], 'pass')

    def test_no_carrier_times_out_as_fail(self):
        t = run(self.new(), lambda t, req: [])
        self.assertEqual(t.result['verdict'], 'fail')
        self.assertEqual(t.result['checks'][0]['key'], 'carrier')

    def test_intermittent_carrier_fails_continuity(self):
        f0 = 462.5625e6

        def flaky(t, req):
            return [(f0, -15.0, 2e3)] if t >= 2.0 and int(t * 4) % 3 else []
        r = run(self.new(harmonic_count=0), flaky).result
        presence = next(c for c in r['checks'] if c['key'] == 'presence')
        self.assertEqual(presence['status'], 'fail')

    def test_carrier_dropping_before_harmonics_is_inconclusive(self):
        r = run(self.new(), keyed_after(2.0, 462.5625e6, -15.0, t_off=6.6)).result
        h2 = next(c for c in r['checks'] if c['key'] == 'h2')
        self.assertEqual(h2['status'], 'inconclusive')

    def test_keyed_during_background_aborts(self):
        t = run(self.new(), keyed_after(0.0, 462.5625e6, -15.0))
        self.assertEqual(t.phase, 'error')
        self.assertIn('background', t.error)

    def test_ambient_signal_in_background_is_not_the_carrier(self):
        f0 = 462.5625e6
        ambient = (f0 + 25e3, -40.0, 1e3)   # an adjacent-channel user, always on

        def fn(t, req):
            out = [ambient] if req['kind'] == 'fund' else []
            if t >= 2.0:
                out.append((f0, -15.0, 2e3))
            return out
        r = run(self.new(harmonic_count=0), fn).result
        self.assertAlmostEqual(r['measurements']['freq_error_hz'], 0, delta=60)
        spur = next(c for c in r['checks'] if c['key'] == 'spurious')
        self.assertEqual(spur['status'], 'pass')  # the ambient signal is not blamed on the radio

    def test_real_spurious_fails(self):
        f0 = 462.5625e6

        def with_spur(t, req):  # a -30 dBc spur 30 kHz up, 500 Hz wide
            return [(f0, -15.0, 2e3), (f0 + 30e3, -45.0, 500)] if t >= 2.0 else []
        r = run(self.new(harmonic_count=0), with_spur).result
        spur = next(c for c in r['checks'] if c['key'] == 'spurious')
        self.assertEqual(spur['status'], 'fail')

    def test_overload_aborts(self):
        t = run(self.new(), keyed_after(2.0, 462.5625e6, 6.0, sigma=1.0))
        self.assertEqual(t.phase, 'error')
        self.assertIn('overload', t.error.lower())

    def test_harmonic_above_range_is_skipped(self):
        t = self.new(frequency_mhz=5800, power_min_dbm=None, power_max_dbm=None)
        self.assertEqual(t.harmonics, [])
        r = run(t, keyed_after(2.0, 5800e6, -20.0)).result
        self.assertEqual(next(c for c in r['checks'] if c['key'] == 'h2')['status'], 'skipped')

    def test_ignore_ranges_cover_every_span(self):
        t = self.new()
        ranges = t.ignore_ranges_mhz()
        self.assertEqual(len(ranges), 3)
        self.assertTrue(ranges[0][0] < 462.5625 < ranges[0][1])
        self.assertTrue(ranges[1][0] < 925.125 < ranges[1][1])

    def test_live_snapshot_and_index_entry(self):
        t = run(self.new(harmonic_count=0), keyed_after(2.0, 462.5625e6, -15.0))
        live = t.live(100.0)
        self.assertEqual(live['phase'], 'done')
        self.assertIsNotNone(live['trace'])
        entry = rt.index_entry(t.result)
        self.assertEqual(entry['serial'], 'A1')
        self.assertEqual(entry['verdict'], 'pass')


class HoppingTests(unittest.TestCase):
    """The bench case: a 902-928 MHz RFID reader hopping on 500 kHz channels,
    beside an always-on 869-889 MHz LTE downlink that wobbles a little from
    sweep to sweep, with a PCS phone popping up near 1866 MHz."""

    CHANNELS = 902.25e6 + np.arange(52) * 0.5e6

    def bench(self, harmonic_dbc=None, band=None, stuck=False, seed=3):
        rng = np.random.default_rng(seed)
        band = self.CHANNELS if band is None else band

        def fn(t, req):
            out = [(879e6, -58.0 + rng.normal(0, 1.5), 5e6)]            # LTE downlink, always on
            if rng.random() < 0.4:
                out.append((1866.2e6, -45.0, 100e3))                       # someone's phone
            if t >= 3.0:   # keyed after the 2 s background capture
                ch = band[0] if stuck else rng.choice(band)
                if req['kind'] == 'fund':
                    out.append((ch, -32.0, 60e3))
                elif harmonic_dbc is not None and req['kind'] == 'h2':
                    out.append((2 * ch, -32.0 + harmonic_dbc, 120e3))
            return out
        return fn

    def user_settings(self, **over):
        raw = {'frequency_mhz': 910, 'tolerance': 2.5, 'tolerance_unit': 'khz', 'channel_bw_khz': 20000,
               'freq_method': 'peak', 'path_loss_db': 27, 'power_min_dbm': -10, 'power_max_dbm': 27,
               'duration_s': 10, 'background_s': 2, 'wait_timeout_s': 20}
        raw.update(over)
        p, errors, _ = rt.validate_test_params(raw)
        self.assertEqual(errors, [])
        return p

    def hopping_settings(self, **over):
        return self.user_settings(**{'signal_type': 'hopping', 'band_low_mhz': 902, 'band_high_mhz': 928,
                                     'channel_bw_khz': 500, 'tolerance': 100, **over})

    def checks(self, test):
        return {c['key']: c for c in test.result['checks']}

    def test_ambient_cellular_is_no_longer_blamed_on_the_radio(self):
        # Exactly the bench settings: single-carrier mode on a hopper.
        t = run(rt.EquipmentTest('rft_00000010', self.user_settings(), now=0.0), self.bench(), limit=800)
        c = self.checks(t)
        self.assertEqual(c['spurious']['status'], 'pass', c['spurious'])   # -33 dBc at 869 MHz seen on the bench
        self.assertEqual(c['h2']['status'], 'pass', c['h2'])                # -19.5 dBc at 1866 MHz seen on the bench
        self.assertEqual(c['frequency']['status'], 'fail')                  # a hopper isn't on 910 MHz...
        self.assertTrue(any('frequency-hopping' in n for n in t.result['notes']))  # ...and it says why

    def test_hopping_mode_passes_a_good_hopper(self):
        t = run(rt.EquipmentTest('rft_00000011', self.hopping_settings(), now=0.0), self.bench(), limit=800)
        c = self.checks(t)
        self.assertEqual(t.result['verdict'], 'pass', [x for x in t.result['checks'] if x['status'] != 'pass'])
        self.assertEqual(c['band']['status'], 'pass')
        self.assertGreaterEqual(t.result['measurements']['channels_seen'], 10)
        self.assertEqual(c['stability']['status'], 'skipped')
        self.assertAlmostEqual(t.result['measurements']['power_dbm'], -32 + 27, delta=1.5)
        self.assertIn('hopping', t.result['summary'])

    def test_hop_outside_the_band_fails(self):
        stray = np.append(self.CHANNELS, 929.5e6)
        t = run(rt.EquipmentTest('rft_00000012', self.hopping_settings(duration_s=20), now=0.0),
                self.bench(band=np.repeat(stray, [1] * 52 + [10])), limit=1200)
        self.assertEqual(self.checks(t)['band']['status'], 'fail')

    def test_weak_ambient_in_a_missed_hop_does_not_move_the_band_edges(self):
        # No background capture, a paging-band signal at 930.7 MHz, and the
        # reader missed in ~1 sweep in 8: those sweeps report the pager.
        rng = np.random.default_rng(5)
        good = self.bench()

        def fn(t, req):
            out = [s for s in good(t, req) if not (req['kind'] == 'fund' and t >= 3.0 and rng.random() < 0.13)]
            return out + [(930.7e6, -79.0, 5e3)]
        p = self.hopping_settings(background_s=0)
        t = run(rt.EquipmentTest('rft_00000015', p, now=0.0), fn, limit=800)
        self.assertEqual(self.checks(t)['band']['status'], 'pass', self.checks(t)['band'])
        self.assertTrue(any('much weaker signal' in n for n in t.result['notes']))

    def continuity(self, drop):
        good = self.bench()

        def fn(t, req):
            return [s for s in good(t, req) if not (req['kind'] == 'fund' and drop(t) and s[0] > 900e6)]
        t = run(rt.EquipmentTest('rft_00000016', self.hopping_settings(harmonic_count=0), now=0.0), fn, limit=800)
        return self.checks(t)['presence']

    def test_sweeps_between_hops_are_not_dropouts(self):
        rng = np.random.default_rng(9)
        c = self.continuity(lambda t: rng.random() < 0.15)    # 85 % of sweeps: < 95 % but fine
        self.assertEqual(c['status'], 'pass', c)
        self.assertEqual(c['label'], 'Transmitting continuity')

    def test_a_real_silence_fails_continuity(self):
        c = self.continuity(lambda t: 6.0 <= t < 9.0)          # 3 s off air mid-test
        self.assertEqual(c['status'], 'fail', c)

    def test_stuck_hopper_fails_the_hopping_check(self):
        t = run(rt.EquipmentTest('rft_00000013', self.hopping_settings(), now=0.0),
                self.bench(stuck=True), limit=800)
        self.assertEqual(self.checks(t)['hopping']['status'], 'fail')

    def test_real_harmonic_of_a_hopper_is_still_caught(self):
        t = run(rt.EquipmentTest('rft_00000014', self.hopping_settings(), now=0.0),
                self.bench(harmonic_dbc=-20), limit=800)
        h2 = self.checks(t)['h2']
        self.assertEqual(h2['status'], 'fail', h2)
        self.assertAlmostEqual(h2['measured'], -20, delta=3)

    def test_hopping_needs_band_edges(self):
        _, errors, _ = rt.validate_test_params({'signal_type': 'hopping', 'band_low_mhz': 902})
        self.assertTrue(errors)
        p, errors, _ = rt.validate_test_params({'signal_type': 'hopping', 'band_low_mhz': 902,
                                                'band_high_mhz': 928, 'channel_bw_khz': 500})
        self.assertEqual(errors, [])
        self.assertEqual(p['frequency_mhz'], 915.0)

    def test_band_wide_hop_width_is_refused(self):
        # The bench mistake: the single-carrier 20 MHz channel left in place.
        _, errors, _ = rt.validate_test_params({'signal_type': 'hopping', 'band_low_mhz': 901,
                                                'band_high_mhz': 930, 'channel_bw_khz': 20000})
        self.assertTrue(any('ONE hop channel' in e for e in errors), errors)

    def test_edges_and_harmonics_follow_the_hops_not_the_window(self):
        # The bench run: several hops per sweep (a real reader dwells ~0.4 s;
        # one sweep spans a few), no background capture, and the 20 MHz width
        # (validation refuses it; forced here to prove the analysis doesn't
        # depend on it). The measured edges must stay on the hops and a
        # PCS phone just above 2x the band must not become the 2nd harmonic.
        rng = np.random.default_rng(11)
        base = self.bench()

        def fn(t, req):
            out = base(t, req)
            if t >= 3.0 and req['kind'] == 'fund':
                out += [(rng.choice(self.CHANNELS), -34.0, 60e3) for _ in range(3)]
            if req['kind'] == 'h2':
                out.append((1872.7e6, -60.0, 100e3))
            return out
        p = self.hopping_settings(background_s=0, max_spurious_dbc=None)
        p['channel_bw_khz'] = 20000
        t = run(rt.EquipmentTest('rft_00000017', p, now=0.0), fn, limit=800)
        c = self.checks(t)
        m = t.result['measurements']
        self.assertGreater(m['band_edge_low_mhz'], 901.9, m)
        self.assertLess(m['band_edge_high_mhz'], 928.1, m)
        self.assertEqual(c['band']['status'], 'pass', c['band'])
        self.assertEqual(c['h2']['status'], 'pass', c['h2'])


class LocateTests(unittest.TestCase):
    def test_finds_new_transmission(self):
        p, errors, _ = rt.validate_locate_params({'low_mhz': 400, 'high_mhz': 500, 'background_s': 1,
                                                  'wait_timeout_s': 10})
        self.assertEqual(errors, [])
        t = rt.LocateTest('rft_00000002', p, now=0.0)
        run(t, lambda t, req: [(451.2345e6, -30.0, 2e3)] if t >= 2.0 else [])
        self.assertTrue(t.result['found'])
        self.assertAlmostEqual(t.result['frequency_mhz'], 451.2345, delta=0.002)

    def test_nothing_found(self):
        p, _, _ = rt.validate_locate_params({'low_mhz': 400, 'high_mhz': 500, 'background_s': 1,
                                             'wait_timeout_s': 5})
        t = run(rt.LocateTest('rft_00000003', p, now=0.0), lambda t, req: [])
        self.assertFalse(t.result['found'])


if __name__ == '__main__':
    unittest.main()
