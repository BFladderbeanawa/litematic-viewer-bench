"""Run from the workspace with python -m tools.profile_viewers."""
import argparse
from datetime import datetime
import json
import shutil
import subprocess

from bench_suite import HEAVY_SCENARIOS, SCENARIOS, SUITE_DIR, _blockscope_batch, run_raxhine
from .frame_profile import duration_profile, write_profile


def raxhine_tracks(result, frames):
    rows = result['native_frames']
    if len(rows) != frames - 1:
        raise ValueError(f'incomplete orbit: expected {frames - 1} intervals, got {len(rows)}')
    # These clocks need not describe disjoint work, or even the same frame.
    # In particular last_gpu_ms is the last available result, not a swap fence.
    tracks = {}
    for suffix, field, label in [('', 'interval_ms', 'swap interval (wall time)'),
                                 ('.render', 'render_cpu_ms', 'reported render CPU duration'),
                                 ('.gpu', 'last_gpu_ms', 'last reported GPU duration'),
                                 ('.sync', 'sync_ms', 'reported synchronization duration')]:
        if suffix and not any(row[field] > 0 for row in rows):
            print(f'{field}: no positive readings; raw values retained in JSON')
            continue
        # Keep unavailable GPU readings in JSON without inventing a duration.
        spans = (((f'{field} / orbit #{i}',), row[field]) for i, row in enumerate(rows, 1)
                 if field != 'last_gpu_ms' or row[field] > 0)
        tracks[suffix] = duration_profile(f'RaXhine {label} ({result["backend"]})', spans)
    return tracks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--viewer', choices=['raxhine', 'blockscope'], required=True)
    sources = dict(SCENARIOS + HEAVY_SCENARIOS)
    parser.add_argument('--scene', choices=sources, default='S4_EntityLayers')
    parser.add_argument('--frames', type=int, default=201, help='RaXhine frames including initial swap')
    parser.add_argument('--timeout-seconds', type=int, default=120)
    parser.add_argument('--open-profile', action='store_true')
    args = parser.parse_args()
    if not 2 <= args.frames <= 10001 or args.timeout_seconds < 1:
        parser.error('expected 2..10001 frames and a positive timeout')
    source = sources[args.scene]
    if args.viewer == 'raxhine':
        mode = 'rasterized' if args.scene.startswith('S3_') else None
        result = run_raxhine(source, frames=args.frames, timeout_s=args.timeout_seconds,
                             render_mode=mode, profile=True)
        semantics = ('Swap intervals, render CPU, last available GPU and sync are independent duration '
                     'tracks. Do not add them. Orbit numbers identify the reporting swap.')
    else:
        # The CLI reports only statistics per batch. One iteration gives exact
        # durations in execution order, without replaying a mean as fake frames.
        result = _blockscope_batch(source, 1, args.timeout_seconds, profile=True)
        semantics = ('One offscreen image: measured parse, mesh, render and PNG wall time only. '
                     'Excludes material loading and process startup; no Present.')
    if result['status'] != 'OK':
        raise RuntimeError(f'{args.viewer}: {result["status"]}')
    if args.viewer == 'raxhine':
        profiles = raxhine_tracks(result, args.frames)
    else:
        if result['iterations'] != 1:
            raise ValueError('expected a single offscreen render')
        spans = (((name,), ms) for name, ms in result['phases_ms'].items())
        profiles = {'': duration_profile(f'Blockscope offscreen wall time ({result["backend"]})', spans)}

    folder = SUITE_DIR / 'profile'
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    report = folder / f'{args.viewer}_{args.scene}_{stamp}.json'
    semantics += ' Not CPU stack sampling.'
    with report.open('x', encoding='utf-8') as out:
        json.dump(dict(viewer=args.viewer, scene=args.scene, profile_semantics=semantics, result=result),
                  out, indent=2, ensure_ascii=False, allow_nan=False)
    print(semantics)
    print('Report:', report)
    paths = []
    for suffix, profile in profiles.items():
        path = report.with_suffix(suffix + '.cpuprofile')
        write_profile(path, profile)
        paths.append(path)
    if args.open_profile:
        subprocess.run([shutil.which('code.cmd') or 'code.cmd', '--reuse-window', *reversed(paths)], check=True)


if __name__ == '__main__':
    main()
