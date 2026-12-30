import argparse
import collections
import contextlib
import ctypes
from ctypes import wintypes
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

from PIL import Image, ImageStat
import pywintypes
import win32api
import win32con
import win32gui
import win32process
import win32ui

import bench_metrics

_print_window = ctypes.windll.user32.PrintWindow
_print_window.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
_print_window.restype = wintypes.BOOL
_PW_RENDERFULLCONTENT = 2

ROOT = pathlib.Path(__file__).resolve().parent
SUITE_DIR = ROOT / "bench_suite"
PACK_ZIP = ROOT / "StressColors.zip"

RXHN_EXE = ROOT / "rxhn-win-x64" / "rxhn.exe"
BS_EXE = ROOT / "blockscope-win-x64" / "blockscope-90a2142-windows-x64" / "blockscope.exe"
TUFF_EXE = ROOT / "tuffviewer-win-x64" / "TuffViewer" / "tuff_viewer.exe"

SCENARIOS = [
    ("S1_HeteroCity", SUITE_DIR / "S1_HeteroCity.litematic"),
    ("S2_ComplexModels", SUITE_DIR / "S2_ComplexModels.litematic"),
    ("S3_TranslucentDepth", SUITE_DIR / "S3_TranslucentDepth.litematic"),
    ("S4_EntityLayers", SUITE_DIR / "S4_EntityLayers.litematic"),
    ("S5_BlockEntityMix", SUITE_DIR / "S5_BlockEntityMix.litematic"),
]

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


def run_raxhine(file_path, frames=201, timeout_s=60, render_mode=None):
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
        return dict(result, load_ms=round(load_ms, 2) if load_ms is not None else None,
                    frame_ms=round(frame_ms, 3), fps=round(1000 / frame_ms, 2),
                    cpu_ms=round(statistics.fmean(r['render_cpu_ms'] for r in rows), 3),
                    gpu_ms=round(statistics.fmean(r['last_gpu_ms'] for r in rows), 3),
                    backend=data.get('backend'), dda=data['dda'],
                    trace_sizes=sorted({f"{r['trace_width']}x{r['trace_height']}" for r in rows}),
                    first_frame_ms=dda_first_swap_ms,
                    first_frame_source='launch_to_dda_swap_log' if dda_first_swap_ms is not None else 'no_swap_event',
                    intervals_ms=intervals, low_1pct_fps=bench_metrics.low_fps(intervals))


def _blockscope_batch(file_path, iterations, timeout_s):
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
    return result


def run_blockscope(file_path, timeout_s=60):
    # A single-image batch isolates the first render. Split the other 99 so
    # even slow CPU transparency runs retain the per-process safety timeout.
    batches = []
    for count in (1, 33, 33, 33):
        batch = _blockscope_batch(file_path, count, timeout_s)
        if batch['status'] != 'OK':
            return batch
        if batch['iterations'] != count or (batches and batch['backend'] != batches[0]['backend']):
            return dict(batch, status='INCONSISTENT_BATCH')
        batches.append(batch)
    result = batches[0].copy()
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


def _find_window(pid):
    found = []
    def cb(hwnd, _):
        if win32process.GetWindowThreadProcessId(hwnd)[1] == pid and win32gui.IsWindowVisible(hwnd):
            r = win32gui.GetWindowRect(hwnd)
            if r[2] > r[0] and r[3] > r[1]:
                found.append(((r[2] - r[0]) * (r[3] - r[1]), hwnd, win32gui.GetWindowText(hwnd)))
    win32gui.EnumWindows(cb, None)
    if not found:
        return None, ""
    _, hwnd, title = max(found)
    return hwnd, title


def _capture(hwnd):
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    if w <= 16 or h <= 16:
        return None
    src = win32gui.GetWindowDC(hwnd)
    dc = bmp = None
    try:
        dc = win32gui.CreateCompatibleDC(src)
        bmp = win32gui.CreateCompatibleBitmap(src, w, h)
        old = win32gui.SelectObject(dc, bmp)
        try:
            if not _print_window(hwnd, dc, _PW_RENDERFULLCONTENT):
                return None
        finally:
            win32gui.SelectObject(dc, old)
        bits = win32ui.CreateBitmapFromHandle(bmp).GetBitmapBits(True)
    finally:
        if bmp:
            win32gui.DeleteObject(bmp)
        if dc:
            win32gui.DeleteDC(dc)
        win32gui.ReleaseDC(hwnd, src)
    return Image.frombytes('RGB', (w, h), bits, 'raw', 'BGRX', 0, 1)


