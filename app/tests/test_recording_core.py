"""Band recordings: validation, writing, reading back. Run: python -m unittest discover tests"""
import base64
import os
import sys
import tempfile
import unittest

import numpy as np

os.environ.setdefault('SPECTRUM_DIR', tempfile.mkdtemp(prefix='rec_'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import recording_core as rc  # noqa: E402
import waterfall_core as wf  # noqa: E402


def params(**over):
    raw = {'low_mhz': 902, 'high_mhz': 928, 'points': 501, 'averages': 2, 'max_minutes': 10}
    raw.update(over)
    p, errors = rc.validate_params(raw)
    assert not errors, errors
    return p


class ValidateTests(unittest.TestCase):
    def test_low_high_and_defaults(self):
        p, errors = rc.validate_params({'low_mhz': '928', 'high_mhz': 902})
        self.assertEqual(errors, [])
        self.assertEqual((p['low_mhz'], p['high_mhz']), (902, 928))
        self.assertEqual(p['center_hz'], 915e6)
        self.assertEqual(p['span_hz'], 26e6)
        self.assertEqual(p['points'], rc.DEFAULT_PARAMS['points'])
        self.assertEqual(p['name'], '902-928 MHz')

    def test_center_span(self):
        p, errors = rc.validate_params({'center_mhz': 100, 'span_mhz': 2})
        self.assertEqual(errors, [])
        self.assertEqual((p['low_mhz'], p['high_mhz']), (99, 101))

    def test_rejects_bad_values(self):
        _, errors = rc.validate_params({'low_mhz': 100, 'high_mhz': 400})
        self.assertTrue(any('wide' in e for e in errors))
        _, errors = rc.validate_params({'low_mhz': 1, 'high_mhz': 3})
        self.assertTrue(any('within' in e for e in errors))
        _, errors = rc.validate_params({'low_mhz': 900, 'high_mhz': 910, 'points': 777})
        self.assertTrue(any('Points' in e for e in errors))
        _, errors = rc.validate_params({'low_mhz': 900, 'high_mhz': 910, 'interval_s': 0.01})
        self.assertTrue(any('Interval' in e for e in errors))
        _, errors = rc.validate_params({'low_mhz': 900, 'high_mhz': 910, 'max_minutes': 0})
        self.assertTrue(any('Stop after' in e for e in errors))
        _, errors = rc.validate_params({'low_mhz': 'x', 'high_mhz': 910})
        self.assertTrue(errors)
        _, errors = rc.validate_params({'low_mhz': 'nan', 'high_mhz': 910})
        self.assertTrue(errors)


class RecorderTests(unittest.TestCase):
    def make(self, **over):
        rid = rc.new_id()
        return rc.Recorder(rid, params(**over), 'test', 1000.0)

    def test_write_read_round_trip(self):
        r = self.make()
        p = np.linspace(-110, -20, 501)
        for i in range(5):
            self.assertTrue(r.add(1000.0 + i * 0.25, 902e6, 52e3, p + i))
        meta = rc.load_meta(r.id)
        self.assertEqual(meta['n'], 501)
        self.assertEqual(rc.row_count(meta), 5)
        rows = rc.read_rows(meta, 1, 2)
        self.assertEqual(len(rows), 2)
        self.assertAlmostEqual(float(rows[0]['t']), 1000.25)
        self.assertTrue(np.allclose(rows[1]['p'] / rc.CENTI, p + 2, atol=0.006))
        self.assertTrue(np.allclose(rc.read_times(meta), [1000, 1000.25, 1000.5, 1000.75, 1001]))
        self.assertEqual(len(rc.read_rows(meta, 4, 10)), 1)
        self.assertEqual(len(rc.read_rows(meta, 9, 10)), 0)

    def test_grid_change_is_refused(self):
        r = self.make()
        self.assertTrue(r.add(1.0, 902e6, 52e3, np.zeros(501)))
        self.assertFalse(r.add(2.0, 902e6, 52e3, np.zeros(400)))
        self.assertFalse(r.add(2.0, 903e6, 52e3, np.zeros(501)))
        self.assertEqual(r.rows, 1)

    def test_torn_last_row_is_ignored(self):
        r = self.make()
        r.add(1.0, 902e6, 52e3, np.zeros(501))
        with open(rc.data_path(r.id), 'ab') as f:
            f.write(b'\x00' * 17)
        self.assertEqual(rc.row_count(rc.load_meta(r.id)), 1)

    def test_finish_keeps_a_rename_made_meanwhile(self):
        r = self.make()
        r.add(1.0, 902e6, 52e3, np.zeros(501))
        meta = rc.load_meta(r.id)
        meta['name'] = 'Renamed'
        rc.sc.write_json_atomic(rc.meta_path(r.id), meta)
        done = r.finish('Stopped', 1010.0)
        self.assertEqual(done['name'], 'Renamed')
        self.assertEqual(rc.load_meta(r.id)['end_reason'], 'Stopped')
        pub = rc.public_meta(rc.load_meta(r.id))
        self.assertFalse(pub['active'])
        self.assertEqual(pub['rows'], 1)
        self.assertEqual(pub['duration_s'], 10.0)

    def test_should_stop_on_duration(self):
        r = self.make(max_minutes=1)
        self.assertIsNone(r.should_stop(1030.0))
        self.assertIn('duration', r.should_stop(1061.0))

    def test_wait_and_fast(self):
        r = self.make()
        self.assertTrue(r.fast)
        r.last_sweep_at = 100.0
        self.assertAlmostEqual(r.wait_s(100.05), rc.MIN_INTERVAL_S - 0.05)
        slow = self.make(interval_s=10)
        self.assertFalse(slow.fast)
        slow.last_sweep_at = 100.0
        self.assertAlmostEqual(slow.wait_s(104.0), 6.0)

    def test_orphan_is_closed_at_its_last_row(self):
        r = self.make()
        r.add(1005.0, 902e6, 52e3, np.zeros(501))
        r.add(1007.5, 902e6, 52e3, np.zeros(501))
        closed = rc.finalize_orphans()
        self.assertIn(r.id, closed)
        meta = rc.load_meta(r.id)
        self.assertEqual(meta['ended_epoch'], 1007.5)
        self.assertIn('Interrupted', meta['end_reason'])
        self.assertNotIn(r.id, rc.finalize_orphans())

    def test_wire_rows_decode_like_waterfall_rows(self):
        r = self.make()
        p = np.full(501, -90.0)
        p[100] = -30.0
        r.add(1.0, 902e6, 52e3, p)
        meta = rc.load_meta(r.id)
        row = rc.wire_rows(meta, rc.read_rows(meta, 0, 1), 0)[0]
        self.assertEqual(row['seq'], 1)
        q = np.frombuffer(base64.b64decode(row['d']), dtype=np.uint8)
        self.assertEqual(q.size, 501)
        self.assertAlmostEqual(float(wf.dequantize(q[100])), -30.0, delta=wf.QUANT_STEP_DB)

    def test_overview_pools_time_and_frequency(self):
        r = self.make(points=1001)
        base = np.full(1001, -95.0)
        for i in range(100):
            p = base.copy()
            if i == 37:
                p[500] = -25.0             # one short burst must still show
            r.add(1000.0 + i, 902e6, 26e3, p)
        meta = rc.load_meta(r.id)
        ov = rc.overview(meta, 10)
        self.assertEqual(len(ov['rows']), 10)
        self.assertLessEqual(ov['cols'], rc.OVERVIEW_COLS)
        peaks = [wf.dequantize(np.frombuffer(base64.b64decode(b), dtype=np.uint8)).max() for b in ov['rows']]
        self.assertAlmostEqual(peaks[3], -25.0, delta=wf.QUANT_STEP_DB)
        self.assertAlmostEqual(peaks[0], -95.0, delta=wf.QUANT_STEP_DB)

    def test_overview_marks_gaps(self):
        r = self.make()
        r.add(0.0, 902e6, 52e3, np.zeros(501))
        r.add(100.0, 902e6, 52e3, np.zeros(501))
        ov = rc.overview(rc.load_meta(r.id), 10)
        self.assertIsNotNone(ov['rows'][0])
        self.assertIsNone(ov['rows'][5])
        self.assertIsNotNone(ov['rows'][9])

    def test_csv(self):
        r = self.make()
        r.add(1700000000.0, 902e6, 52e3, np.full(501, -80.5))
        lines = ''.join(rc.csv_lines(rc.load_meta(r.id))).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith('time_utc,epoch_s,902.000000,'))
        self.assertEqual(len(lines[1].split(',')), 2 + 501)
        self.assertTrue(lines[1].endswith(',-80.50'))

    def test_list_newest_first(self):
        a = rc.Recorder('rec-20260101-000000-aaaa', params(), 't', 1.0)
        b = rc.Recorder('rec-20260101-000001-bbbb', params(), 't', 2.0)
        ids = [m['id'] for m in rc.list_recordings()]
        self.assertLess(ids.index(b.id), ids.index(a.id))

    def test_load_meta_rejects_bad_ids(self):
        self.assertIsNone(rc.load_meta('../spectrum'))
        self.assertIsNone(rc.load_meta('rec-x'))


if __name__ == '__main__':
    unittest.main()
