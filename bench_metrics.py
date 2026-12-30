"""Windows per-process accounting for the viewer pentathlon."""
import contextlib
import math
import statistics
import subprocess
import time

import psutil
import pywintypes
import win32api
import win32con
import win32pdh as pdh
import win32process

# (weight, half-score reference). All inputs are costs.
FORMULA = {
    'load_ms': (0.225, 1000), 'frame_ms': (0.525, 1000 / 60),
    'peak_pb_mib': (0.05, 1024), 'peak_ws_mib': (0.05, 1024),
    'peak_vram_mib': (0.10, 512), 'cpu_usage_pct': (0.05, 10),
}
LOGICAL_CPUS = psutil.cpu_count()
PERIOD = 0.05


def render_device(backend):
    name = (backend or '').lower()
    if name == 'cpu':
        return 'cpu'
    if name in ('gpu', 'd3d11', 'd3d12', 'vulkan', 'opengl', 'metal'):
        return 'gpu'
    return None


def compute_score(row):
    if row['status'] != 'OK':
        return None if row['status'] == 'HUD_PENDING' else 0.0
    device = render_device(row.get('backend'))
    if device is None:
        return None
    points = total_weight = 0.0
    for key, (weight, ref) in FORMULA.items():
        if key == 'cpu_usage_pct' and device == 'gpu':
            continue
        total_weight += weight
        value = row.get(key)
        if value is None or not math.isfinite(value) or value < 0:
            return None
        if not value and key not in ('peak_vram_mib', 'cpu_usage_pct'):
            return None
        if key == 'cpu_usage_pct' and value > 100:
            return None
        points += 1000 * weight / (1 + value / ref)
    return round(points / total_weight, 2)


def low_fps(intervals):
    if len(intervals) < 100 or not all(math.isfinite(t) and t > 0 for t in intervals):
        return None
    slow = sorted(intervals, reverse=True)[:math.ceil(len(intervals) / 100)]
    return round(1000 / statistics.fmean(slow), 2)


class Monitor:
    def __init__(self, app, handle, start, timeout, query, counter):
        self.app, self.handle = app, handle
        self.start, self.deadline = start, start + timeout
        self.query, self.counter = query, counter
        self.prefix = f'pid_{app.pid}_'
        self.status = 'OK'
        self.gpu_samples = self.matches = self.errors = self.vram = 0
        self.next_sample = 0
        self.result = {'first_frame_ms': None, 'low_1pct_fps': None}
        if counter is None:
            self.errors = 1

    def sample(self):
        mem = win32process.GetProcessMemoryInfo(self.handle)
        if mem['PagefileUsage'] > 8 * 1024**3 or psutil.virtual_memory().available < 3 * 1024**3:
            self.status = 'OOM_GUARD'
            return
        if self.counter is None:
            return
        try:
            pdh.CollectQueryData(self.query)
            values = pdh.GetFormattedCounterArray(self.counter, pdh.PDH_FMT_LARGE)
        except pywintypes.error:
            self.errors += 1
            return
        if not values:
            self.errors += 1
            return
        self.gpu_samples += 1
        sizes = [n for name, n in values.items() if name.startswith(self.prefix)]
        if sizes:
            self.matches += 1
            self.vram = max(self.vram, sum(sizes))

    def wait(self, seconds=None):
        """Wait for exit, or service the guard while waiting for a GUI action."""
        until = self.deadline if seconds is None else time.perf_counter() + seconds
        while self.app.poll() is None and self.status == 'OK':
            now = time.perf_counter()
            if now >= self.deadline:
                self.status = 'TIMEOUT'
                break
            if now >= self.next_sample:
                self.sample()
                self.next_sample = now + PERIOD
                if self.status != 'OK':
                    break
            if now >= until:
                return True
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.app.wait(min(until, self.next_sample, self.deadline) - now)
        return False

    def finish(self):
        mem = win32process.GetProcessMemoryInfo(self.handle)
        times = win32process.GetProcessTimes(self.handle)
        elapsed = (times['ExitTime'] - times['CreationTime']).total_seconds()
        cpu = (times['UserTime'] + times['KernelTime']) / 10**7
        self.result.update(
            status=self.status, peak_pb_mib=round(mem['PeakPagefileUsage'] / 2**20, 2),
            peak_ws_mib=round(mem['PeakWorkingSetSize'] / 2**20, 2),
            cpu_time_s=round(cpu, 6), wall_s=elapsed,
            cpu_usage_pct=round(100 * cpu / elapsed / LOGICAL_CPUS, 3) if elapsed > 0 else None,
            gpu_samples=self.gpu_samples, gpu_pid_samples=self.matches, gpu_errors=self.errors,
            peak_vram_mib=round(self.vram / 2**20, 3) if self.matches and not self.errors else None,
            vram_source='pid' if self.matches and not self.errors else 'unavailable',
        )


@contextlib.contextmanager
def measured(cmd, timeout, **kwargs):
    with contextlib.ExitStack() as stack:
        # Cold PDH initialization can outlast a single offscreen render.
        query = counter = None
        try:
            query = pdh.OpenQuery()
            stack.callback(pdh.CloseQuery, query)
            counter = pdh.AddEnglishCounter(query, r'\GPU Process Memory(*)\Dedicated Usage')
            pdh.CollectQueryData(query)
        except pywintypes.error:
            counter = None
        start = time.perf_counter()
        app = stack.enter_context(subprocess.Popen(cmd, **kwargs))
        try:
            handle = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ, False, app.pid)
            stack.callback(handle.Close)
            monitor = Monitor(app, handle, start, timeout, query, counter)
            yield monitor
            if app.poll() is not None and app.returncode and monitor.status == 'OK':
                monitor.status = f'ERR({app.returncode})'
        finally:
            if app.poll() is None:
                app.kill()
            app.wait()
        monitor.finish()
