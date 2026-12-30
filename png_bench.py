"""Time native, single-image PNG workflows on Windows, not viewport FPS."""
import argparse
import collections
import ctypes
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

from PIL import Image
import pywintypes
import win32api
import win32con as wc
import win32gui as gui
import win32process

import bench_metrics
from bench_suite import BS_EXE, TUFF_EXE, SCENARIOS, SUITE_DIR, CaptureError, _capture, _find_window, schedule


SIZE = (1920, 1080)
MATERIALS = TUFF_EXE.parent / 'fallback-4x4.zip'
PROGRAMS = {'tuffviewer': TUFF_EXE, 'blockscope': BS_EXE}
TIMEOUT = 180
IEND = b'\x00\x00\x00\x00IEND\xaeB`\x82'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def complete(path):
    try:
        with path.open('rb') as stream:
            if stream.seek(0, 2) < len(IEND):
                return False
            stream.seek(-len(IEND), 2)
            return stream.read() == IEND
    except (FileNotFoundError, PermissionError):
        return False


def validate(path):
    with Image.open(path) as image:
        if image.format != 'PNG' or image.size != SIZE or image.mode != 'RGBA':
            raise ValueError(f'Unexpected PNG format: {image.format} {image.size} {image.mode}')
        image.verify()
    with Image.open(path) as image:
        image.load()
        low, high = image.getextrema()[3]
        if low != 0 or high == 0:
            raise ValueError('Expected visible content on a transparent background')
    return dict(file=path.name, bytes=path.stat().st_size, sha256=digest(path))


def save_dialog(monitor, owner, output):
    pid = monitor.app.pid
    deadline = time.perf_counter() + 5
    while time.perf_counter() < deadline and monitor.wait(.02):
        dialog = gui.GetForegroundWindow()
        if dialog and gui.GetClassName(dialog) == '#32770':
            break
        if dialog != owner and dialog:
            raise CaptureError('FOCUS_CHANGED')
    else:
        raise CaptureError('NO_DIALOG')
    if win32process.GetWindowThreadProcessId(dialog)[1] != pid or gui.GetWindow(dialog, wc.GW_OWNER) != owner:
        raise CaptureError('WRONG_DIALOG')
    edits = []

    def visit(hwnd, _):
        if gui.GetClassName(hwnd) == 'Edit' and gui.IsWindowVisible(hwnd):
            edits.append(hwnd)

    while time.perf_counter() < deadline and monitor.wait(.02):
        gui.EnumChildWindows(dialog, visit, None)
        if edits:
            break
    if len(edits) != 1 or not gui.SendMessage(edits[0], wc.WM_SETTEXT, 0, str(output)):
        raise CaptureError('SAVE_PATH_ERROR')
    button = gui.GetDlgItem(dialog, wc.IDOK)
    if not button or not monitor.wait(.08) or gui.GetForegroundWindow() != dialog:
        raise CaptureError('FOCUS_CHANGED')
    start = time.perf_counter()
    gui.PostMessage(button, wc.BM_CLICK, 0, 0)
    return start


def tuff_export(monitor, output):
    def pause(seconds):
        if not monitor.wait(seconds):
            raise CaptureError('EARLY_EXIT')

    pid = monitor.app.pid
    hwnd = None
    while not hwnd:
        pause(.02)
        hwnd, _ = _find_window(pid)
    gui.ShowWindow(hwnd, wc.SW_RESTORE)
    bounds = (0, 0, 1936, 1205)
    gui.SetWindowPos(hwnd, wc.HWND_TOPMOST, *bounds, wc.SWP_SHOWWINDOW)
    original = last = win32api.GetCursorPos()

    def click(x, y, *, opens_dialog=False):
        nonlocal last
        point = x, y
        if (gui.GetWindowRect(hwnd) != bounds or gui.WindowFromPoint(point) != hwnd
                or win32process.GetWindowThreadProcessId(hwnd)[1] != pid):
            raise CaptureError('LAYOUT_CHANGED')
        if win32api.GetCursorPos() != last:
            raise CaptureError('POINTER_CHANGED')
        win32api.SetCursorPos(point)
        last = point
        pause(.05)
        if win32api.GetCursorPos() != point or gui.WindowFromPoint(point) != hwnd:
            raise CaptureError('POINTER_CHANGED')
        win32api.mouse_event(wc.MOUSEEVENTF_LEFTDOWN, 0, 0)
        try:
            pause(.05)
        finally:
            win32api.mouse_event(wc.MOUSEEVENTF_LEFTUP, 0, 0)
        pause(.08)
        if not opens_dialog and gui.GetForegroundWindow() != hwnd:
            raise CaptureError('FOCUS_CHANGED')

    def wait_panel(point, color, timeout, failure):
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            pause(.04)
            frame = _capture(hwnd)
            if frame and frame.size == bounds[2:]:
                if all(abs(a - b) <= 5 for a, b in zip(frame.getpixel(point), color)):
                    return frame
        raise CaptureError(failure)

    try:
        # The toolbar changes colour while the export panel is open.
        wait_panel((1801, 52), (113, 226, 183), 15, 'EXPORT_BUTTON_NOT_READY')
        click(1850, 56)
        wait_panel((805, 456), (50, 59, 70), 3, 'EXPORT_PANEL_NOT_READY')
        click(897, 586)   # 1080p
        click(1013, 626)
        click(860, 668)   # single sample
        click(1013, 666)
        click(847, 760)   # transparent
        panel = wait_panel((820, 743), (38, 137, 107), 3, 'EXPORT_SETTINGS_ERROR')
        settings = panel.crop((798, 447, 1138, 780))
        click(894, 744, opens_dialog=True)
        return save_dialog(monitor, hwnd, output), settings
    finally:
        if win32api.GetCursorPos() == last:
            win32api.SetCursorPos(original)


