import unittest

from bench_metrics import compute_score


class BackendScoring(unittest.TestCase):
    def setUp(self):
        self.row = dict(status='OK', load_ms=1000, frame_ms=1000 / 60,
                        peak_pb_mib=1024, peak_ws_mib=1024, peak_vram_mib=512)

    def test_gpu_excludes_cpu_before_validating_and_normalizes(self):
        for backend, dda in [('D3D12', True), ('D3D12', False), ('Vulkan', True), ('gpu', False)]:
            with self.subTest(backend=backend, dda=dda):
                row = dict(self.row, backend=backend, dda=dda)
                self.assertEqual(compute_score(row), 500)
                for value in (None, 0, 100, float('nan')):
                    self.assertEqual(compute_score(dict(row, cpu_usage_pct=value,
                                                        cpu_ms=value, cpu_time_s=value)), 500)
                self.assertIsNone(compute_score(dict(row, peak_ws_mib=None)))
                self.assertIsNone(compute_score(dict(row, peak_vram_mib=None)))

    def test_cpu_requires_and_rewards_lower_usage(self):
        row = dict(self.row, backend='cpu')
        self.assertIsNone(compute_score(row))
        self.assertEqual(compute_score(dict(row, cpu_usage_pct=10)), 500)
        self.assertGreater(compute_score(dict(row, cpu_usage_pct=0)), 500)
        self.assertLess(compute_score(dict(row, cpu_usage_pct=100)), 500)

    def test_unknown_backend_is_not_a_gpu_exemption(self):
        self.assertIsNone(compute_score(dict(self.row, backend='auto', cpu_usage_pct=10)))
        self.assertEqual(compute_score(dict(self.row, status='TIMEOUT')), 0)
