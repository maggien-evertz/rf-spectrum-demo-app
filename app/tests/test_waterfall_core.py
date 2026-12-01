"""Waterfall buffer, quantization and focus validation. Run: python -m unittest discover tests"""
import base64
import os
import sys
import tempfile
import time
import unittest

import numpy as np

os.environ.setdefault('SPECTRUM_DIR', tempfile.mkdtemp(prefix='wf_'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import spectrum_core as sc  # noqa: E402
import waterfall_core as wf  # noqa: E402


def decode(row):
    return wf.dequantize(np.frombuffer(base64.b64decode(row['d']), dtype=np.uint8))


class QuantTests(unittest.TestCase):
    def test_round_trip_within_half_a_step(self):
        p = np.array([-150.0, -93.3, -28.0, 0.0, 10.0])
        self.assertTrue(np.all(np.abs(wf.dequantize(wf.quantize(p)) - p) <= wf.QUANT_STEP_DB / 2 + 1e-9))

    def test_out_of_range_clips(self):
        q = wf.quantize([-500.0, 99.0, float('-inf'), float('nan')])
        self.assertEqual(list(q), [0, 255, 0, 0])


class BufferTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), 'wf.json')

    def test_full_stream_pools_to_columns_and_keeps_peaks(self):
        buf = wf.WaterfallBuffer(self.path, 10, cols=1000)
        p = np.full(8001, -95.0, dtype=np.float32)
        p[4321] = -30.0                      # a one-bin carrier must survive pooling
        row = buf.add(1.5e6, 841062.5, p, t=1.0)
        self.assertLessEqual(row['n'], 1000)
        vals = decode(row)
        self.assertAlmostEqual(vals.max(), -30.0, delta=0.5)
        col = int(np.argmax(vals))
        self.assertAlmostEqual(row['start_mhz'] + col * row['step_mhz'], (1.5e6 + 4321 * 841062.5) / 1e6,
                               delta=row['step_mhz'])

    def test_rolls_and_persists_seq_across_restart(self):
        buf = wf.WaterfallBuffer(self.path, 5)
        for i in range(8):
            buf.add(100e6, 1e3, np.full(11, -90.0), t=i)
        self.assertEqual([r['seq'] for r in buf.rows], [4, 5, 6, 7, 8])
        buf.save()
        again = wf.WaterfallBuffer(self.path, 5)
        self.assertEqual(again.seq, 8)
        self.assertEqual(again.add(100e6, 1e3, np.full(11, -90.0))['seq'], 9)

    def test_grid_change_clears(self):
        buf = wf.WaterfallBuffer(self.path, 50)
        buf.add(100e6, 1e3, np.full(11, -90.0))
        buf.add(100e6, 1e3, np.full(11, -90.0))
        buf.add(200e6, 1e3, np.full(11, -90.0))
        self.assertEqual(len(buf.rows), 1)
        self.assertEqual(buf.rows[0]['seq'], 3)

    def test_save_is_throttled(self):
        buf = wf.WaterfallBuffer(self.path, 50)
        buf.add(100e6, 1e3, np.full(11, -90.0))
        self.assertTrue(buf.save(min_interval=10))
        buf.add(100e6, 1e3, np.full(11, -90.0))
        self.assertFalse(buf.save(min_interval=10))
        self.assertTrue(buf.save())


