import argparse
import collections
import contextlib
import json
import hashlib
import math
import os
import pathlib
import re
import statistics
import subprocess
import tempfile
import threading
import time
import winreg as reg

import bench_metrics

ROOT = pathlib.Path(__file__).resolve().parent
SUITE_DIR = ROOT / "bench_suite"
PACK_ZIP = ROOT / "StressColors.zip"

RXHN_EXE = ROOT / "rxhn-win-x64" / "rxhn.exe"
BS_EXE = ROOT / "blockscope-win-x64" / "blockscope-v0.6.1-x86_64-pc-windows-msvc" / "blockscope.exe"
TUFF_EXE = ROOT / 'build-tuff-interactive' / 'tuff' / 'tuff_interactive.exe'
TUFF_JAR = ROOT / 'tuff-deps' / '1.20.1.jar'

SCENARIOS = [
    ("S1_HeteroCity", SUITE_DIR / "S1_HeteroCity.litematic"),
    ("S2_ComplexModels", SUITE_DIR / "S2_ComplexModels.litematic"),
    ("S3_TranslucentDepth", SUITE_DIR / "S3_TranslucentDepth.litematic"),
    ("S4_EntityLayers", SUITE_DIR / "S4_EntityLayers.litematic"),
    ("S5_BlockEntityMix", SUITE_DIR / "S5_BlockEntityMix.litematic"),
]
HEAVY_SCENARIOS = [(f'{name}_Heavy', SUITE_DIR / f'{name}_Heavy.litematic') for name, _ in SCENARIOS]

HUD_DIR = ROOT / 'bench_suite' / 'captures'


@contextlib.contextmanager
def rxhn_settings():
    app_key = r"Software\RaXhine\RaXhine"
    with (
        reg.OpenKey(reg.HKEY_CURRENT_USER, app_key + r"\View", 0, reg.KEY_READ | reg.KEY_SET_VALUE) as view,
        reg.OpenKey(reg.HKEY_CURRENT_USER, app_key + r"\RecentFiles", 0, reg.KEY_READ | reg.KEY_SET_VALUE) as recent,
    ):
        packs, kind = reg.QueryValueEx(view, "resourcePacks")
        files, ft = reg.QueryValueEx(recent, "files")
        saved = {}
        for k in ("ddaMotionPercent", "ddaSamples", "ddaIdleAa"):
            try:
                saved[k] = reg.QueryValueEx(view, k)
            except FileNotFoundError:
                saved[k] = None
        try:
            reg.SetValueEx(view, "resourcePacks", 0, kind, [PACK_ZIP.as_posix()])
            reg.SetValueEx(view, "ddaMotionPercent", 0, reg.REG_DWORD, 100)
            reg.SetValueEx(view, "ddaSamples", 0, reg.REG_DWORD, 16)
            reg.SetValueEx(view, "ddaIdleAa", 0, reg.REG_SZ, "true")
            yield
        finally:
            reg.SetValueEx(view, "resourcePacks", 0, kind, packs)
            reg.SetValueEx(recent, "files", 0, ft, files)
            for k, v in saved.items():
                if v is None:
                    try:
                        reg.DeleteValue(view, k)
                    except FileNotFoundError:
                        pass
                else:
                    reg.SetValueEx(view, k, 0, v[1], v[0])


