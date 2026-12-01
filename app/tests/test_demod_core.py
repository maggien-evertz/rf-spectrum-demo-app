"""Signal analyzer settings, API body and response parsing. Run: python -m unittest discover tests"""
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault('SPECTRUM_DIR', tempfile.mkdtemp(prefix='dm_'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import demod_core as dm  # noqa: E402
import spectrum_core as sc  # noqa: E402

# Shape of the unit's own getStatus (trimmed), as read live from the 7881SA.
STATUS = {'hardware': {'demodulator': {'configuration': {
    'channelCount': 1, 'maximumFrequency': 6730000000.0, 'minimumFrequency': 1500000.0,
    'maximumScramblingCode': 262142, 'maximumSymbolRate': 45000000,
    'modulationCodings': ['DVB-S QPSK-1/2', 'DVB-S QPSK-3/4', 'DSS QPSK-1/2',
                          'DVB-S2 QPSK-1/2', 'DVB-S2 8PSK-3/5', 'DVB-S2 16APSK-2/3'],
    'modulationStandards': ['DVB-S', 'DVB-S2', 'DVB-S2X', 'DSS']}}}}


class CapabilityTests(unittest.TestCase):
    def test_reads_the_units_status(self):
        caps = dm.capabilities_from_status(STATUS)
        self.assertEqual(caps['min_mhz'], 1.5)
        self.assertEqual(caps['max_mhz'], 6730.0)
        self.assertEqual(caps['max_symbol_rate_msps'], 45.0)
        self.assertIn('DVB-S2X', caps['modulation_standards'])

    def test_no_demodulator_is_none(self):
        self.assertIsNone(dm.capabilities_from_status({'hardware': {}}))
        self.assertIsNone(dm.capabilities_from_status(None))

    def test_modcods_follow_the_standard_and_s2x_borrows_s2(self):
        caps = dm.capabilities_from_status(STATUS)
        self.assertEqual(dm.modcods_for('DVB-S', caps), ['DVB-S QPSK-1/2', 'DVB-S QPSK-3/4'])
        self.assertEqual(dm.modcods_for('DSS', caps), ['DSS QPSK-1/2'])
        self.assertEqual(dm.modcods_for('DVB-S2X', caps), dm.modcods_for('DVB-S2', caps))


class ValidationTests(unittest.TestCase):
    def test_defaults_are_valid(self):
        s, errors = dm.validate_settings({})
        self.assertEqual(errors, [])
        self.assertEqual(s, dm.DEFAULT_SETTINGS)

    def test_good_form(self):
        s, errors = dm.validate_settings({
            'frequency_mhz': '1210.5', 'modulation_standard': 'DVB-S2', 'modcod': 'DVB-S2 8PSK-3/5',
            'symbol_rate_msps': 27.5, 'roll_off': '20', 'scrambling_code': '0', 'frame_length': 'short',
            'pilots': 'enable', 'unknown': 'dropped'})
        self.assertEqual(errors, [])
        self.assertEqual(s['frequency_mhz'], 1210.5)
        self.assertEqual(s['frame_length'], 'SHORT')
        self.assertEqual(s['pilots'], 'ENABLE')
        self.assertNotIn('unknown', s)

    def test_limits(self):
        caps = dm.capabilities_from_status(STATUS)
        for bad, needle in (({'frequency_mhz': 0.5}, 'Frequency'), ({'frequency_mhz': 7000}, 'Frequency'),
                            ({'symbol_rate_msps': 0.5}, 'Symbol rate'), ({'symbol_rate_msps': 46}, 'Symbol rate'),
                            ({'scrambling_code': 262143}, 'Scrambling'), ({'scrambling_code': '1.5'}, 'whole'),
                            ({'roll_off': '12'}, 'roll_off'), ({'frequency_mhz': 'abc'}, 'number'),
                            ({'frequency_mhz': float('nan')}, 'number')):
            _, errors = dm.validate_settings(bad, caps)
            self.assertTrue(any(needle in e for e in errors), (bad, errors))

    def test_modcod_must_match_the_standard(self):
        _, errors = dm.validate_settings({'modulation_standard': 'DVB-S', 'modcod': 'DVB-S2 8PSK-3/5'})
        self.assertTrue(any('not offered' in e for e in errors))
        # Switching standard without naming a coding picks that standard's first.
        s, errors = dm.validate_settings({'modulation_standard': 'DVB-S2'})
        self.assertEqual(errors, [])
        self.assertTrue(s['modcod'].startswith('DVB-S2 '))

    def test_api_body_matches_the_units_gui(self):
        s, _ = dm.validate_settings({'frequency_mhz': 915, 'symbol_rate_msps': 1})
        body = dm.to_api(s)
        self.assertEqual(body['frequencyHz'], 915e6)
        self.assertEqual(body['symbolRateHz'], 1000000)
        self.assertEqual(body['switchPort'], 1)
        self.assertEqual(set(body), {'modulationStandard', 'modCod', 'symbolRateHz', 'rollOff', 'scramblingCode',
                                     'frameLength', 'pilots', 'deleteSync', 'switchPort', 'frequencyHz'})


class ParseTests(unittest.TestCase):
    def test_parses_points_and_measurements(self):
        m, iq = dm.parse_analysis({'iqData': [{'i': 0.123456, 'q': -0.5}, {'i': float('nan'), 'q': 0},
                                              {'i': -1, 'q': 1}],
                                   'lock': True, 'snrDb': 4.4, 'frequencyErrorHz': -77939,
                                   'symbolRateErrorHz': 4, 'badBlocks': 2})
        self.assertEqual(iq, [0.1235, -0.5, -1.0, 1.0])
        self.assertEqual(m['points'], 2)
        self.assertIs(m['lock'], True)
        self.assertEqual(m['snr_db'], 4.4)
        self.assertEqual(m['frequency_error_hz'], -77939)
        self.assertEqual(m['bad_blocks'], 2)
        self.assertNotIn('total_blocks', m)

    def test_missing_fields_are_none(self):
        m, iq = dm.parse_analysis({})
        self.assertEqual(iq, [])
        self.assertIsNone(m['lock'])
        self.assertIsNone(m['snr_db'])

    def test_rejects_non_objects(self):
        with self.assertRaises(ValueError):
            dm.parse_analysis([])


class RequestTests(unittest.TestCase):
    def tearDown(self):
        try:
            os.remove(dm.REQUEST_PATH)
        except FileNotFoundError:
            pass

    def test_request_lapses(self):
        sc.write_json_atomic(dm.REQUEST_PATH, {'settings': dict(dm.DEFAULT_SETTINGS),
                                               'expires_epoch': time.time() + 5})
        self.assertIsNotNone(dm.read_request())
        self.assertIsNone(dm.read_request(now=time.time() + 10))

    def test_missing_or_bad_request(self):
        self.assertIsNone(dm.read_request())
        sc.write_json_atomic(dm.REQUEST_PATH, {'settings': 'x', 'expires_epoch': time.time() + 5})
        self.assertIsNone(dm.read_request())


if __name__ == '__main__':
    unittest.main()