class CaptureError(Exception):
    pass


def _capture_tuff(monitor, capture, start):
    def pause(seconds):
        if not monitor.wait(seconds):
            raise CaptureError('EARLY_EXIT')

    hwnd = None
    while not hwnd:
        pause(0.015)
        hwnd, _ = _find_window(monitor.app.pid)
    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, 0, 0, 1936, 1205, win32con.SWP_SHOWWINDOW)
    # A newly visible Win32 window can still be waiting for activation.
    if win32gui.GetForegroundWindow() != hwnd:
        ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(hwnd))
        while win32gui.GetForegroundWindow() != hwnd:
            if time.perf_counter() - start >= 3:
                raise CaptureError('FOCUS_OR_LAYOUT_CHANGED')
            pause(0.025)

    def focus():
        if (win32gui.GetForegroundWindow() != hwnd or win32process.GetWindowThreadProcessId(hwnd)[1] != monitor.app.pid
                or win32gui.GetWindowRect(hwnd) != (0, 0, 1936, 1205)):
            raise CaptureError('FOCUS_OR_LAYOUT_CHANGED')

    def key(vk, down):
        lp = 1 | (ctypes.windll.user32.MapVirtualKeyW(vk, 0) << 16)
        win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN if down else win32con.WM_KEYUP,
                             vk, lp if down else lp | 0xC0000000)

    def tap(vk):
        focus()
        key(vk, True)
        key(vk, False)
        pause(0.2)

    def point(x, y):
        focus()
        pos = (x, y)
        if win32gui.WindowFromPoint(pos) != hwnd:
            raise CaptureError('OCCLUDED')
        win32api.SetCursorPos(pos)
        pause(0.05)
        focus()
        if win32api.GetCursorPos() != pos or win32gui.WindowFromPoint(pos) != hwnd:
            raise CaptureError('POINTER_CHANGED')

    def click(x, y, end=None):
        point(x, y)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
        try:
            pause(0.06)
            if end:
                point(end, y)
        finally:
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
        pause(0.18)

    # The translucent progress overlay can have high contrast at the centre.
    # Inspect only this HWND, outside the progress strip. Require manual
    # verification of the saved candidate before reporting a first frame.
    candidate = capture.with_name(capture.stem + '_first.png')
    while time.perf_counter() - start < 4:
        pause(0.08)
        focus()
        frame = _capture(hwnd)
        if frame is None:
            continue
        elapsed = round(1000 * (time.perf_counter() - start), 2)
        patch = frame.crop((648, 365, 1288, 845))
        if all(max(ImageStat.Stat(patch.crop((0, y, 640, y + 100))).mean) > 70 for y in (0, 380)):
            patch.save(candidate)
            monitor.result.update(first_candidate_ms=elapsed,
                                  first_sha256=hashlib.sha256(candidate.read_bytes()).hexdigest())
            break
    pause(0.45)
    tap(win32con.VK_F2)
    old = win32api.GetCursorPos()
    try:
        click(1700, 138)
        click(1690, 215, 1770)
        click(1690, 285)
        click(1690, 360)
    finally:
        if win32gui.GetForegroundWindow() == hwnd:
            win32api.SetCursorPos(old)
    tap(win32con.VK_F2)
    tap(win32con.VK_F3)
    pause(0.3)
    focus()
    key(ord('D'), True)
    try:
        pause(1.8)
        focus()
        image = _capture(hwnd)
    finally:
        if win32gui.IsWindow(hwnd):
            key(ord('D'), False)
    if image is None:
        raise CaptureError('CAPTURE_FAILED')
    return image.crop((10, 85, 340, 420))


def run_tuffviewer(file_path, capture, timeout_s=45):
    ctypes.windll.user32.SetProcessDPIAware()
    with bench_metrics.measured([str(TUFF_EXE), str(file_path)], timeout_s, cwd=TUFF_EXE.parent) as monitor:
        try:
            image = _capture_tuff(monitor, capture, monitor.start)
        except (CaptureError, pywintypes.error) as exc:
            monitor.result['capture_error'] = repr(exc)
            if monitor.status == 'OK':
                monitor.status = str(exc) if isinstance(exc, CaptureError) else 'WINDOW_ERROR'
    if monitor.status == 'OK':
        image.save(capture)
        monitor.result.update(status='HUD_PENDING', capture=capture.stem,
                              hud_sha256=hashlib.sha256(capture.read_bytes()).hexdigest())
    return monitor.result


RUNNERS = {'raxhine': run_raxhine, 'blockscope': run_blockscope, 'tuffviewer': run_tuffviewer}


