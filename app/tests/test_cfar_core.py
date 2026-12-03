"""CFAR carrier detection: CW and wide carriers, masking, noise-floor steps. Run: python -m unittest discover tests"""
import copy
import unittest

import numpy as np

import cfar_core as cf
import spectrum_core as sc

N = 8001
START = 1.5e6
DELTA = (6730e6 - 1.5e6) / (N - 1)


def settings(**kw):
    s = dict(cf.DEFAULTS)
    s.update(kw)
    return s


def noise(seed=1, floor=-95.0, sd=1.0):
    return (floor + np.random.default_rng(seed).normal(0, sd, N)).astype(np.float32)


def add(p, lo, hi, level):
    p[lo:hi + 1] = 10 * np.log10(10 ** (p[lo:hi + 1] / 10) + 10 ** (level / 10))


class CfarTests(unittest.TestCase):
    def test_noise_only_rarely_triggers(self):
        p = noise()
        sigs, _, hits = cf.signals(p, START, DELTA, settings())
        self.assertLess(np.count_nonzero(hits), 3)     # 10 dB over a 1 dB-sd floor

    def test_finds_narrow_and_wide_carriers(self):
        p = noise()
        add(p, 1000, 1000, -70)            # CW
        add(p, 3000, 3043, -80)            # ~36 MHz carrier, 43 bins
        sigs, _, _ = cf.signals(p, START, DELTA, settings())
        centres = sorted(round(s['center_mhz']) for s in sigs)
        self.assertEqual(len(sigs), 2)
        wide = next(s for s in sigs if s['bins'] > 10)
        self.assertGreaterEqual(wide['bins'], 40)       # middle of the wide carrier found too
        self.assertAlmostEqual(centres[0], (START + 1000 * DELTA) / 1e6, delta=1)

    def test_weak_signal_next_to_strong_one(self):
        p = noise()
        add(p, 4000, 4005, -40)            # strong
        add(p, 4020, 4021, -82)            # weak, 13 dB over the floor, 15 bins away
        os_sigs, _, _ = cf.signals(p, START, DELTA, settings(method='os'))
        ca_sigs, _, _ = cf.signals(p, START, DELTA, settings(method='ca'))
        self.assertEqual(len(os_sigs), 2)
        self.assertEqual(len(ca_sigs), 1)  # the strong neighbour masks it for cell averaging

    def test_threshold_follows_uneven_floor(self):
        p = noise()
        p[5000:] += 15.0                   # floor steps up 15 dB
        thr, hits, nz = cf.detect(p, settings())
        self.assertAlmostEqual(float(np.median(nz[5200:5800])) - float(np.median(nz[2000:2600])), 15.0, delta=1.0)
        self.assertLess(np.count_nonzero(hits), 5)       # no false alarms on the step

    def test_snr_and_known_vs_new(self):
        p = noise()
        add(p, 2000, 2002, -60)
        add(p, 6000, 6002, -60)
        base_thr = np.full(N, -50.0, dtype=np.float32)
        base_thr[6000:6003] = -70.0        # only the second one is over the baseline's alarm level
        sigs, _, _ = cf.signals(p, START, DELTA, settings(), baseline_threshold=base_thr)
        by = {s['bins'] and round(s['center_mhz']): s for s in sigs}
        self.assertEqual(sum(s['new'] for s in sigs), 1)
        for s in sigs:
            self.assertGreater(s['snr_db'], 30)
            self.assertLess(s['low_mhz'], s['peak_mhz'])
            self.assertLess(s['peak_mhz'], s['high_mhz'])
        self.assertTrue(by)

    def test_ignore_and_merge(self):
        p = noise()
        add(p, 1000, 1003, -70)
        add(p, 1005, 1008, -70)            # one-bin gap
        ignore = np.zeros(N, dtype=bool)
        sigs, _, _ = cf.signals(p, START, DELTA, settings(merge_gap_bins=1))
        self.assertEqual(len(sigs), 1)
        sigs, _, _ = cf.signals(p, START, DELTA, settings(merge_gap_bins=0))
        self.assertEqual(len(sigs), 2)
        ignore[990:1020] = True
        sigs, _, _ = cf.signals(p, START, DELTA, settings(), ignore=ignore)
        self.assertEqual(sigs, [])

    def test_small_span(self):
        p = noise()[:101]
        add(p, 50, 50, -60)
        sigs, thr, _ = cf.signals(p, START, DELTA, settings())
        self.assertEqual(thr.size, 101)
        self.assertEqual(len(sigs), 1)

    def test_widen(self):
        h = np.zeros(10, dtype=bool)
        h[[2, 4]] = True
        self.assertEqual(cf.widen(h, 1).tolist(), [False, False, True, True, True] + [False] * 5)

    def test_settings(self):
        new, errs = cf.validate_settings({'margin_db': 12, 'method': 'ca', 'confirm_anomalies': True}, None)
        self.assertEqual(errs, [])
        self.assertEqual((new['margin_db'], new['method'], new['confirm_anomalies']), (12.0, 'ca', True))
        _, errs = cf.validate_settings({'method': 'x', 'ref_bins': 0}, None)
        self.assertEqual(len(errs), 2)
        cfg, errs = sc.apply_config_update(copy.deepcopy(sc.DEFAULT_CONFIG), {'cfar': {'ref_bins': 32}})
        self.assertEqual(errs, [])
        self.assertEqual(cf.settings_of(cfg)['ref_bins'], 32)

    def test_detector_require_mask(self):
        med = np.full(N, -95.0, dtype=np.float32)
        base = {'grid': sc.grid_of(START, DELTA, N), 'median': med.tolist(), 'sigma': [1.0] * N,
                'p_hi': (med + 2).tolist(), 'noise_floor_dbm': -95.0}
        det = sc.AnomalyDetector(base, sc.DEFAULT_CONFIG['detection'])
        p = med.copy()
        p[100:103] = -60
        self.assertEqual(len(det._clusters(p)), 1)
        det.require = np.zeros(N, dtype=bool)
        self.assertEqual(det._clusters(p), [])


if __name__ == '__main__':
    unittest.main()
