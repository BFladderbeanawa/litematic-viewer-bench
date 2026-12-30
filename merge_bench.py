"""Add the v0.1.4 native Tuff run to a historical HUD leaderboard without rescoring it."""
import argparse
import json
from pathlib import Path

from plot_bench import plot


def merge(baseline, native):
    old, new = (json.loads(p.read_text(encoding='utf-8')) for p in (baseline, native))
    for key in ('formula', 'rounds', 'aggregation', 'logical_cpus', 'sample_period_ms'):
        if old[key] != new[key]:
            raise ValueError(f'incompatible {key}')
    results = old['results']
    history = results['tuffviewer']
    if 'tuffviewer_hud' in results or 'capture_dir' not in old:
        raise ValueError('expected the original HUD leaderboard')
    current = new['results']['tuffviewer']
    if current['average_score'] is None or current['scenarios'].keys() != history['scenarios'].keys():
        raise ValueError('incomplete or mismatched scenes')
    for name, row in current['scenarios'].items():
        runs = row['runs']
        if (row['status'] != 'OK' or len(runs) != new['rounds'] or
                any(r['status'] != 'OK' or r['frame_source'] != 'tuff_native_redraw_v1' or
                    r['viewport'] != '1920x1080' or r['motion_spp'] != 1 or
                    len(r['redraw_samples_ms']) != 200 for r in runs)):
            raise ValueError(f'{name}: expected complete native 1080p runs')
    old['sources'] = {'historical': baseline.name, 'tuffviewer': native.name}
    history['capture_dir'] = old.pop('capture_dir')
    results['tuffviewer_hud'] = history
    current.update(version='0.1.4', motion='orbit', material='1.20.1.jar', vsync=False)
    results['tuffviewer'] = current
    return old


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('native', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.output.suffix != '.json' or args.output.resolve() in (args.baseline.resolve(), args.native.resolve()):
        parser.error('choose a separate JSON output')
    summary = merge(args.baseline, args.native)
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    plot(summary, args.output.with_suffix('.png'))