RUN_METRICS = ('load_ms', 'frame_ms', 'fps', 'peak_pb_mib', 'peak_ws_mib', 'peak_vram_mib',
               'cpu_usage_pct', 'first_frame_ms', 'first_offscreen_ms', 'low_1pct_fps',
               'offscreen_low_1pct_fps', 'gpu_ms', 'cpu_ms', 'score')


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
        for key in ('backend', 'render_device', 'dda', 'trace_sizes', 'viewport', 'motion_spp'):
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


def save(summary, path):
    for viewer in summary['results'].values():
        scenarios = viewer['scenarios']
        for name, row in scenarios.items():
            scenarios[name] = summarize_runs(row['runs'], summary['rounds'])
        scores = [row['score'] for row in scenarios.values()]
        viewer['average_score'] = (round(statistics.fmean(scores), 2)
                                   if len(scores) == len(SCENARIOS) and None not in scores else None)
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


def schedule(viewers, rounds):
    for index in range(rounds):
        start = index % len(viewers)
        offset = index % len(SCENARIOS)
        for viewer in viewers[start:] + viewers[:start]:
            for name, source in SCENARIOS[offset:] + SCENARIOS[:offset]:
                yield index + 1, viewer, name, source


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('viewers', nargs='*')
    parser.add_argument('--output', type=pathlib.Path)
    parser.add_argument('--rounds', type=int, default=3, help='independent runs per viewer and scene (default: 3)')
    parser.add_argument('--import-hud', type=pathlib.Path)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error('--rounds must be positive')
    viewers = args.viewers or list(RUNNERS)
    if set(viewers) - RUNNERS.keys() or len(set(viewers)) != len(viewers):
        parser.error('choose distinct viewers: ' + ', '.join(RUNNERS))
    filename = 'bench_results' + ('' if len(viewers) == len(RUNNERS) else '_' + '_'.join(viewers))
    path = args.output or ROOT / (filename + '.json')
    formula = {k: dict(weight=w, reference=r) for k, (w, r) in bench_metrics.FORMULA.items()}
    formula['cpu_usage_pct']['only_for'] = 'cpu'
    if args.import_hud:
        summary = json.loads(path.read_text(encoding='utf-8'))
        if summary['formula'] != formula or 'capture_dir' not in summary:
            parser.error('expected matching multi-round results with TuffViewer captures')
        import_hud(summary, args.import_hud)
        save(summary, path)
    else:
        summary = dict(formula=formula, rounds=args.rounds, aggregation='median_of_run_scores',
                       logical_cpus=bench_metrics.LOGICAL_CPUS, sample_period_ms=1000 * bench_metrics.PERIOD,
                       results={v: {'scenarios': {}} for v in viewers})
        if 'blockscope' in viewers:
            with BS_EXE.open('rb') as binary:
                summary['results']['blockscope']['exe_sha256'] = hashlib.file_digest(binary, 'sha256').hexdigest()
        if 'tuffviewer' in viewers:
            HUD_DIR.mkdir(parents=True, exist_ok=True)
            folder = pathlib.Path(tempfile.mkdtemp(prefix='run_', dir=HUD_DIR))
            summary['capture_dir'] = folder.name
            print('HUD directory:', folder, flush=True)
        for number, viewer, name, source in schedule(viewers, args.rounds):
            opts = {}
            if viewer == 'raxhine' and name.startswith('S3_'):
                opts['render_mode'] = 'rasterized'
            if viewer == 'tuffviewer':
                opts['capture'] = folder / f'r{number:02}_{name}.png'
            row = RUNNERS[viewer](source, **opts)
            row['round'] = number
            scenes = summary['results'][viewer]['scenarios']
            scenes.setdefault(name, {'runs': []})['runs'].append(row)
            save(summary, path)
            print(f'{number}/{args.rounds}', viewer, name, row['status'], row['score'], flush=True)
            if row['status'] in ('POINTER_CHANGED', 'FOCUS_OR_LAYOUT_CHANGED', 'OCCLUDED', 'WINDOW_ERROR'):
                break
        if 'tuffviewer' in viewers:
            template = {name: dict(dict.fromkeys(HUD_FIELDS), hud_sha256=row['hud_sha256'], first_scene_verified=False)
                        for name, row in _pending_captures(summary)}
            (folder / 'template.json').write_text(json.dumps(template, indent=2), encoding='utf-8')
    for key, viewer in summary['results'].items():
        print(key, viewer['average_score'])
    print('Saved', path)


if __name__ == '__main__':
    main()
