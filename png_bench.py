"""Time native, single-image PNG workflows on Windows, not viewport FPS."""
import argparse
import collections
import gzip
import hashlib
import json
import os
from pathlib import Path
import statistics
import tempfile
import time

import nbtlib
import numpy as np
from PIL import Image

import bench_metrics
from bench_suite import BS_EXE, HEAVY_SCENARIOS, ROOT, SCENARIOS, SUITE_DIR, schedule


SIZE = (3840, 2160)
TUFF_PNG = ROOT / 'build-tuff-v014' / 'tuff' / 'tuff_png.exe'
CLIENT_SHA256 = '56b71336d2b4fdffd197f56595b0da93e32a946f78f382a299b8f4b92758bb0f'
# Half-open Blockscope render bounds, checked on every render.
# S2 includes models extending outside the 192 x 160 x 192 block volume.
BOUNDS = {
    'S1_HeteroCity': (0, 0, 0, 256, 192, 256),
    'S2_ComplexModels': (-1, -1, -1, 193, 161, 193),
    'S3_TranslucentDepth': (0, 0, 0, 192, 128, 192),
    'S4_EntityLayers': (0, 0, 0, 128, 96, 128),
    'S5_BlockEntityMix': (0, 0, 0, 128, 96, 128),
}
BOUNDS.update({f'{name}_Heavy': bounds for name, bounds in BOUNDS.items()})
BOUNDS['S1_HeteroCity_Heavy'] = (0, 0, 0, 320, 256, 320)
PROGRAMS = {'tuffviewer': TUFF_PNG, 'blockscope': BS_EXE}
BLOCKSCOPE_OPTIONS = ['--width', str(SIZE[0]), '--height', str(SIZE[1]), '--supersample', '2',
                      '--yaw', '45', '--elevation', '30', '--lighting', 'simple-ao-v1',
                      '--background', 'transparent', '--backend', 'auto', '--force-limits', '--json']
TIMEOUT = 180
IEND = b'\x00\x00\x00\x00IEND\xaeB`\x82'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _vanilla_sources(folder, scenarios=SCENARIOS):
    sources = dict(scenarios)
    # The legacy viewer fixture uses a nonexistent block ID. Preserve its block
    # indices, properties and positions, and leave the historical input untouched.
    name = 'S2_ComplexModels'
    if name not in sources:
        return sources
    scene = nbtlib.load(sources[name])
    for region in scene['Regions'].values():
        for state in region['BlockStatePalette']:
            if state['Name'] == 'minecraft:copper_slab':
                state['Name'] = nbtlib.String('minecraft:cut_copper_slab')
    sources[name] = folder / sources[name].name
    with gzip.GzipFile(sources[name], 'wb', compresslevel=6, mtime=0) as stream:
        scene.write(stream)
    return sources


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
        rgba = hashlib.sha256(image.tobytes()).hexdigest()
        bounds = image.getbbox()
    return dict(file=path.name, bytes=path.stat().st_size, sha256=digest(path), rgba_sha256=rgba,
                visible_bbox=bounds)


