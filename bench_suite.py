import contextlib
import ctypes
from ctypes import wintypes
import json
import math
import os
import pathlib
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import winreg as reg

import numpy as np
import psutil
import pywintypes
import win32con
import win32gui
import win32pdh as pdh
import win32process
import win32ui

_print_window = ctypes.windll.user32.PrintWindow
_print_window.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
_print_window.restype = wintypes.BOOL
_PW_RENDERFULLCONTENT = 2

ROOT = pathlib.Path(__file__).resolve().parent
SUITE_DIR = ROOT / "bench_suite"
PACK_ZIP = ROOT / "StressColors.zip"

RXHN_EXE = ROOT / "rxhn-win-x64" / "rxhn.exe"
BS_EXE = ROOT / "blockscope-win-x64" / "blockscope-v0.6.1-x86_64-pc-windows-msvc" / "blockscope.exe"
TUFF_EXE = ROOT / "tuffviewer-win-x64" / "TuffViewer" / "tuff_viewer.exe"

SCENARIOS = [
    ("S1_HeteroCity", SUITE_DIR / "S1_HeteroCity.litematic"),
    ("S2_ComplexModels", SUITE_DIR / "S2_ComplexModels.litematic"),
    ("S3_TranslucentDepth", SUITE_DIR / "S3_TranslucentDepth.litematic"),
    ("S4_EntityLayers", SUITE_DIR / "S4_EntityLayers.litematic"),
    ("S5_BlockEntityMix", SUITE_DIR / "S5_BlockEntityMix.litematic"),
]

# Higher-is-better weighted score (0..1000 per scenario, averaged across 5 scenarios)
# S_load  = 1000 / (1 + load_ms / 1000.0)
# S_frame = 1000 / (1 + frame_ms / 16.6667)
# Score   = 0.30 * S_load + 0.70 * S_frame
W_LOAD = 0.30
W_FRAME = 0.70
REF_LOAD_MS = 1000.0
REF_FRAME_MS = 1000.0 / 60.0


def compute_score(load_ms, frame_ms):
    if load_ms is None or frame_ms is None or load_ms < 0 or frame_ms < 0:
        return 0.0, 0.0, 0.0
    s_load = 1000.0 / (1.0 + load_ms / REF_LOAD_MS)
    s_frame = 1000.0 / (1.0 + frame_ms / REF_FRAME_MS)
    return W_LOAD * s_load + W_FRAME * s_frame, s_load, s_frame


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


