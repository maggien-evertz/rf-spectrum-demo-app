"""Analysis tools: measurements, masks, occupancy, validation. Run: python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest

import numpy as np

os.environ.setdefault('SPECTRUM_DIR', tempfile.mkdtemp(prefix='an_'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import analysis_core as ac  # noqa: E402


def flat_trace(n=2001, floor=-100.0):
    return np.full(n, floor)


class ChannelPowerTests(unittest.TestCase):
    def test_noise_power_scales_with_bandwidth_not_rbw(self):
        # Noise of -100 dBm per 10 kHz RBW integrated over 1 MHz = -80 dBm,
        # whatever the bin spacing.
        for delta in (5e3, 10e3, 2.5e3):
            n = int(2e6 / delta)
            p = flat_trace(n)
            cp = ac.channel_power(p, 900e6, delta, 900.5e6, 901.5e6 - delta, 10e3)
            self.assertAlmostEqual(cp, -80.0, delta=0.1)

    def test_obw_finds_the_carrier_not_the_window(self):
        delta = 10e3
        p = flat_trace(2001, -130.0)
        f = ac.freqs_hz(900e6, delta, p.size)
        p[(f >= 905e6) & (f < 906e6)] = -60.0        # 1 MHz flat carrier
        w, lo, hi = ac.occupied_bandwidth(p, 900e6, delta, 902e6, 909e6, 99.0)
        self.assertAlmostEqual(w / 1e6, 1.0, delta=0.03)
        self.assertAlmostEqual(lo / 1e6, 905.0, delta=0.02)

    def test_measure_result_with_acpr(self):
        delta = 10e3
        p = flat_trace(2001, -120.0)
        f = ac.freqs_hz(900e6, delta, p.size)
        p[(f >= 909.5e6) & (f <= 910.5e6)] = -60.0
        p[(f >= 910.5e6) & (f <= 911.5e6)] = -90.0    # upper neighbour leakage 30 dB down
        params, errors = ac.validate_measure({'low_mhz': 909.5, 'high_mhz': 910.5, 'adjacent_offset_mhz': 1,
                                              'adjacent_width_mhz': 1, 'acpr_limit_dbc': -45})
        self.assertEqual(errors, [])
        r = ac.measure_result(params, 900e6, delta, p, {'rbw_khz': 20})
        self.assertAlmostEqual(r['peak_dbm'], -60.0)
        lower, upper = r['acpr']
        self.assertAlmostEqual(upper['dbc'], -30.0, delta=0.5)
        self.assertLess(lower['dbc'], -55)
        self.assertFalse(upper['pass'])
        self.assertTrue(lower['pass'])
        self.assertFalse(r['acpr_pass'])
        self.assertAlmostEqual(r['noise_floor_dbm'], -120.0, delta=0.1)

    def test_ace_cross_check_picks_carrier_in_channel(self):
        params, _ = ac.validate_measure({'low_mhz': 909, 'high_mhz': 911})
        carriers = [{'transformedCarrier': {'centerFrequency': 905e6, 'bandPower': -50, 'span': 1e6}},
                    {'transformedCarrier': {'centerFrequency': 910e6, 'bandPower': -62.5, 'span': 1e6}}]
        r = ac.measure_result(params, 900e6, 10e3, flat_trace(), {'rbw_khz': 20}, carriers)
        self.assertEqual(r['ace']['band_power_dbm'], -62.5)


class ValidationTests(unittest.TestCase):
    def test_settings(self):
        errors = []
        s = ac.validate_settings({'detector': 'Peak', 'rbw_khz': '30', 'attenuation_db': 10, 'averages': 20}, errors)
        self.assertEqual(errors, [])
        o = ac.overrides(s)
        self.assertEqual(o['hardware']['detectorMode'], 'Peak')
        self.assertEqual(o['client']['rbwMode'], 'Manual')
        self.assertAlmostEqual(o['hardware']['rbw']['freq'], 0.03)
        self.assertFalse(o['hardware']['autoAttenuation'])
        errors = []
        ac.validate_settings({'detector': 'RMS', 'rbw_khz': 99999, 'attenuation_db': 60, 'averages': 0}, errors)
        self.assertEqual(len(errors), 4)

    def test_auto_settings_leave_rbw_alone(self):
        o = ac.overrides(ac.validate_settings({}, []))
        self.assertEqual(o['client'], {})
        self.assertNotIn('rbw', o['hardware'])
        self.assertNotIn('autoAttenuation', o['hardware'])

    def test_jobs(self):
        job, errors = ac.validate_job({'kind': 'ace', 'params': {'low_mhz': 700, 'high_mhz': 760}})
        self.assertEqual(errors, [])
        self.assertEqual(job['params']['span_hz'], 60e6)
        _, errors = ac.validate_job({'kind': 'nope'})
        self.assertTrue(errors)
        _, errors = ac.validate_job({'kind': 'measure', 'params': {'low_mhz': 100, 'high_mhz': 190}})
        self.assertTrue(errors)    # channel too wide to leave room for its surroundings

    def test_echoed(self):
        u = ac.echoed({'hardware': {'detectorMode': 'Normal', 'rbw': {'freq': 0.06, 'units': 'MHz'},
                                    'attenuation': 0, 'autoAttenuation': True}, 'client': {'rbwMode': 'Auto'}})
        self.assertAlmostEqual(u['rbw_khz'], 60.0)
        self.assertEqual(u['rbw_mode'], 'Auto')


class MaskTests(unittest.TestCase):
    def test_validate_and_evaluate(self):
        masks, errors = ac.validate_masks({'masks': [{'name': 'ISM', 'low_mhz': 902, 'high_mhz': 928, 'flat_dbm': -70}]})
        self.assertEqual(errors, [])
        m = masks[0]
        self.assertEqual(m['limit'], [[902, -70], [928, -70]])
        p = flat_trace(1001, -95)
        ok = ac.evaluate_mask(m, 902e6, 26e3, p)
        self.assertFalse(ok['breach'])
        self.assertAlmostEqual(ok['worst_margin_db'], -25)
        p[500] = -60
        bad = ac.evaluate_mask(m, 902e6, 26e3, p)
        self.assertTrue(bad['breach'])
        self.assertAlmostEqual(bad['worst_mhz'], 915.0, delta=0.03)
        self.assertAlmostEqual(bad['worst_margin_db'], 10)

    def test_sloped_limit_interpolates(self):
        lim = [[900, -80], [910, -60]]
        self.assertAlmostEqual(float(ac.limit_at(lim, 905)), -70)

    def test_learn_limit_covers_the_maxhold(self):
        hold = flat_trace(1001, -95)
        hold[300] = -50
        lim = ac.learn_limit(hold, 900e6, 10e3, 900, 910, 6)
        self.assertGreaterEqual(len(lim), 2)
        m = {'low_mhz': 900, 'high_mhz': 910, 'limit': lim}
        self.assertFalse(ac.evaluate_mask(m, 900e6, 10e3, hold)['breach'])
        self.assertAlmostEqual(ac.evaluate_mask(m, 900e6, 10e3, hold)['worst_margin_db'], -6, delta=0.1)

    def test_bad_masks(self):
        _, errors = ac.validate_masks({'masks': [{'low_mhz': 902, 'high_mhz': 928}]})
        self.assertTrue(any('limit' in e for e in errors))
        _, errors = ac.validate_masks({'masks': [{'id': 'a', 'low_mhz': 1, 'high_mhz': 2, 'flat_dbm': 0}]})
        self.assertTrue(errors)


class OccupancyTests(unittest.TestCase):
    def test_counts_and_view(self):
        path = os.path.join(tempfile.mkdtemp(), 'occ.json')
        occ = ac.Occupancy(path)
        n = 8001
        median = np.full(n, -100.0)
        for i in range(10):
            p = np.full(n, -100.0)
            if i < 3:
                p[4000] = -60.0          # busy 3 of 10 sweeps
            occ.add(5e6, 840e3, p, median, -100.0, now=1_800_000_000 + i)
        occ.save(0)
        view = ac.occupancy_view(ac.sc.read_json(path))
        col = int(round((5e6 + 4000 * 840e3 - view['grid']['start_mhz'] * 1e6) / (view['grid']['step_mhz'] * 1e6)))
        self.assertAlmostEqual(view['overall'][col], 0.3, delta=0.001)
        self.assertEqual(sum(h['n'] for h in view['hours']), 10)
        bands = ac.busiest_bands(view['overall'], view['grid'], min_frac=0.2)
        self.assertEqual(len(bands), 1)

    def test_grid_change_resets(self):
        occ = ac.Occupancy(os.path.join(tempfile.mkdtemp(), 'occ.json'))
        occ.add(5e6, 840e3, np.full(8001, -100.0), None, -100.0, now=1_800_000_000)
        occ.add(5e6, 840e3, np.full(4001, -100.0), None, -100.0, now=1_800_000_001)
        self.assertEqual(sum(e['n'] for e in occ.doc['days'].values()), 1)


class CarrierAndHealthTests(unittest.TestCase):
    def test_carriers(self):
        cs, errors = ac.validate_carriers({'carriers': [{'name': 'Sat 1', 'settings': {'frequency_mhz': 1550}}]})
        self.assertEqual(errors, [])
        self.assertEqual(cs[0]['min_snr_db'], 8.0)
        self.assertEqual(ac.carrier_status({}, {'lock': True, 'snr_db': 12}, 8), 'ok')
        self.assertEqual(ac.carrier_status({}, {'lock': True, 'snr_db': 5}, 8), 'low_snr')
        self.assertEqual(ac.carrier_status({}, {'lock': False, 'snr_db': 15}, 8), 'no_lock')
        _, errors = ac.validate_carriers({'carriers': [{'settings': {'frequency_mhz': 1550}, 'interval_s': 5}]})
        self.assertTrue(errors)

    def test_health(self):
        status = {'deviceHealth': {'healthStatus': 'Info', 'value': 'Failed'},
                  'hardware': {'temperatures': [{'name': 'RF', 'temperature': {'value': 60, 'healthStatus': 'Good'},
                                                 'lowTemperature': 0, 'highTemperature': 70}],
                               'voltages': [{'name': '12V', 'voltage': {'value': 11.7, 'healthStatus': 'Warning'}}],
                               'clockSource': {'source': {'value': 'INTERNAL'}}},
                  'time': {'stratum': {'healthStatus': 'Failed', 'value': 16}},
                  'licence': {'switchPorts': 1}, 'unit': {'modelIdentifier': 'X'}, 'uptime': '100.5'}
        h = ac.health_from_status(status)
        self.assertEqual(h['clock']['source'], 'INTERNAL')
        self.assertEqual(h['licence']['switch_ports'], 1)
        self.assertEqual(len(h['problems']), 2)
        self.assertEqual(h['uptime_s'], 100.5)


if __name__ == '__main__':
    unittest.main()
