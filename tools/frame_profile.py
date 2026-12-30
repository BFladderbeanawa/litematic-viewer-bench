"""Encode measured durations for VS Code, one clock per file, not stack samples."""
import json
import math
from pathlib import Path
import sys


PHASES = ('Events, frame setup and camera', 'Projection::draw (includes waits)',
          'Display::upload', 'UI after upload', 'Display::present')


def duration_profile(title, spans):
    """Spans are (path below title, milliseconds), in measurement order."""
    nodes, ids, samples, deltas = [], {}, [], []

    def node(parent, name):
        key = parent, name
        if key not in ids:
            frame = dict(functionName=name, scriptId='0', url='', lineNumber=-1, columnNumber=-1)
            ids[key] = len(nodes) + 1
            nodes.append(dict(id=ids[key], callFrame=frame, hitCount=0, children=[]))
            if parent:
                nodes[parent - 1]['children'].append(ids[key])
        return ids[key]

    track = node(node(0, '(root)'), title)
    elapsed = 0.0
    previous = 0
    for path, duration in spans:
        if not math.isfinite(duration) or duration < 0:
            raise ValueError(f'invalid duration for {path}: {duration}')
        # Each sample owns the interval up to the next timestamp (or endTime).
        # Rounding absolute boundaries avoids accumulating sub-microsecond error.
        start = round(elapsed)
        elapsed += duration * 1000
        if round(elapsed) == start:
            continue
        index = track
        for name in path:
            index = node(index, name)
        nodes[index - 1]['hitCount'] += 1
        samples.append(index)
        deltas.append(start - previous)
        previous = start
    if not samples:
        raise ValueError(f'empty profile: {title}')
    return dict(nodes=nodes, samples=samples, timeDeltas=deltas, startTime=0, endTime=round(elapsed))


def write_profile(path, profile):
    with path.open('x', encoding='utf-8') as out:
        json.dump(profile, out, separators=(',', ':'), allow_nan=False)
    print('VS Code:', path)


def _partition(spans, expected, label):
    if not expected > 0 or not math.isclose(sum(ms for _, ms in spans), expected, abs_tol=1e-6):
        raise ValueError(f'{label} durations do not match the native total')
    return spans


def _wall(report, frames):
    phases = report['phases_ms']
    details = report.get('draw_details')
    if (not phases or len(phases) != frames - 1 or len(report['frames']) != len(phases)
            or (details is not None and len(details) != len(phases))):
        raise ValueError('incomplete motion capture')
    for i, (row, times) in enumerate(zip(phases, report['frames'])):
        _partition(zip(PHASES, row, strict=True), times[0], 'Present interval')
        for name, ms in zip(PHASES, row):
            if details is not None and name == PHASES[1]:
                draw = _partition(details[i]['wall_ms'], ms, 'Projection::draw')
                for child, duration in draw:
                    yield (name, child), duration
            else:
                yield (name,), ms


def _gpu(report):
    for detail, times in zip(report['draw_details'], report['frames'], strict=True):
        spans = _partition(detail['gpu_ms'], times[2], 'GPU timestamps')
        for name, duration in spans:
            yield (name,), duration


def convert(report, frames):
    return duration_profile('Tuff motion frame (wall time)', _wall(report, frames))


if __name__ == '__main__':
    source = Path(sys.argv[1])
    data = json.loads(source.read_text(encoding='utf-8'))
    wall = convert(data, int(sys.argv[2]))
    if 'draw_details' in data:
        gpu = duration_profile('Tuff GPU timestamps (overlap wall time)', _gpu(data))
        write_profile(source.with_suffix('.gpu.cpuprofile'), gpu)
    write_profile(source.with_suffix('.cpuprofile'), wall)
    print('Wall time includes waits. GPU work overlaps it. Neither track is CPU stack sampling.')