def run_raxhine(file_path, frames=6, timeout_s=60, render_mode=None):
    t_open = None
    t_resident = None
    upload_total_ms = None
    mesh_ready_ms = None
    dda_first_swap_ms = None
    dda_flag = None
    status = "OK"

    with tempfile.TemporaryDirectory() as td, rxhn_settings():
        result_json = pathlib.Path(td) / "bench.json"
        env = dict(
            os.environ,
            QT_FORCE_STDERR_LOGGING="1",
            RXHN_SWAP_DIR=td,
            QT_LOGGING_RULES="qt.qml.*=false",
            RXHN_BENCH_FILE=result_json.as_posix(),
            RXHN_BENCH_FRAMES=str(frames),
            RXHN_BENCH_WIDTH="1920",
            RXHN_BENCH_HEIGHT="1080",
        )
        if render_mode:
            env["RXHN_RENDER_MODE"] = render_mode
        t0 = time.perf_counter()
        cmd = [str(RXHN_EXE), "--no-limits", str(file_path)]
        with subprocess.Popen(cmd, env=env, cwd=RXHN_EXE.parent, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as app:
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
                    if m:
                        dda_first_swap_ms = float(m.group(1))
                        if t_resident is None:
                            t_resident = now

            th = threading.Thread(target=read_log, daemon=True)
            th.start()
            peak_ws = 0
            try:
                proc = psutil.Process(app.pid)
                while time.perf_counter() - t0 < timeout_s and app.poll() is None:
                    try:
                        mi = proc.memory_info()
                        peak_ws = max(peak_ws, mi.peak_wset)
                        if mi.private > 8 * 1024**3 or psutil.virtual_memory().available < 3 * 1024**3:
                            status = "OOM_GUARD"
                            app.kill()
                            break
                    except psutil.NoSuchProcess:
                        break
                    time.sleep(0.05)
                if app.poll() is None:
                    status = "TIMEOUT"
                    app.kill()
                app.wait(5)
            finally:
                if app.poll() is None:
                    app.kill()
                    app.wait()
                th.join(1)

        if status == "OK" and result_json.exists():
            data = json.loads(result_json.read_text(encoding="utf-8"))
            rows = data.get("frames", [])
            dda_flag = data.get("dda", False)
            if rows:
                frame_ms = statistics.mean(r["interval_ms"] for r in rows)
                gpu_ms = statistics.mean(r["last_gpu_ms"] for r in rows)
                cpu_ms = statistics.mean(r["render_cpu_ms"] for r in rows)
            else:
                frame_ms = gpu_ms = cpu_ms = None
                status = "NO_FRAMES"
            if t_open is not None and t_resident is not None:
                load_ms = (t_resident - t_open) * 1000.0
            elif upload_total_ms is not None:
                load_ms = (mesh_ready_ms or 0.0) + upload_total_ms
            else:
                load_ms = None
            return {
                "status": status,
                "load_ms": round(load_ms, 2) if load_ms is not None else None,
                "frame_ms": round(frame_ms, 2) if frame_ms is not None else None,
                "fps": round(1000.0 / frame_ms, 2) if frame_ms and frame_ms > 0 else None,
                "cpu_ms": round(cpu_ms, 2) if cpu_ms is not None else None,
                "gpu_ms": round(gpu_ms, 2) if gpu_ms is not None else None,
                "dda": dda_flag,
                "peak_ws_mib": round(peak_ws / 2**20, 1),
            }
        return {"status": status if status != "OK" else "FAILED", "load_ms": None, "frame_ms": None, "peak_ws_mib": round(peak_ws / 2**20, 1)}


def run_blockscope(file_path, iterations=3, timeout_s=60):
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
    t0 = time.perf_counter()
    peak_ws = 0
    status = "OK"
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        with subprocess.Popen(cmd, cwd=BS_EXE.parent, stdout=out_f, stderr=err_f) as p:
            proc = psutil.Process(p.pid)
            while time.perf_counter() - t0 < timeout_s and p.poll() is None:
                try:
                    mi = proc.memory_info()
                    peak_ws = max(peak_ws, mi.peak_wset)
                    if mi.private > 8 * 1024**3 or psutil.virtual_memory().available < 3 * 1024**3:
                        status = "OOM_GUARD"
                        p.kill()
                        break
                except psutil.NoSuchProcess:
                    break
                time.sleep(0.05)
            if p.poll() is None:
                status = "TIMEOUT"
                p.kill()
            p.wait(5)
        out_f.seek(0)
        err_f.seek(0)
        out = out_f.read()
        err = err_f.read()

    if status != "OK" or p.returncode != 0:
        return {
            "status": status if status != "OK" else f"ERR({p.returncode})",
            "load_ms": None,
            "frame_ms": None,
            "peak_ws_mib": round(peak_ws / 2**20, 1),
            "note": err.decode("utf-8", "replace").strip()[:160],
        }
    data = json.loads(out.decode("utf-8"))
    load_ms = float(data["parseMs"]) + float(data["meshMs"])
    frame_ms = float(data["renderMs"]["mean"])
    return {
        "status": "OK",
        "load_ms": round(load_ms, 2),
        "frame_ms": round(frame_ms, 2),
        "fps": round(1000.0 / frame_ms, 2) if frame_ms > 0 else None,
        "backend": data.get("backend"),
        "peak_ws_mib": round(peak_ws / 2**20, 1),
    }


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


def _grab_window_sample(hwnd):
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
    arr = np.frombuffer(bits, dtype=np.uint8).reshape(h, w, 4)
    return arr[h // 4 : 3 * h // 4 : 8, w // 4 : 3 * w // 4 : 8, :3].copy()


def run_tuffviewer(file_path, timeout_s=45):
    # TuffViewer minimal mode (--open) sets the filename title before scene load finishes.
    # Measure load_ms via PrintWindow pixel-verified first rendered scene frame,
    # then measure orbit-drag frame latency by waiting for actual pixel updates.
    cmd = [str(TUFF_EXE), "--open", str(file_path)]
    t0 = time.perf_counter()
    peak_ws = 0
    status = "OK"
    load_ms = None
    frame_ms = None

    with subprocess.Popen(cmd, cwd=TUFF_EXE.parent) as p:
        try:
            proc = psutil.Process(p.pid)
            hwnd = None
            baseline = None
            first_frame = None
            while time.perf_counter() - t0 < timeout_s and p.poll() is None:
                try:
                    mi = proc.memory_info()
                    peak_ws = max(peak_ws, mi.peak_wset)
                    if mi.private > 8 * 1024**3 or psutil.virtual_memory().available < 3 * 1024**3:
                        status = "OOM_GUARD"
                        p.kill()
                        break
                except psutil.NoSuchProcess:
                    break
                h, _title = _find_window(p.pid)
                if h:
                    hwnd = h
                    sample = _grab_window_sample(hwnd)
                    if sample is not None:
                        std = float(sample.std())
                        if baseline is None:
                            baseline = sample
                            if std > 12.0:
                                load_ms = (time.perf_counter() - t0) * 1000.0
                                first_frame = sample
                                break
                        else:
                            diff = float(np.abs(sample.astype(np.int16) - baseline.astype(np.int16)).mean())
                            if std > 12.0 and diff > 4.0:
                                load_ms = (time.perf_counter() - t0) * 1000.0
                                first_frame = sample
                                break
                time.sleep(0.01)

            if load_ms is None:
                status = "TIMEOUT" if status == "OK" else status
            elif hwnd and first_frame is not None and p.poll() is None:
                # Orbit drag: alternate horizontal drag inside the window center and
                # measure time until PrintWindow observes the newly presented frame.
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                cx, cy = (r - l) // 2, (b - t) // 2
                lparam0 = (cy << 16) | (cx & 0xFFFF)
                win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam0)
                prev = first_frame
                step_times = []
                for k in range(1, 13):
                    nx = cx + (50 if (k % 2 == 1) else -50)
                    lp = (cy << 16) | (nx & 0xFFFF)
                    ts = time.perf_counter()
                    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, win32con.MK_LBUTTON, lp)
                    while time.perf_counter() - ts < 2.0 and p.poll() is None:
                        cur = _grab_window_sample(hwnd)
                        if cur is not None:
                            diff = float(np.abs(cur.astype(np.int16) - prev.astype(np.int16)).mean())
                            if diff > 1.5:
                                step_times.append((time.perf_counter() - ts) * 1000.0)
                                prev = cur
                                break
                        time.sleep(0.002)
                    if time.perf_counter() - t0 > timeout_s:
                        break
                win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lparam0)
                if step_times:
                    frame_ms = statistics.mean(step_times)
                else:
                    status = "NO_FRAMES"
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()

    return {
        "status": status,
        "load_ms": round(load_ms, 2) if load_ms is not None else None,
        "frame_ms": round(frame_ms, 2) if frame_ms is not None else None,
        "fps": round(1000.0 / frame_ms, 2) if frame_ms and frame_ms > 0 else None,
        "peak_ws_mib": round(peak_ws / 2**20, 1),
    }


