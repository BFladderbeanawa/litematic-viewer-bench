import unittest

from bench_suite import schedule, summarize_runs


class RoundStatistics(unittest.TestCase):
    def run_data(self, ms):
        return dict(status='OK', backend='D3D12', dda=False, load_ms=500, frame_ms=ms,
                    peak_ws_mib=450, peak_pb_mib=600, peak_vram_mib=250)

    def test_outlier_is_preserved_but_does_not_dominate(self):
        runs = [self.run_data(t) for t in (12, 250, 11)]
        result = summarize_runs(runs, 3)
        self.assertEqual(result['frame_ms'], 12)
        self.assertEqual(result['score'], runs[0]['score'])
        self.assertEqual(result['variability']['frame_ms']['max'], 250)
        self.assertEqual(result['variability']['frame_ms']['mad'], 1)

    def test_no_partial_ranking_or_mixing_backends(self):
        runs = [self.run_data(12), self.run_data(10)]
        self.assertIsNone(summarize_runs(runs, 3)['score'])
        runs.append(dict(self.run_data(1), backend='cpu', cpu_usage_pct=50))
        self.assertIsNone(summarize_runs(runs, 3)['score'])
        runs[2] = dict(self.run_data(1), dda=True)
        self.assertIsNone(summarize_runs(runs, 3)['score'])
        runs[2] = dict(status='HUD_PENDING')
        self.assertIsNone(summarize_runs(runs, 3)['score'])
        runs[2] = dict(status='TIMEOUT')
        result = summarize_runs(runs, 3)
        self.assertEqual(result['variability']['score']['min'], 0)
        self.assertEqual(result['successful_runs'], 2)
        self.assertEqual(result['frame_ms'], 11)

    def test_rotation_preserves_all_pairings(self):
        viewers = ['raxhine', 'blockscope', 'tuffviewer']
        plan = list(schedule(viewers, 3))
        groups = [[(v, n) for i, v, n, _ in plan if i == r] for r in (1, 2, 3)]
        self.assertEqual([group[0][0] for group in groups], viewers)
        self.assertEqual(len({group[0][1] for group in groups}), 3)
        for group in groups:
            self.assertEqual(len(set(group)), 15)
            self.assertCountEqual(group, groups[0])
