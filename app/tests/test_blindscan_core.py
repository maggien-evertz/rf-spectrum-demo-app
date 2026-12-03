"""Blind scan of satellite carriers (carrier filtering, standard and symbol-rate detection). Run: python -m unittest discover tests"""
import unittest

import blindscan_core as bs


def params(**kw):
    p, errors = bs.validate_params(dict({'low_mhz': 950, 'high_mhz': 1150}, **kw))
    assert not errors, errors
    return p


def car(center, span, power=-50.0):
    return {'center_mhz': center, 'span_mhz': span, 'peak_mhz': center, 'peak_dbm': power, 'band_power_dbm': power}


def run(scan, carriers_by_chunk, demod):
    """Drive a scan with a fake analyzer. demod(settings) -> (m, iq)."""
    calls = []
    for _ in range(500):
        a = scan.next_action()
        if a is None:
            break
        calls.append(a[0])
        if a[0] == 'find':
            scan.on_find(a[1], carriers_by_chunk(a[1]), {'start_mhz': a[1][0], 'step_mhz': 1, 'n': 1, 'dbm': [-90]})
        else:
            m, iq = demod(a[2])
            scan.on_demod(a[2], m, iq)
    return calls


class PlanningTests(unittest.TestCase):
    def test_validate(self):
        p, errors = bs.validate_params({'low_mhz': 2150, 'high_mhz': 950})
        self.assertEqual(errors, [])
        self.assertEqual((p['low_mhz'], p['high_mhz']), (950, 2150))
        _, errors = bs.validate_params({'low_mhz': 100, 'high_mhz': 5000})
        self.assertTrue(errors)
        _, errors = bs.validate_params({'low_mhz': 950, 'high_mhz': 1000, 'standards': []})
        self.assertTrue(errors)

    def test_chunks_overlap_and_cover(self):
        ch = bs.chunks(950, 2150)
        self.assertEqual(ch[0][0], 950)
        self.assertEqual(ch[-1][1], 2150)
        for a, b in zip(ch, ch[1:]):
            self.assertGreaterEqual(a[1] - b[0], bs.OVERLAP_MHZ - 1e-9)
            self.assertLessEqual(b[1] - b[0], bs.CHUNK_MHZ)
        self.assertEqual(bs.chunks(950, 1000), [(950, 1000)])

    def test_edge_carriers_left_to_neighbour(self):
        band = (950, 1500)
        self.assertFalse(bs.keep_carrier(car(1148, 10), (950, 1150), band))   # cut by inner upper edge
        self.assertTrue(bs.keep_carrier(car(1100, 10), (950, 1150), band))
        self.assertTrue(bs.keep_carrier(car(953, 10), (950, 1150), band))     # band edge: keep

    def test_merge_dedupes(self):
        a = bs.merge_carriers([car(1000, 20)], [car(1001, 22), car(1100, 5)])
        self.assertEqual([c['center_mhz'] for c in a], [1001, 1100])

    def test_plan_estimates_symbol_rate(self):
        tries = bs.plan_tries(car(1000, 36), params())
        self.assertEqual([t['modulation_standard'] for t in tries], ['DVB-S2', 'DVB-S'])
        self.assertAlmostEqual(tries[0]['symbol_rate_msps'], 30.0)
        self.assertAlmostEqual(tries[1]['symbol_rate_msps'], round(36 / 1.35, 4))

    def test_lock_needs_real_snr(self):
        self.assertFalse(bs.is_locked({'lock': True, 'snr_db': 4.4, 'frequency_error_hz': 0}, 10))
        self.assertTrue(bs.is_locked({'lock': True, 'snr_db': 12, 'frequency_error_hz': 1e5}, 10))
        self.assertFalse(bs.is_locked({'lock': True, 'snr_db': 12, 'frequency_error_hz': 4e6}, 10))

    def test_refine(self):
        s = {'symbol_rate_msps': 27.0, 'frequency_mhz': 1000.0}
        r = bs.refined(s, {'symbol_rate_error_hz': 500000, 'frequency_error_hz': 300000})
        self.assertAlmostEqual(r['symbol_rate_msps'], 27.5)
        self.assertAlmostEqual(r['frequency_mhz'], 1000.3)
        self.assertIsNone(bs.refined(s, {'symbol_rate_error_hz': 10, 'frequency_error_hz': 100}))


class ScanTests(unittest.TestCase):
    def test_full_scan(self):
        p = params(low_mhz=950, high_mhz=1400)
        scan = bs.Scan('scan-1', p)
        truth = {1000.0: ('DVB-S2', 27.5), 1200.0: ('DVB-S', 20.0)}

        def found(chunk):
            out = [car(c, truth[c][1] * 1.25) for c in truth if chunk[0] < c < chunk[1]]
            out.append(car(1300.0, 0.2))                  # narrow CW: skipped
            out.append(car(1350.0, 8.0))                  # wide but not DVB: no lock
            return [c for c in out if chunk[0] < c['center_mhz'] < chunk[1]]

        def demod(s):
            t = truth.get(round(s['frequency_mhz']))
            if t and t[0] == s['modulation_standard']:
                return {'lock': True, 'snr_db': 14.0, 'frequency_error_hz': 50000.0,
                        'symbol_rate_error_hz': (t[1] - s['symbol_rate_msps']) * 1e6}, [0.1, 0.1] * 4096
            return {'lock': True, 'snr_db': 4.2, 'frequency_error_hz': 2e6, 'symbol_rate_error_hz': 0}, [0.0] * 8

        calls = run(scan, found, demod)
        self.assertEqual(scan.status, 'done')
        self.assertEqual(calls.count('find'), len(bs.chunks(950, 1400)))
        by = {round(c['center_mhz']): c for c in scan.carriers}
        self.assertEqual(by[1300]['status'], 'skipped')
        self.assertEqual(by[1350]['status'], 'no_lock')
        self.assertEqual(by[1000]['status'], 'locked')
        self.assertEqual(by[1000]['result']['standard'], 'DVB-S2')
        self.assertAlmostEqual(by[1000]['result']['symbol_rate_msps'], 27.5)      # refined
        self.assertTrue(by[1000]['result']['refined'])
        self.assertEqual(len(by[1000]['iq']), bs.IQ_KEEP * 2)
        self.assertEqual(by[1200]['result']['standard'], 'DVB-S')                  # S2 tried first, failed
        self.assertEqual(len(set(round(c['center_mhz']) for c in scan.carriers)), len(scan.carriers))
        st = scan.state()
        self.assertEqual(st['progress']['locked'], 2)
        self.assertEqual(st['progress']['fraction'], 1.0)

    def test_stop(self):
        scan = bs.Scan('scan-2', params())
        a = scan.next_action()
        scan.on_find(a[1], [car(1000, 20)], None)
        scan.stop()
        self.assertEqual(scan.status, 'stopped')
        self.assertIsNone(scan.next_action())

    def test_find_error_ends_scan(self):
        scan = bs.Scan('scan-3', params())
        scan.next_action()
        scan.on_error('cannot reach')
        self.assertEqual(scan.status, 'error')

    def test_demod_error_moves_on(self):
        scan = bs.Scan('scan-4', params(standards=['DVB-S2']))
        a = scan.next_action()
        scan.on_find(a[1], [car(1000, 24)], None)
        a = scan.next_action()
        self.assertEqual(a[0], 'demod')
        scan.on_error('timeout', during='demod')
        self.assertIsNone(scan.next_action())
        self.assertEqual(scan.carriers[0]['status'], 'no_lock')


if __name__ == '__main__':
    unittest.main()