def generate(viewer, source, output, materials):
    if output.exists():
        raise FileExistsError(output)
    exe = PROGRAMS[viewer]
    bounds = BOUNDS[source.stem]
    env = None
    if viewer == 'blockscope':
        cmd = [exe, 'render', source, '--output', output, '--client-jar', materials, *BLOCKSCOPE_OPTIONS]
    else:
        cmd = [exe, source, materials, output, *map(str, bounds)]
        # Independent suites start with an empty Tuff cache. Later processes in
        # the same suite may reuse it without touching the desktop viewer cache.
        env = dict(os.environ, TUFF_PIPELINE_CACHE_LOG='1',
                   TUFF_PIPELINE_CACHE_DIR=str(output.parent.resolve() / 'pipeline-cache'))
    with tempfile.TemporaryFile() as log, tempfile.TemporaryFile() as errors:
        with bench_metrics.measured(cmd, TIMEOUT, cwd=exe.parent, stdout=log, stderr=errors, env=env) as monitor:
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
                details = report['renderReport']
                box = details['renderBounds']
                row['supersample'] = report['supersample']
                row['internal_size'] = [report['internalWidth'], report['internalHeight']]
                row['diagnostics'] = collections.Counter(d['code'] for d in details['diagnostics'])
                counts = details['entities']
                row.update(entities=counts['rendered'], missing_textures=counts['missingTextures'],
                           cutout_quads=counts['cutoutQuads'])
                if tuple(box['min'] + box['maxExclusive']) != bounds:
                    raise ValueError(f'Camera bounds changed: {box}')
                if row['internal_size'] != [2 * dim for dim in SIZE]:
                    raise ValueError('Incorrect internal resolution')
                if not (details['content']['includeEntities'] and details['content']['includeBlockEntityDetails']):
                    raise ValueError('Scene details disabled')
            else:
                lines = log.read().decode('utf-8', 'replace').splitlines()
                result_line = next((line for line in reversed(lines) if line.startswith('Vulkan\t')),
                                   None)
                if result_line is None:
                    raise ValueError('missing tuff_png result line')
                backend, device, entities, signs, export_ms, ssaa, loaded, generated, stages = result_line.split('\t')
                errors.seek(0)
                row['pipeline_cache'] = [line.removeprefix('[PipelineCache] ') for line in
                                         errors.read().decode('utf-8', 'replace').splitlines()
                                         if line.startswith('[PipelineCache] ')]
                row['stages_ms'] = json.loads(stages)
                row.update(backend=backend, device=device, entities=int(entities), signs=int(signs),
                           export_ms=float(export_ms), supersample=int(ssaa),
                           materials_loaded=int(loaded), generated_fallback=int(generated))
                if row['materials_loaded'] <= 0 or row['generated_fallback']:
                    raise ValueError('TuffViewer did not use exclusively vanilla textures')
                expected_signs = 24576 if source.stem.endswith('_Heavy') else 12288
                if source.stem.startswith('S5_') and row['signs'] != expected_signs:
                    raise ValueError('Incomplete sign layer')
            if row['supersample'] != 2:
                raise ValueError('Expected 2x2 supersampling')
            expected_entities = 49152 if source.stem.endswith('_Heavy') else 24576
            if source.stem.startswith('S4_') and row['entities'] != expected_entities:
                raise ValueError('Incomplete entity layer')
        except (ValueError, OSError, SyntaxError, KeyError) as exc:
            return dict(row, status='INVALID_OUTPUT', error=str(exc))
    row['launch_to_png_ms'] = round((end - monitor.start) * 1000, 2)
    return row


def _compare_images(folder, results):
    # Measure composition separately from color, outside all timed runs.
    comparisons = {}
    for name in results['tuffviewer']['scenarios']:
        images = []
        for viewer in results.values():
            scene = viewer['scenarios'][name]
            if 'median_ms' not in scene:
                break
            run = min(scene['runs'], key=lambda r: abs(r['launch_to_png_ms'] - scene['median_ms']))
            with Image.open(folder / run['file']) as image:
                images.append(np.asarray(image))
        if len(images) != 2:
            continue
        a, b = images
        left, right = a[:, :, 3] != 0, b[:, :, 3] != 0
        comparisons[name] = dict(
            alpha_iou=np.count_nonzero(left & right) / np.count_nonzero(left | right),
            differing_pixels=np.count_nonzero(np.any(a != b, axis=2)))
    return comparisons