def main():
    viewers = sys.argv[1:] or ["raxhine", "blockscope", "tuffviewer"]
    runners = {
        "raxhine": run_raxhine,
        "blockscope": run_blockscope,
        "tuffviewer": run_tuffviewer,
    }
    summary = {"formula": {"w_load": W_LOAD, "w_frame": W_FRAME, "ref_load_ms": REF_LOAD_MS, "ref_frame_ms": round(REF_FRAME_MS, 2)}, "results": {}}

    for v in viewers:
        fn = runners[v]
        v_res = {}
        scores = []
        print(f"\n=== Running {v} ===", flush=True)
        for name, path in SCENARIOS:
            if v == "raxhine" and name == "S3_TranslucentDepth":
                res = fn(path, render_mode="rasterized")
            else:
                res = fn(path)
            sc, sl, sf = compute_score(res.get("load_ms"), res.get("frame_ms"))
            res["score"] = round(sc, 2)
            res["score_load"] = round(sl, 2)
            res["score_frame"] = round(sf, 2)
            v_res[name] = res
            scores.append(sc)
            print(f"  {name:20s} status={res['status']:10s} load={str(res.get('load_ms')):>8s}ms  frame={str(res.get('frame_ms')):>8s}ms  score={sc:6.2f}", flush=True)
        avg_score = sum(scores) / len(SCENARIOS)
        summary["results"][v] = {"scenarios": v_res, "average_score": round(avg_score, 2)}
        print(f"  >>> {v} 5-bench average score: {avg_score:.2f} / 1000", flush=True)

    out_file = ROOT / "bench_results.json"
    out_file.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved {out_file}", flush=True)


if __name__ == "__main__":
    main()
