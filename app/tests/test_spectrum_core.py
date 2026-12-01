"""Detector and config tests for spectrum_core. Run: python -m unittest discover tests"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import spectrum_core as sc  # noqa: E402

N = 400
START, DELTA = 5e6, 1e6          # bin b sits at 5 + b MHz
INTERVAL = 2.0                   # seconds between sweeps
SIGNAL_BIN, BUSY_BIN = 200, 100

DETECTION = dict(sc.DEFAULT_CONFIG['detection'])  # window 15, ratio 0.8, 60 s, clear 60 s


def noise(rng):
    return (-93 + rng.normal(0, 2.0, N)).astype(np.float32)


def learn(rng, sweeps=150, busy_every=4):
    """Baseline where BUSY_BIN carries a normal intermittent -55 dBm burst."""
    learner = sc.BaselineLearner(sweeps, {'points': N, 'averages': 5})
    for i in range(sweeps):
        p = noise(rng)
        if i % busy_every == 0:
            p[BUSY_BIN] = -55
        learner.add(START, DELTA, p)
    return learner.finish(DETECTION['baseline_percentile'])


def run(detector, rng, sweeps, t0=1000.0, signal=None):
    """signal(i) -> dBm to inject at SIGNAL_BIN for sweep i, or None."""
    events = []
    for i in range(sweeps):
        p = noise(rng)
        lvl = signal(i) if signal else None
        if lvl is not None:
            p[SIGNAL_BIN - 1:SIGNAL_BIN + 2] = lvl
        evs, _ = detector.evaluate(p, t0 + i * INTERVAL)
        events += [(t0 + i * INTERVAL, e) for e in evs]
    return events


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(7)
        self.baseline = learn(self.rng)
        self.det = sc.AnomalyDetector(self.baseline, DETECTION)

    def confirmed(self, events):
        return [e for _, e in events if e['type'] == 'confirmed']

    def test_quiet_band_never_alarms(self):
        self.assertEqual(run(self.det, self.rng, 300), [])

    def test_single_spikes_never_register(self):
        ev = run(self.det, self.rng, 300, signal=lambda i: -40 if i % 25 == 0 else None)
        self.assertEqual(self.confirmed(ev), [])

    def test_flickering_signal_below_ratio_never_registers(self):
        # Present 60 % of the time for 10 minutes: loud, but not consistent enough.
        ev = run(self.det, self.rng, 300, signal=lambda i: -50 if i % 5 < 3 else None)
        self.assertEqual(self.confirmed(ev), [])

    def test_steady_signal_registers_only_after_window_and_duration(self):
        ev = run(self.det, self.rng, 120, signal=lambda i: -50)
        conf = [(t, e) for t, e in ev if e['type'] == 'confirmed']
        self.assertEqual(len(conf), 1)
        t, e = conf[0]
        # Window must fill (15 sweeps = 28 s) before the 60 s consistency clock starts.
        self.assertGreaterEqual(t - 1000.0, (DETECTION['window_sweeps'] - 1) * INTERVAL
                                + DETECTION['min_duration_s'])
        tr = e['track']
        self.assertAlmostEqual(tr['center_mhz'], 5 + SIGNAL_BIN, delta=1.0)
        self.assertEqual(tr['kind'], 'new_signal')
        self.assertGreater(tr['excess_db'], 30)

    def test_mostly_present_signal_still_registers(self):
        # Dropping out 1 sweep in 10 (90 %) is still consistent.
        ev = run(self.det, self.rng, 150, signal=lambda i: -50 if i % 10 else None)
        self.assertEqual(len(self.confirmed(ev)), 1)

    def run_hopper(self, det, sweeps, present=lambda i: i % 10 != 3, band=(300, 324)):
        """A narrow emitter landing on a random channel in ``band`` each sweep,
        like the 903-927 MHz ISM hopper seen on the bench (absent ~1 sweep in 10)."""
        events = []
        for i in range(sweeps):
            p = noise(self.rng)
            if present(i):
                b = int(self.rng.integers(band[0], band[1] + 1))
                p[b] = -35
            evs, _ = det.evaluate(p, 1000.0 + i * INTERVAL)
            events += [(1000.0 + i * INTERVAL, e) for e in evs]
        return events

    def test_frequency_hopper_registers_as_one_signal(self):
        ev = self.run_hopper(self.det, 120)
        conf = self.confirmed(ev)
        self.assertEqual(len(conf), 1)
        tr = conf[0]['track']
        self.assertTrue(tr['hopping'])
        self.assertLessEqual(tr['low_mhz'], 5 + 302)
        self.assertGreaterEqual(tr['high_mhz'], 5 + 322)
        # Same timing rule as a steady carrier: window, then 60 s consistent.
        self.assertLess(ev[0][0] - 1000.0, 15 * INTERVAL + DETECTION['min_duration_s'] + 10 * INTERVAL)

    def test_hopper_registers_much_later_under_bin_to_bin_matching(self):
        # The old behaviour, for contrast: hops start fresh tracks, so progress
        # keeps restarting until one track happens to have grown across the band.
        def first_confirm(det):
            self.rng = np.random.default_rng(11)
            ev = self.run_hopper(det, 200)
            return next((t for t, e in ev if e['type'] == 'confirmed'), None)
        new = first_confirm(sc.AnomalyDetector(self.baseline, DETECTION))
        old = first_confirm(sc.AnomalyDetector(self.baseline, dict(DETECTION, track_merge_mhz=0,
                                                                     dropout_grace_s=0)))
        self.assertIsNotNone(new)
        self.assertTrue(old is None or old - new >= 10 * INTERVAL, (new, old))

    def test_brief_dropout_pauses_instead_of_restarting(self):
        # Consistent from sweep 14; a 4-sweep outage at 30-33 dips the ratio
        # below 12/15 for a few sweeps (< 15 s grace).
        ev = run(self.det, self.rng, 120, signal=lambda i: None if 30 <= i < 34 else -50)
        conf = [(t, e) for t, e in ev if e['type'] == 'confirmed']
        self.assertEqual(len(conf), 1)
        # Registered ~60 s after the streak began, not 60 s after the outage.
        self.assertLess(conf[0][0] - 1000.0, (34 + 15) * INTERVAL + DETECTION['min_duration_s'])

    def test_long_dropout_still_restarts(self):
        det = sc.AnomalyDetector(self.baseline, dict(DETECTION, dropout_grace_s=0))
        ev = run(det, self.rng, 120, signal=lambda i: None if 30 <= i < 34 else -50)
        conf = [t for t, e in ev if e['type'] == 'confirmed']
        self.assertGreaterEqual(conf[0] - 1000.0, 33 * INTERVAL + DETECTION['min_duration_s'])

    def test_distant_signals_stay_separate(self):
        events = []
        for i in range(120):
            p = noise(self.rng)
            p[SIGNAL_BIN] = -50
            p[SIGNAL_BIN + 120] = -50   # 120 MHz away
            events += self.det.evaluate(p, 1000.0 + i * INTERVAL)[0]
        conf = [e['track'] for e in events if e['type'] == 'confirmed']
        self.assertEqual(len(conf), 2)
        self.assertFalse(any(t['hopping'] for t in conf))

    def test_known_bursty_frequency_does_not_alarm_at_its_normal_level(self):
        events = []
        for i in range(200):
            p = noise(self.rng)
            p[BUSY_BIN] = -55  # constantly at the level it burst to during learning
            events += self.det.evaluate(p, 1000 + i * INTERVAL)[0]
        self.assertEqual([e for e in events if e['type'] == 'confirmed'], [])

    def test_cleared_after_signal_goes_away(self):
        ev = run(self.det, self.rng, 200, signal=lambda i: -50 if i < 100 else None)
        types = [e['type'] for _, e in ev]
        self.assertEqual(types, ['confirmed', 'cleared'])
        self.assertEqual(self.det.tracks, [])

    def test_reappearing_within_cooldown_is_suppressed(self):
        ev = run(self.det, self.rng, 300,
                 signal=lambda i: -50 if (i < 80 or 150 <= i < 260) else None)
        conf = self.confirmed(ev)
        self.assertEqual(len(conf), 2)
        self.assertFalse(conf[0]['track']['alert_suppressed'])
        self.assertTrue(conf[1]['track']['alert_suppressed'])

    def test_ignore_range(self):
        det = sc.AnomalyDetector(self.baseline, DETECTION,
                                 ignore_ranges_mhz=[[5 + SIGNAL_BIN - 3, 5 + SIGNAL_BIN + 3]])
        self.assertEqual(run(det, self.rng, 150, signal=lambda i: -50), [])

    def test_grid_match(self):
        self.assertTrue(self.det.matches_grid(START, DELTA, N))
        self.assertFalse(self.det.matches_grid(START, DELTA * 2, N))


class LearnerTests(unittest.TestCase):
    def test_grid_change_restarts_collection(self):
        rng = np.random.default_rng(1)
        lr = sc.BaselineLearner(5, {'points': N, 'averages': 5})
        lr.add(1.5e6, DELTA, noise(rng))
        lr.add(1.5e6, DELTA, noise(rng))
        self.assertEqual(lr.count, 2)
        lr.add(START, DELTA, noise(rng))
        self.assertEqual(lr.count, 1)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.cfg = sc._deep_merge(sc.DEFAULT_CONFIG, {'password': 'secret', 'monitor_token': 'tok'})

    def test_blank_password_keeps_stored(self):
        new, err = sc.apply_config_update(self.cfg, {'password': '', 'host': '172.18.52.70'})
        self.assertEqual(err, [])
        self.assertEqual(new['password'], 'secret')
        self.assertEqual(new['host'], '172.18.52.70')

    def test_token_and_unknown_keys_ignored(self):
        new, _ = sc.apply_config_update(self.cfg, {'monitor_token': 'evil', 'baseline_requested_at': 'x'})
        self.assertEqual(new['monitor_token'], 'tok')
        self.assertIsNone(new['baseline_requested_at'])

    def test_range_validation(self):
        _, err = sc.apply_config_update(self.cfg, {'detection': {'min_hit_ratio': 2}})
        self.assertTrue(any('min_hit_ratio' in e for e in err))

    def test_public_config_hides_secrets(self):
        pub = sc.public_config(self.cfg)
        self.assertNotIn('password', pub)
        self.assertNotIn('monitor_token', pub)
        self.assertTrue(pub['has_password'])


class DownsampleTests(unittest.TestCase):
    def test_narrow_peak_survives(self):
        v = np.full(8001, -93.0, dtype=np.float32)
        v[4321] = -40
        out, factor = sc.downsample_max(v, 1500)
        self.assertLessEqual(out.size, 1500)
        self.assertEqual(float(out.max()), -40.0)
        self.assertEqual(factor, 6)


if __name__ == '__main__':
    unittest.main()


class ResetConfigTests(unittest.TestCase):
    def test_reset_keeps_connection_only(self):
        cfg = sc._deep_merge(sc.DEFAULT_CONFIG, {
            'host': '10.0.0.9', 'username': 'Ops', 'password': 'pw', 'monitor_token': 'tok', 'server_url': 'http://127.0.0.1:8090',
            'scan': {'points': 4001, 'averages': 9}, 'detection': {'margin_db': 20.0}, 'cfar': {'margin_db': 15.0},
            'ignore_ranges_mhz': [[2400, 2483.5]], 'location': {'name': 'Site B'}, 'alert': {'priority': 'Low'}})
        new = sc.reset_config(cfg)
        for k in ('host', 'username', 'password', 'monitor_token', 'server_url'):
            self.assertEqual(new[k], cfg[k])
        self.assertEqual(new['scan'], sc.DEFAULT_CONFIG['scan'])
        self.assertEqual(new['detection'], sc.DEFAULT_CONFIG['detection'])
        self.assertEqual(new['cfar'], sc.DEFAULT_CONFIG['cfar'])
        self.assertEqual(new['ignore_ranges_mhz'], [])
        self.assertEqual(new['location'], sc.DEFAULT_CONFIG['location'])
        self.assertEqual(new['alert']['priority'], 'High')
        new['scan']['points'] = 1
        self.assertEqual(sc.DEFAULT_CONFIG['scan']['points'], 8001)   # defaults not mutated


class AttenuationTests(unittest.TestCase):
    def test_config_update(self):
        cfg = sc.load_config('does-not-exist.json')
        self.assertEqual(cfg['scan']['attenuation_db'], 0)
        new, errs = sc.apply_config_update(cfg, {'scan': {'attenuation_db': 'auto'}})
        self.assertEqual((errs, new['scan']['attenuation_db']), ([], None))
        new, errs = sc.apply_config_update(cfg, {'scan': {'attenuation_db': 10}})
        self.assertEqual((errs, new['scan']['attenuation_db']), ([], 10))
        _, errs = sc.apply_config_update(cfg, {'scan': {'attenuation_db': 50}})
        self.assertTrue(errs)

    def test_trace_body(self):
        c = sc.SpectrumAnalyzerClient('192.0.2.1', 'a', 'b')
        hw = c._trace_body(1001, 1)['desiredSettings']['hardware']
        self.assertEqual((hw['autoAttenuation'], hw['attenuation']), (True, 0))
        c.attenuation = 10
        hw = c._trace_body(1001, 1)['desiredSettings']['hardware']
        self.assertEqual((hw['autoAttenuation'], hw['attenuation']), (False, 10))
