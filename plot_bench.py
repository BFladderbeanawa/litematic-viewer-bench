"""Render the report from one complete benchmark JSON file."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
import numpy as np

VIEWERS = [('raxhine', 'RaXhine', '#4F9DFF'), ('tuffviewer', 'TuffViewer', '#34D399'),
           ('blockscope', 'Blockscope', '#F59E0B')]
PANELS = [('score', 'Overall score / 1000', False), ('load_ms', 'Load · ms', True),
          ('frame_ms', 'Frame · ms', True), ('peak_pb_mib', 'Peak private bytes · MiB', False),
          ('peak_ws_mib', 'Peak working set · MiB', False), ('peak_vram_mib', 'Peak dedicated VRAM · MiB', False),
          ('cpu_usage_pct', 'CPU %', False)]


def plot(summary, out):
    results = summary['results']
    names = sorted(results['raxhine']['scenarios'])
    if len(names) != 5 or any(results[v]['average_score'] is None for v, _, _ in VIEWERS):
        raise ValueError('Expected five scored scenes per viewer; check timings and HUD imports')
    fig = plt.figure(figsize=(15, 10), facecolor='#0F1117')
    grid = fig.add_gridspec(3, 3, left=.05, bottom=.085, right=.985, top=.88, wspace=.19, hspace=.46)
    axes = [fig.add_subplot(grid[0, :])] + [fig.add_subplot(grid[i, j]) for i in (1, 2) for j in range(3)]
    x = np.arange(5)
    for ax, (metric, title, log) in zip(axes, PANELS):
        ax.set_facecolor('#161922')
        ax.spines[:].set_visible(False)
        ax.tick_params(colors='#D1D5DB', length=0, pad=6)
        ax.grid(axis='y', color='#303748', linestyle='--')
        ax.set_axisbelow(True)
        score = metric == 'score'
        ax.set_title(title + ('   ↑' if score else '   ↓') + ('   (log)' if log else ''),
                     color='white', fontsize=12, loc='left', pad=9)
        ax.set_xticks(x, ['S1  City', 'S2  Models', 'S3  Translucency', 'S4  Entities', 'S5  Block entities']
                      if score else ['S1', 'S2', 'S3', 'S4', 'S5'])
        for i, (key, _, color) in enumerate(VIEWERS):
            for pos, name in zip(x + (i - 1) * .265, names):
                row = results[key]['scenarios'][name]
                val = row.get(metric)
                diagnostic = not score and metric not in summary['formula']
                timed_out = row.get('runs') and all(r['status'] == 'TIMEOUT' for r in row['runs'])
                if val is None or (log and val <= 0):
                    ax.text(pos, .03, 'Timeout' if timed_out else 'N/A', transform=ax.get_xaxis_transform(),
                            ha='center', color=color, fontsize=8, rotation=90 if timed_out else 0)
                    continue
                ax.bar(pos, val, width=.245, color=color, alpha=.4 if diagnostic else 1)
                span = row.get('variability', {}).get(metric)
                top = val
                if span and span['max'] > span['min']:
                    top = span['max']
                    ax.vlines(pos, span['min'], top, color='white', linewidth=1)
                    ax.hlines([span['min'], top], pos - .045, pos + .045, color='white', linewidth=1)
                label = f'{val:.2f}' if score else (f'{val:.1f}' if 0 < val < 100 else f'{val:.0f}')
                if score and timed_out:
                    label += ' (timeout)'
                ax.annotate(label, (pos, top), xytext=(0, 4), textcoords='offset points', ha='center',
                            color='#E5E7EB', fontsize=10 if score else 8, rotation=0 if score else 90)
        if log:
            ax.set_yscale('log')
            ax.set_ylim(1, max(10, ax.dataLim.ymax * 6))
        else:
            ax.set_ylim(0, 1000 if score else max(1, ax.dataLim.ymax * 1.34))
    rounds = summary.get('rounds', 1)
    mode = f'{rounds} rounds · median and min–max' if rounds > 1 else 'Single round'
    fig.text(.05, .958, 'Litematic Viewer Pentathlon   /   ' + mode, fontsize=18, color='white', weight='bold')
    fig.legend(handles=[Patch(color=c, label=f"{label}   {results[v]['average_score']:.2f}") for v, label, c in VIEWERS],
               ncol=3, loc='upper left', bbox_to_anchor=(.043, .948), frameon=False, labelcolor='white', fontsize=11)
    fig.text(.05, .033, '1920 × 1080 target   |   Native intervals / F3 redraw / offscreen render use different timing boundaries.   '
             'Dim bars: recorded only, not scored.', color='#B6C1D5', fontsize=10)
    fig.savefig(out, dpi=150)
    plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('results', nargs='?', type=Path, default=Path('bench_results.json'))
    parser.add_argument('--output', default='bench_comparison.png')
    args = parser.parse_args()
    plot(json.loads(args.results.read_text(encoding='utf-8')), args.output)