def run_raxhine(file_path, frames=201, timeout_s=60, render_mode=None, *, profile=False):
    t_open = None
    t_resident = None
    upload_total_ms = None
    mesh_ready_ms = None
    dda_first_swap_ms = None

    with tempfile.TemporaryDirectory() as td, rxhn_settings():
        result_json = pathlib.Path(td) / "bench.json"
        env = dict(
            os.environ,
            QT_FORCE_STDERR_LOGGING="1",
            RXHN_SWAP_DIR=td,
            QT_LOGGING_RULES="qt.qml.*=false",
            RXHN_BENCH_FILE=result_json.as_posix(),
            RXHN_BENCH_FRAMES=str(frames),
            RXHN_BENCH_MOTION="orbit",
            RXHN_BENCH_WIDTH="1920",
            RXHN_BENCH_HEIGHT="1080",
        )
        env.pop('RXHN_RENDER_MODE', None)
        if render_mode:
            env["RXHN_RENDER_MODE"] = render_mode
        cmd = [str(RXHN_EXE), "--no-limits", str(file_path)]
        with bench_metrics.measured(cmd, timeout_s, env=env, cwd=RXHN_EXE.parent,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as monitor:
            app = monitor.app
            def read_log():
                nonlocal t_open, t_resident, upload_total_ms, mesh_ready_ms, dda_first_swap_ms
                for raw in app.stdout:
                    now = time.perf_counter()
                    line = raw.decode("gb18030", "replace").strip()
                    if "Opening file:" in line and t_open is None:
                        t_open = now
                    m = re.search(r"mesh_ready\s+(\d+)\s+ms", line)
                    if m:
                        mesh_ready_ms = float(m.group(1))
                    m = re.search(r"load speed:\s+total=(\d+)\s+ms", line)
                    if m:
                        upload_total_ms = float(m.group(1))
                        t_resident = now
                    m = re.search(r"first frame swapped\s+(\d+)\s+ms", line)
                    if m and dda_first_swap_ms is None:
                        dda_first_swap_ms = round((now - monitor.start) * 1000, 2)
                        if t_resident is None:
                            t_resident = now

            th = threading.Thread(target=read_log, daemon=True)
            th.start()
            monitor.wait()
        th.join()
        result = monitor.result
        if result['status'] != 'OK':
            return result
        if not result_json.exists():
            return dict(result, status='NO_FRAMES')
        data = json.loads(result_json.read_text(encoding='utf-8'))
        # The first row has no previous measured swap to time against.
        rows = data['frames'][1:]
        intervals = [r['interval_ms'] for r in rows]
        if not intervals or min(intervals) <= 0:
            return dict(result, status='NO_FRAMES')
        if t_open is not None and t_resident is not None:
            load_ms = (t_resident - t_open) * 1000
        elif upload_total_ms is not None and mesh_ready_ms is not None:
            load_ms = mesh_ready_ms + upload_total_ms
        else:
            load_ms = None
        frame_ms = statistics.fmean(intervals)
        if profile:
            result['native_frames'] = rows
        return dict(result, load_ms=round(load_ms, 2) if load_ms is not None else None,
                    frame_ms=round(frame_ms, 3), fps=round(1000 / frame_ms, 2),
                    cpu_ms=round(statistics.fmean(r['render_cpu_ms'] for r in rows), 3),
                    gpu_ms=round(statistics.fmean(r['last_gpu_ms'] for r in rows), 3),
                    backend=data.get('backend'), dda=data['dda'],
                    trace_sizes=sorted({f"{r['trace_width']}x{r['trace_height']}" for r in rows}),
                    first_frame_ms=dda_first_swap_ms,
                    first_frame_source='launch_to_dda_swap_log' if dda_first_swap_ms is not None else 'no_swap_event',
                    intervals_ms=intervals, low_1pct_fps=bench_metrics.low_fps(intervals))


def _blockscope_batch(file_path, iterations, timeout_s, *, profile=False):
    cmd = [
        str(BS_EXE),
        "bench",
        str(file_path),
        "--width", "1920",
        "--height", "1080",
        "--supersample", "1",
        "--iterations", str(iterations),
        "--resource-pack", str(PACK_ZIP),
        "--backend", "auto",
        "--greedy-mesh",
        "--force-limits",
        "--json",
    ]
    if file_path.stem.endswith('_Heavy'):
        # Supply the vanilla models, entity textures and font missing from the overlay.
        cmd.extend(['--client-jar', str(TUFF_JAR)])
    with tempfile.TemporaryFile() as out_f:
        with bench_metrics.measured(cmd, timeout_s, cwd=BS_EXE.parent, stdout=out_f, stderr=subprocess.DEVNULL) as monitor:
            monitor.wait()
        result = monitor.result
        if result['status'] != 'OK':
            return result
        out_f.seek(0)
        data = json.load(out_f)
    report = data['renderReport']
    backend = report.get('backendUsed') or data.get('backend')
    if backend == 'cpu' and result['gpu_samples'] >= 2 and not result['gpu_errors'] and not result['gpu_pid_samples']:
        result.update(peak_vram_mib=0, vram_source='cpu_no_pid_in_valid_samples')
    frame_ms = data['renderMs']['mean']
    result.update(load_ms=round(data['parseMs'] + data['meshMs'], 2), frame_ms=round(frame_ms, 3),
                  fps=round(1000 / frame_ms, 2) if frame_ms > 0 else None, backend=backend,
                  iterations=data['iterations'], diagnostics=collections.Counter(d['code'] for d in report['diagnostics']),
                  first_frame_source='offscreen_no_swap')
    result['render_ms'] = data['renderMs']
    result['total_ms'] = data['totalMs']
    if profile:
        result['phases_ms'] = {'Scene parse': data['parseMs'], 'Mesh preparation': data['meshMs'],
                               'Offscreen render': frame_ms, 'PNG encode': data['pngMs']['mean']}
    return result


def _batch_size(batch, timeout_s):
    # totalMs includes PNG encoding but not startup, asset loading or meshing.
    total = batch['total_ms']
    overhead_ms = max(0, batch['wall_s'] * 1000 - batch['iterations'] * total['mean'])
    available_ms = timeout_s * 800 - overhead_ms
    return min(33, max(1, int(available_ms / max(1, total['max']))))


def run_blockscope(file_path, timeout_s=60):
    # Isolate the first render. Reserve 20% of each process timeout for variance.
    batches = []
    remaining = 100
    while remaining:
        count = min(remaining, _batch_size(batches[-1], timeout_s)) if batches else 1
        batch = _blockscope_batch(file_path, count, timeout_s)
        if batch['status'] != 'OK':
            return batch
        if batch['iterations'] != count or (batches and batch['backend'] != batches[0]['backend']):
            return dict(batch, status='INCONSISTENT_BATCH')
        batches.append(batch)
        remaining -= count
    result = batches[0].copy()
    result.pop('total_ms')
    result['batches'] = batches
    result['iterations'] = 100
    for key in ('peak_pb_mib', 'peak_ws_mib', 'peak_vram_mib'):
        values = [b[key] for b in batches]
        result[key] = max(values) if None not in values else None
    for key in ('cpu_time_s', 'wall_s', 'gpu_samples', 'gpu_pid_samples', 'gpu_errors'):
        result[key] = sum(b[key] for b in batches)
    result['vram_source'] = 'batch_max' if result['peak_vram_mib'] is not None else 'unavailable'
    result['cpu_usage_pct'] = round(100 * result['cpu_time_s'] / result['wall_s'] / bench_metrics.LOGICAL_CPUS, 3)
    result['load_ms'] = round(statistics.fmean(b['load_ms'] for b in batches), 2)
    first = result.pop('render_ms')
    result['first_offscreen_ms'] = round(batches[0]['load_ms'] + first['mean'], 2)
    frame_ms = sum(b['render_ms']['mean'] * b['iterations'] for b in batches) / 100
    result['frame_ms'] = round(frame_ms, 3)
    result['fps'] = round(1000 / frame_ms, 2) if frame_ms > 0 else None
    # Exactly 100 renders: the slowest 1% is the maximum of the batch maxima.
    worst = max(b['render_ms']['max'] for b in batches)
    result['offscreen_low_1pct_fps'] = round(1000 / worst, 2) if worst > 0 else None
    return result


def _tuff_timings(data, frames):
    rows = data['frames']
    if (data['viewport'] != '1920x1080' or data['motion_spp'] != 1
            or len(rows) != frames - 1 or not rows):
        raise ValueError('unexpected mode or incomplete orbit')
    stages = [data[k] for k in ('read_ms', 'pack_ms', 'upload_ms')]
    if (not all(math.isfinite(v) and v >= 0 for v in stages) or sum(stages) <= 0
            or not all(math.isfinite(data[k]) and data[k] > 0 for k in ('first_frame_ms', 'open_to_ready_ms'))
            or any(len(row) != 3 or not all(math.isfinite(v) and v > 0 for v in row) for row in rows)):
        raise ValueError('invalid native timings')
    intervals, redraw, gpu = zip(*rows)
    # Keep F3's draw + preview upload boundary for scoring. Present intervals
    # also include the UI and swap-chain pacing; report them separately.
    frame_ms = statistics.fmean(redraw)
    return dict(backend='Vulkan', dda=True, frame_source='tuff_native_redraw_v1',
                viewport=data['viewport'], motion_spp=data['motion_spp'], entity_bvh=data['entity_bvh'],
                entity_count=data['entity_count'], sign_count=data['sign_count'],
                read_ms=stages[0], pack_ms=stages[1], upload_ms=stages[2], load_ms=round(sum(stages), 3),
                open_to_ready_ms=data['open_to_ready_ms'], first_frame_ms=data['first_frame_ms'],
                first_frame_source='launch_to_scene_present', intervals_ms=intervals,
                redraw_samples_ms=redraw, gpu_samples_ms=gpu,
                frame_ms=round(frame_ms, 3), fps=round(1000 / frame_ms, 2),
                low_1pct_fps=bench_metrics.low_fps(redraw),
                present_frame_ms=round(statistics.fmean(intervals), 3),
                present_low_1pct_fps=bench_metrics.low_fps(intervals),
                redraw_ms=round(frame_ms, 3), gpu_ms=round(statistics.fmean(gpu), 3))


def run_tuffviewer(file_path, frames=201, timeout_s=60):
    with tempfile.TemporaryDirectory() as td:
        report = pathlib.Path(td) / 'bench.json'
        env = dict(os.environ, TUFF_BENCH_FILE=str(report), TUFF_BENCH_FRAMES=str(frames))
        cmd = [str(TUFF_EXE), '--jar', str(TUFF_JAR), str(file_path.resolve())]
        with bench_metrics.measured(cmd, timeout_s, cwd=TUFF_EXE.parent, env=env) as monitor:
            monitor.wait()
        result = monitor.result
        if result['status'] != 'OK':
            return result
        if not report.exists():
            return dict(result, status='NO_FRAMES')
        try:
            result.update(_tuff_timings(json.loads(report.read_text(encoding='utf-8')), frames))
        except (KeyError, TypeError, ValueError) as exc:
            return dict(result, status='INVALID_REPORT', report_error=str(exc))
        return result


RUNNERS = {'raxhine': run_raxhine, 'blockscope': run_blockscope, 'tuffviewer': run_tuffviewer}


RUN_METRICS = ('load_ms', 'frame_ms', 'fps', 'peak_pb_mib', 'peak_ws_mib', 'peak_vram_mib',
               'cpu_usage_pct', 'first_frame_ms', 'first_offscreen_ms', 'low_1pct_fps',
               'offscreen_low_1pct_fps', 'gpu_ms', 'cpu_ms', 'present_frame_ms', 'present_low_1pct_fps',
               'open_to_ready_ms', 'score')


def summarize_runs(runs, expected):
    for run in runs:
        run['render_device'] = bench_metrics.render_device(run.get('backend'))
        run['score'] = bench_metrics.compute_score(run)
    measured = [run for run in runs if run['status'] == 'OK']
    summary = dict(runs=runs, run_count=len(runs), successful_runs=len(measured),
                   status='INCOMPLETE_RUNS', score=None, variability={})
    if len(runs) != expected or any(run['score'] is None for run in runs):
        return summary
    if measured:
        first = measured[0]
        for key in ('backend', 'render_device', 'dda', 'trace_sizes', 'viewport', 'motion_spp',
                    'frame_source', 'entity_bvh'):
            if any(run.get(key) != first.get(key) for run in measured):
                summary['status'] = 'INCONSISTENT_MODE'
                return summary
            if key in first:
                summary[key] = first[key]
    summary['status'] = 'OK' if len(measured) == expected else 'RUN_FAILURES'
    for key in RUN_METRICS:
        source = runs if key == 'score' else measured
        values = [run[key] for run in source if run.get(key) is not None and math.isfinite(run[key])]
        if not values:
            continue
        median = statistics.median(values)
        summary[key] = round(median, 2) if key == 'score' else median
        summary['variability'][key] = {
            'count': len(values), 'min': min(values), 'max': max(values),
            'mad': statistics.median(abs(value - median) for value in values),
            'range_pct_of_median': round(100 * (max(values) - min(values)) / median, 2) if median else None,
        }
    return summary


def save(summary, path, scenarios=SCENARIOS):
    for viewer in summary['results'].values():
        scene_rows = viewer['scenarios']
        for name, row in scene_rows.items():
            scene_rows[name] = summarize_runs(row['runs'], summary['rounds'])
        scores = [row['score'] for row in scene_rows.values()]
        viewer['average_score'] = (round(statistics.fmean(scores), 2)
                                   if len(scores) == len(scenarios) and None not in scores else None)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    tmp.replace(path)


def _pending_captures(summary):
    for scene in summary['results']['tuffviewer']['scenarios'].values():
        for run in scene['runs']:
            if run['status'] == 'HUD_PENDING':
                yield run['capture'], run


def import_hud(summary, path):
    readings = json.loads(path.read_text(encoding='utf-8'))
    folder = HUD_DIR / summary['capture_dir']
    for name, row in _pending_captures(summary):
        hud = readings[name]
        digest = hashlib.sha256((folder / f'{name}.png').read_bytes()).hexdigest()
        if digest != row['hud_sha256'] or digest != hud['hud_sha256']:
            raise ValueError(f'{name}: different capture')
        stages = [hud[k] for k in ('read_ms', 'pack_ms', 'upload_ms')]
        if (not all(isinstance(t, (int, float)) and 0 <= t < float('inf') for t in stages)
                or not all(0 < hud[k] < float('inf') for k in ('frame_ms', 'fps', 'gpu_ms'))
                or hud['motion_spp'] != 1 or not hud['viewport']):
            raise ValueError(f'{name}: check F3 timings, viewport and motion')
        if hud['first_scene_verified']:
            first = folder / f'{name}_first.png'
            if not row.get('first_sha256') or hashlib.sha256(first.read_bytes()).hexdigest() != row['first_sha256']:
                raise ValueError(f'{name}: different first frame')
            row.update(first_frame_ms=row['first_candidate_ms'], first_frame_source='launch_to_verified_scene_capture')
        # Full-mode F3 reports Vulkan compute DDA, not the DX11 UI layer.
        row.update({k: hud[k] for k in HUD_FIELDS}, backend='Vulkan', load_ms=sum(stages), status='OK')


HUD_FIELDS = ('read_ms', 'pack_ms', 'upload_ms', 'frame_ms', 'fps', 'gpu_ms', 'viewport', 'motion_spp')


def schedule(viewers, rounds, scenarios=SCENARIOS):
    for index in range(rounds):
        start = index % len(viewers)
        offset = index % len(scenarios)
        for viewer in viewers[start:] + viewers[:start]:
            for name, source in scenarios[offset:] + scenarios[:offset]:
                yield index + 1, viewer, name, source


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('viewers', nargs='*')
    parser.add_argument('--output', type=pathlib.Path)
    parser.add_argument('--rounds', type=int, default=3, help='independent runs per viewer and scene (default: 3)')
    parser.add_argument('--heavy', action='store_true', help='benchmark the generated S1–S5 _Heavy fixtures')
    parser.add_argument('--import-hud', type=pathlib.Path)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error('--rounds must be positive')
    viewers = args.viewers or list(RUNNERS)
    if set(viewers) - RUNNERS.keys() or len(set(viewers)) != len(viewers):
        parser.error('choose distinct viewers: ' + ', '.join(RUNNERS))
    scenarios = HEAVY_SCENARIOS if args.heavy else SCENARIOS
    filename = 'bench_results_heavy' if args.heavy else 'bench_results'
    if len(viewers) != len(RUNNERS):
        filename += '_' + '_'.join(viewers)
    path = args.output or ROOT / (filename + '.json')
    formula = {k: dict(weight=w, reference=r) for k, (w, r) in bench_metrics.FORMULA.items()}
    if args.import_hud:
        summary = json.loads(path.read_text(encoding='utf-8'))
        if summary['formula'] != formula or 'capture_dir' not in summary:
            parser.error('expected matching multi-round results with TuffViewer captures')
        import_hud(summary, args.import_hud)
        save(summary, path)
    else:
        if args.heavy and not all(path.is_file() for _, path in scenarios):
            parser.error('missing fixtures; run: python generate.py bench_suite --heavy-suite')
        summary = dict(formula=formula, rounds=args.rounds, aggregation='median_of_run_scores',
                       logical_cpus=bench_metrics.LOGICAL_CPUS, sample_period_ms=1000 * bench_metrics.PERIOD,
                       results={v: {'scenarios': {}} for v in viewers})
        programs = {'tuffviewer': TUFF_EXE, 'blockscope': BS_EXE, 'raxhine': RXHN_EXE}
        for viewer in viewers:
            with programs[viewer].open('rb') as binary:
                summary['results'][viewer]['exe_sha256'] = hashlib.file_digest(binary, 'sha256').hexdigest()
        if 'blockscope' in viewers:
            summary['results']['blockscope']['version'] = '0.6.1'
        if 'tuffviewer' in viewers or (args.heavy and 'blockscope' in viewers):
            with TUFF_JAR.open('rb') as jar:
                digest = hashlib.file_digest(jar, 'sha256').hexdigest()
            if 'tuffviewer' in viewers:
                summary['results']['tuffviewer']['jar_sha256'] = digest
            if args.heavy and 'blockscope' in viewers:
                summary['results']['blockscope']['jar_sha256'] = digest
        for number, viewer, name, source in schedule(viewers, args.rounds, scenarios):
            opts = {}
            if viewer == 'raxhine' and name.startswith('S3_'):
                opts['render_mode'] = 'rasterized'
            row = RUNNERS[viewer](source, **opts)
            row['round'] = number
            scenes = summary['results'][viewer]['scenarios']
            scenes.setdefault(name, {'runs': []})['runs'].append(row)
            save(summary, path, scenarios)
            print(f'{number}/{args.rounds}', viewer, name, row['status'], row['score'], flush=True)
    for key, viewer in summary['results'].items():
        print(key, viewer['average_score'])
    print('Saved', path)


if __name__ == '__main__':
    main()