class TailTests(unittest.TestCase):
    """History file rewritten rarely, tail file every sweep; readers merge them."""

    def setUp(self):
        d = tempfile.mkdtemp()
        self.path = os.path.join(d, 'wf.json')
        self.tail = os.path.join(d, 'wf_tail.json')

    def buf(self):
        return wf.WaterfallBuffer(self.path, 20, tail_path=self.tail, tail_rows=4)

    def merged(self):
        return wf.merge_tail(sc.read_json(self.path), sc.read_json(self.tail))

    def test_rows_after_last_history_save_come_from_tail(self):
        b = self.buf()
        for _ in range(5):
            b.add(100e6, 1e3, np.full(11, -90.0))
        b.save()
        for _ in range(3):
            b.add(100e6, 1e3, np.full(11, -90.0))
            b.save_tail()
        self.assertEqual([r['seq'] for r in sc.read_json(self.path)['rows']], [1, 2, 3, 4, 5])
        self.assertEqual([r['seq'] for r in self.merged()['rows']], list(range(1, 9)))

    def test_restart_resumes_from_merged_rows(self):
        b = self.buf()
        for _ in range(5):
            b.add(100e6, 1e3, np.full(11, -90.0))
        b.save()
        b.add(100e6, 1e3, np.full(11, -90.0))
        b.save_tail()
        again = self.buf()
        self.assertEqual(again.seq, 6)
        self.assertEqual([r['seq'] for r in again.rows], [1, 2, 3, 4, 5, 6])

    def test_stale_history_on_old_grid_is_dropped(self):
        b = self.buf()
        for _ in range(3):
            b.add(100e6, 1e3, np.full(11, -90.0))
        b.save()
        b.add(200e6, 1e3, np.full(11, -90.0))      # grid change clears the buffer
        b.save_tail()
        self.assertEqual([r['seq'] for r in self.merged()['rows']], [4])

    def test_gap_between_history_and_tail_keeps_tail_only(self):
        b = self.buf()
        b.add(100e6, 1e3, np.full(11, -90.0))
        b.save()
        for _ in range(6):                          # more than tail_rows since the save
            b.add(100e6, 1e3, np.full(11, -90.0))
        b.save_tail()
        self.assertEqual([r['seq'] for r in self.merged()['rows']], [4, 5, 6, 7])

    def test_no_tail_file_returns_history(self):
        b = wf.WaterfallBuffer(self.path, 20)
        b.add(100e6, 1e3, np.full(11, -90.0))
        b.save()
        self.assertEqual(wf.merge_tail(sc.read_json(self.path), None)['rows'][0]['seq'], 1)


class SinceTests(unittest.TestCase):
    DOC = {'rows': [{'seq': s} for s in range(10, 21)]}

    def test_incremental(self):
        rows, reset = wf.rows_since(self.DOC, 18)
        self.assertEqual(([r['seq'] for r in rows], reset), ([19, 20], False))

    def test_up_to_date(self):
        self.assertEqual(wf.rows_since(self.DOC, 20), ([], False))

    def test_first_call_and_fallen_behind_and_buffer_reset(self):
        for since in (None, 3, 25):
            rows, reset = wf.rows_since(self.DOC, since)
            self.assertTrue(reset)
            self.assertEqual(len(rows), 11)

    def test_empty_buffer_resets_a_client_that_had_rows(self):
        self.assertEqual(wf.rows_since({'rows': []}, 7), ([], True))
        self.assertEqual(wf.rows_since(None, None), ([], False))


class FocusTests(unittest.TestCase):
    def test_low_high_and_center_span(self):
        (c, s), errors = wf.validate_focus({'low_mhz': 930, 'high_mhz': 900})
        self.assertEqual(errors, [])
        self.assertAlmostEqual(c, 915e6)
        self.assertAlmostEqual(s, 30e6)
        (c, s), errors = wf.validate_focus({'center_mhz': 2440, 'span_mhz': 100})
        self.assertEqual(errors, [])

    def test_limits(self):
        self.assertTrue(wf.validate_focus({'center_mhz': 1000, 'span_mhz': 500})[1])
        self.assertTrue(wf.validate_focus({'low_mhz': 1, 'high_mhz': 20})[1])
        self.assertTrue(wf.validate_focus({'center_mhz': 'x', 'span_mhz': 1})[1])

    def test_request_expiry(self):
        sc.write_json_atomic(wf.FOCUS_REQUEST_PATH, {'center_hz': 915e6, 'span_hz': 30e6,
                                                     'expires_epoch': time.time() + 30})
        self.assertIsNotNone(wf.read_focus_request())
        self.assertIsNone(wf.read_focus_request(now=time.time() + 60))
        self.assertEqual(wf.public_focus(wf.read_focus_request())['low_mhz'], 900.0)


if __name__ == '__main__':
    unittest.main()
