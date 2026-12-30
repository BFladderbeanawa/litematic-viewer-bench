"""Time native, single-image PNG workflows on Windows, not viewport FPS."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import statistics
import tempfile
import time

from PIL import Image

import bench_metrics
from bench_suite import BS_EXE, ROOT, SCENARIOS, SUITE_DIR, schedule


SIZE = (1920, 1080)
TUFF_PNG = ROOT / 'build-tuff' / 'tuff' / 'tuff_png.exe'
MATERIALS = TUFF_PNG.parent / 'fallback-4x4.zip'
PROGRAMS = {'tuffviewer': TUFF_PNG, 'blockscope': BS_EXE}
BLOCKSCOPE_OPTIONS = ['--width', str(SIZE[0]), '--height', str(SIZE[1]), '--supersample', '1',
                      '--background', 'transparent', '--backend', 'auto', '--force-limits', '--json']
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


def generate(viewer, source, output):
    if output.exists():
        raise FileExistsError(output)
    exe = PROGRAMS[viewer]
    if viewer == 'blockscope':
        cmd = [exe, 'render', source, '--output', output, '--client-jar', MATERIALS, *BLOCKSCOPE_OPTIONS]
    else:
        cmd = [exe, source, MATERIALS, output]
    with tempfile.TemporaryFile() as log, tempfile.TemporaryFile() as errors:
        with bench_metrics.measured(cmd, TIMEOUT, cwd=exe.parent, stdout=log, stderr=errors) as monitor:
            while not complete(output) and monitor.wait(.005):
                pass
            end = time.perf_counter()
            monitor.wait()
        row = monitor.result
        if row['status'] != 'OK' or not complete(output):
            if row['status'] == 'OK':
                row['status'] = 'NO_COMPLETE_PNG'
            errors.seek(0)
            row['stderr'] = errors.read().decode('utf-8', 'replace')[-500:]
            return row
        try:
            row.update(validate(output))
            log.seek(0)
            if viewer == 'blockscope':
                report = json.load(log)
                row['backend'] = report['backendUsed']
                row['diagnostics'] = collections.Counter(d['code'] for d in report['renderReport']['diagnostics'])
            else:
                lines = log.read().decode('utf-8', 'replace').splitlines()
                result_line = next((line for line in reversed(lines) if line.startswith('Vulkan\t')),
                                   None)
                if result_line is None:
                    raise ValueError('missing tuff_png result line')
                backend, device, entities, signs, export_ms = result_line.split('\t')
                row.update(backend=backend, device=device, entities=int(entities), signs=int(signs),
                           export_ms=float(export_ms))
        except (ValueError, OSError, SyntaxError, KeyError) as exc:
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
    args.captures.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='run_', dir=args.captures.resolve()))
    print('PNG directory:', folder, flush=True)
    report = dict(standard='headless_png_launch_to_iend', size=SIZE, samples=1, background='transparent',
                  rounds=args.rounds, timeout_s=TIMEOUT, materials_sha256=digest(MATERIALS),
                  results={v: dict(exe_sha256=digest(PROGRAMS[v]), scenarios={}) for v in viewers})
    if 'blockscope' in viewers:
        report['results']['blockscope']['render_options'] = BLOCKSCOPE_OPTIONS
    if 'tuffviewer' in viewers:
        report['results']['tuffviewer']['entry'] = 'viewer::exportPng'
    for number, viewer, name, source in schedule(viewers, args.rounds):
        row = generate(viewer, source, folder / f'{viewer}_r{number:02}_{name}.png')
        row['round'] = number
        data = report['results'][viewer]
        data['scenarios'].setdefault(name, {'runs': []})['runs'].append(row)
        summarize(data, args.rounds)
        tmp = folder / 'results.tmp'
        tmp.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
        tmp.replace(folder / 'results.json')
        print(number, viewer, name, row['status'], row.get('launch_to_png_ms'),
              row.get('error') or row.get('stderr', ''), flush=True)
    for viewer, data in report['results'].items():
        print(viewer, 'five PNGs (ms):', data['five_png_ms'])


if __name__ == '__main__':
    main()