def generate(viewer, source, output):
    if output.exists():
        raise FileExistsError(output)
    exe = PROGRAMS[viewer]
    cli = viewer == 'blockscope'
    if cli:
        cmd = [exe, 'render', source, '--output', output, '--width', str(SIZE[0]), '--height', str(SIZE[1]),
               '--supersample', '1', '--background', 'transparent', '--client-jar', MATERIALS,
               '--backend', 'auto', '--greedy-mesh', '--force-limits', '--json']
    else:
        cmd = [exe, source, '--jar', MATERIALS]
    with tempfile.TemporaryFile() as log, tempfile.TemporaryFile() as errors:
        with bench_metrics.measured(cmd, TIMEOUT, cwd=exe.parent, stdout=log, stderr=errors) as monitor:
            try:
                if not cli:
                    start, settings = tuff_export(monitor, output)
                while not complete(output):
                    if not monitor.wait(.005):
                        if not complete(output):
                            raise CaptureError('NO_COMPLETE_PNG')
                        break
                end = time.perf_counter()
                if cli:
                    monitor.wait()
            except (CaptureError, pywintypes.error) as exc:
                if monitor.status == 'OK':
                    monitor.status = str(exc) if isinstance(exc, CaptureError) else 'WINDOW_ERROR'
                monitor.result['error'] = str(exc)
        row = monitor.result
        if row['status'] != 'OK':
            errors.seek(0)
            row['stderr'] = errors.read().decode('utf-8', 'replace')[-500:]
            return row
        try:
            row.update(validate(output))
            if cli:
                log.seek(0)
                report = json.load(log)
                row['backend'] = report['backendUsed']
                row['diagnostics'] = collections.Counter(d['code'] for d in report['renderReport']['diagnostics'])
            else:
                settings.save(output.with_suffix('.settings.png'))
                row['settings'] = output.with_suffix('.settings.png').name
                row['save_to_png_ms'] = round((end - start) * 1000, 2)
        except (ValueError, OSError, SyntaxError) as exc:
            return dict(row, status='INVALID_OUTPUT', error=str(exc))
    row['launch_to_png_ms'] = round((end - monitor.start) * 1000, 2)
    return row


def summarize(viewer, rounds):
    times = []
    for scene in viewer['scenarios'].values():
        runs = scene['runs']
        values = [r['launch_to_png_ms'] for r in runs if r['status'] == 'OK']
        scene['successful_runs'] = len(values)
        if len(values) != rounds or len({r.get('backend') for r in runs}) != 1:
            continue
        median = statistics.median(values)
        scene.update(median_ms=median, min_ms=min(values), max_ms=max(values),
                     mad_ms=statistics.median(abs(t - median) for t in values))
        times.append(median)
    viewer['five_png_ms'] = round(sum(times), 2) if len(times) == len(SCENARIOS) else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('viewers', nargs='*', help='tuffviewer and/or blockscope')
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--captures', type=Path, default=SUITE_DIR / 'png')
    args = parser.parse_args()
    viewers = args.viewers or list(PROGRAMS)
    if args.rounds < 1 or len(set(viewers)) != len(viewers) or set(viewers) - PROGRAMS.keys():
        parser.error('use positive rounds and distinct native exporters: tuffviewer, blockscope')
    ctypes.windll.user32.SetProcessDPIAware()
    args.captures.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='run_', dir=args.captures.resolve()))
    print('PNG directory:', folder, flush=True)
    report = dict(standard='native_png_launch_to_iend', size=SIZE, samples=1, background='transparent',
                  rounds=args.rounds, timeout_s=TIMEOUT, materials_sha256=digest(MATERIALS),
                  results={v: dict(exe_sha256=digest(PROGRAMS[v]), scenarios={}) for v in viewers})
    for number, viewer, name, source in schedule(viewers, args.rounds):
        row = generate(viewer, source, folder / f'{viewer}_r{number:02}_{name}.png')
        row['round'] = number
        data = report['results'][viewer]
        data['scenarios'].setdefault(name, {'runs': []})['runs'].append(row)
        summarize(data, args.rounds)
        tmp = folder / 'results.tmp'
        tmp.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
        tmp.replace(folder / 'results.json')
        print(number, viewer, name, row['status'], row.get('launch_to_png_ms'), row.get('error', ''), flush=True)
        if viewer == 'tuffviewer' and row['status'] != 'OK':
            raise SystemExit('Stopped at failed GUI export; check foreground and layout')
    for viewer, data in report['results'].items():
        print(viewer, 'five PNGs (ms):', data['five_png_ms'])


if __name__ == '__main__':
    main()