def summarize(report):
    # Timings remain available for diagnosis, but never rank unequal images.
    results = report['results']
    rounds = report['rounds']
    quality = report['quality'] = {}
    for name in report['source_sha256']:
        paired = []
        for viewer in results.values():
            scene = viewer['scenarios'].get(name)
            if not scene:
                continue
            runs = scene['runs']
            values = [r['launch_to_png_ms'] for r in runs if r['status'] == 'OK']
            scene['successful_runs'] = len(values)
            if len(values) != rounds or len(runs) != rounds:
                continue
            if len({(r['backend'], r.get('device')) for r in runs}) != 1:
                continue
            median = statistics.median(values)
            scene.update(median_ms=median, min_ms=min(values), max_ms=max(values),
                         mad_ms=statistics.median(abs(t - median) for t in values))
            paired.extend(runs)
        if len(paired) != len(results) * rounds:
            quality[name] = 'INCOMPLETE_OR_UNSTABLE'
        elif results.keys() != PROGRAMS.keys():
            quality[name] = 'UNPAIRED'
        elif any(r.get('diagnostics') or r.get('missing_textures') or r.get('generated_fallback') for r in paired):
            quality[name] = 'CONTENT_DIAGNOSTICS'
        elif len({r['rgba_sha256'] for r in paired}) != 1:
            quality[name] = 'PIXEL_MISMATCH'
        else:
            quality[name] = 'MATCH'
    for viewer in results.values():
        viewer['five_png_ms'] = (round(sum(s['median_ms'] for s in viewer['scenarios'].values()), 2)
                                 if all(q == 'MATCH' for q in quality.values()) else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('viewers', nargs='*', help='tuffviewer and/or blockscope')
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--heavy', action='store_true', help='render the generated S1–S5 _Heavy fixtures')
    parser.add_argument('--blockscope-exe', type=Path, default=BS_EXE,
                        help='Blockscope executable (default: the configured 0.6.1 build)')
    parser.add_argument('--blockscope-commit', default=None,
                        help='source commit to record for a custom Blockscope executable')
    parser.add_argument('--captures', type=Path, default=SUITE_DIR / 'png')
    parser.add_argument('--client-jar', required=True, type=Path, help='Official Minecraft Java 1.20.1 client JAR')
    args = parser.parse_args()
    viewers = args.viewers or list(PROGRAMS)
    if args.rounds < 1 or len(set(viewers)) != len(viewers) or set(viewers) - PROGRAMS.keys():
        parser.error('use positive rounds and distinct native exporters: tuffviewer, blockscope')
    PROGRAMS['blockscope'] = args.blockscope_exe.resolve()
    if args.blockscope_commit and ('blockscope' not in viewers or PROGRAMS['blockscope'] == BS_EXE):
        parser.error('--blockscope-commit requires a custom Blockscope executable and a Blockscope run')
    scenarios = HEAVY_SCENARIOS if args.heavy else SCENARIOS
    if args.heavy and not all(path.is_file() for _, path in scenarios):
        parser.error('missing fixtures; run: python generate.py bench_suite --heavy-suite')
    materials = args.client_jar.resolve()
    if not materials.is_file() or digest(materials) != CLIENT_SHA256:
        parser.error('Expected unmodified Minecraft Java 1.20.1 client JAR; no fallback allowed')
    args.captures.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='run_', dir=args.captures.resolve()))
    print('PNG directory:', folder, flush=True)
    sources = _vanilla_sources(folder, scenarios)
    report = dict(standard='headless_png_launch_to_iend_4k_ssaa2_vanilla_16x16', size=SIZE,
                  samples_per_pixel=4,
                  materials='Minecraft Java 1.20.1 client.jar; native 16x16 textures',
                  supersample=2, background='transparent', quality_gate='decoded RGBA equality',
                  camera=dict(projection='orthographic', yaw=45, elevation=30, padding_px=16,
                              bounds={name: BOUNDS[name] for name in sources}),
                  rounds=args.rounds, timeout_s=TIMEOUT, materials_sha256=CLIENT_SHA256,
                  source_sha256={name: digest(path) for name, path in sources.items()},
                  results={v: dict(exe_sha256=digest(PROGRAMS[v]), scenarios={}) for v in viewers})
    if 'blockscope' in viewers:
        report['results']['blockscope'].update(
            version='0.6.1' if PROGRAMS['blockscope'] == BS_EXE else 'custom',
            source_commit=args.blockscope_commit, render_options=BLOCKSCOPE_OPTIONS)
    if 'tuffviewer' in viewers:
        report['results']['tuffviewer'].update(entry='tuff::render::Renderer::exportPng',
                                             release='v0.1.4', revision='3f57ed17ddc9ef08218b9ba21c09d2a8d53027fd',
                                             pipeline_cache_scope='per suite')
    total = args.rounds * len(viewers) * len(scenarios)
    for index, (number, viewer, name, _) in enumerate(schedule(viewers, args.rounds, scenarios), 1):
        row = generate(viewer, sources[name], folder / f'{viewer}_r{number:02}_{name}.png', materials)
        row['round'] = number
        data = report['results'][viewer]
        data['scenarios'].setdefault(name, {'runs': []})['runs'].append(row)
        summarize(report)
        if index == total and len(viewers) == 2:
            report['comparison'] = _compare_images(folder, report['results'])
        tmp = folder / 'results.tmp'
        tmp.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
        tmp.replace(folder / 'results.json')
        print(number, viewer, name, row['status'], row.get('launch_to_png_ms'),
              row.get('error') or row.get('stderr', ''), flush=True)
    print('Quality:', report['quality'])
    for viewer, data in report['results'].items():
        print(viewer, 'five PNGs (ms):', data['five_png_ms'])


if __name__ == '__main__':
    main()
