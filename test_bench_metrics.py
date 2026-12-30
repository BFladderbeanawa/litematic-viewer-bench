import unittest

from bench_metrics import compute_score


class TimingScoring(unittest.TestCase):
    def test_only_load_and_frame_times_count(self):
        # Half of the loading points and a quarter of the frame points.
        for backend in ('cpu', 'gpu', 'Vulkan', 'D3D12'):
            row = dict(status='OK', backend=backend, load_ms=1000, frame_ms=50)
            self.assertEqual(compute_score(row), 325)
            for key in ('peak_pb_mib', 'peak_ws_mib', 'peak_vram_mib', 'cpu_usage_pct',
                        'cpu_time_s', 'cpu_ms', 'gpu_ms', 'first_frame_ms', 'low_1pct_fps'):
                for value in (0, 100, 99999, None, float('nan')):
                    with self.subTest(backend=backend, key=key, value=value):
                        self.assertEqual(compute_score({**row, key: value}), 325)

    def test_invalid_timings_do_not_rank(self):
        row = dict(status='OK', backend='cpu', load_ms=1000, frame_ms=1000 / 60)
        self.assertEqual(compute_score(row), 500)
        for key in ('load_ms', 'frame_ms'):
            for value in (None, 0, -1, float('nan'), float('inf')):
                self.assertIsNone(compute_score({**row, key: value}))

    def test_incomplete_measurements_and_failures(self):
        self.assertIsNone(compute_score(dict(status='OK', backend='auto', load_ms=10, frame_ms=10)))
        self.assertIsNone(compute_score(dict(status='HUD_PENDING')))
        self.assertEqual(compute_score(dict(status='TIMEOUT')), 0)
