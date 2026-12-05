#!/usr/bin/env python3
"""Export publication figures as vector PDFs and 300 dpi PNGs."""

import argparse
import csv
import json
import os
from pathlib import Path

from bench_protocol import ROOT

os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "build/matplotlib"))
os.environ.setdefault("XDG_CACHE_HOME", str(ROOT / "build/cache"))
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import TwoSlopeNorm
from matplotlib.ticker import NullLocator
import numpy as np

from run_experiments import KIB, MIB, PATTERNS

LABEL = {
    "async": "Async memcpy", "sync": "Sync memcpy", "adaptive_copy": "Adaptive selection",
    "non_temporal": "STNP / streaming", "temporal": "Explicit temporal",
    "window_adaptive": "Adaptive window",
    **{f"prefetch_{n}": f"Prefetch {n}" for n in (1, 2, 4, 8)},
    **{f"window_{n}": f"Window {n}" for n in (1, 2, 4, 8, 16)},
}
COLORS = {
    "async": "#394755", "sync": "#0060a8", "adaptive_copy": "#117c65",
    "non_temporal": "#aa530c", "temporal": "#8f6425", "window_adaptive": "#a64069",
    "prefetch": "#584faa", "copy_window": "#a64069", "affinity": "#2e807e",
}
PATTERN_NAMES = ("Sequential", "Strided", "Random lines", "Random segments")
EVAL = ("async", "sync", "adaptive_copy", "temporal", "non_temporal", "prefetch_1",
        "prefetch_2", "prefetch_4", "prefetch_8", "window_1", "window_2", "window_4",
        "window_8", "window_16", "window_adaptive")

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9, "axes.titlesize": 10,
    "axes.labelsize": 9, "axes.spines.top": False, "axes.spines.right": False,
    "axes.axisbelow": True, "grid.color": "#dbe0e5", "grid.linewidth": 0.55,
    "legend.frameon": False, "figure.dpi": 125, "pdf.fonttype": 42, "savefig.dpi": 300,
    "axes.labelcolor": "#233142", "xtick.color": "#233142", "ytick.color": "#233142",
})


def label(method):
    return LABEL.get(method, method.replace("_", " ").title())


def color(method):
    return COLORS.get(method, COLORS.get(method.split("_")[0], "#a64069"))


def size_label(value):
    return f"{value / MIB:g} MiB" if value >= MIB else f"{value / KIB:g} KiB"


def save(fig, figure_dir, name):
    for file_type in ("png", "pdf"):
        fig.savefig(figure_dir / f"{name}.{file_type}", bbox_inches="tight",
                    facecolor="white", pad_inches=0.08)
    plt.close(fig)


def load(path):
    with path.open(newline="") as file:
        return list(csv.DictReader(file))


def match(row, **fields):
    return all(row[field] == str(value) for field, value in fields.items())


def anchor(rows, **overrides):
    defaults = dict(segment_bytes=4096, pattern="sequential", reuse=1, gap="short",
                    pressure="low", bursty=0)
    defaults.update(overrides)
    return [r for r in rows if match(r, **defaults)]


def series(rows, method, ordering="size_bytes"):
    return sorted([row for row in rows if row["method"] == method],
                  key=lambda row: int(row[ordering]))


def line_plot(ax, rows, methods, x_values, metric, divisor=1, bands=False, categorical=False):
    for index, method in enumerate(methods):
        selected = series(rows, method)
        if not selected:
            continue
        x = x_values(selected) if callable(x_values) else x_values
        y = np.asarray([float(row[metric]) / divisor for row in selected])
        ax.plot(x, y, marker=("o", "s", "D", "^", "P", "v", "X")[index % 7],
                ms=4, lw=1.45, color=color(method), label=label(method))
        if bands:
            lo = [float(row["speedup_ci_low"]) for row in selected]
            hi = [float(row["speedup_ci_high"]) for row in selected]
            ax.fill_between(x, lo, hi, color=color(method), alpha=.13, linewidth=0)
    ax.grid(axis="y")
    if not categorical:
        ax.set_xticks(sorted({int(row["size_bytes"]) for row in rows}))
        ax.set_xticklabels([size_label(value) for value in ax.get_xticks()], rotation=32,
                           ha="right", rotation_mode="anchor")


def size_figures(rows, methods, out):
    cohort = anchor(rows)
    x = lambda selected: [int(r["size_bytes"]) for r in selected]
    fig, ax = plt.subplots(figsize=(7.1, 3.4), layout="constrained")
    ax.set_xscale("log", base=2)
    ax.set_yscale("log")
    line_plot(ax, cohort, methods, x, "e2e_ns_median", divisor=1000)
    ax.set(xlabel="Copy size", ylabel="Median end-to-end latency (µs)",
           title="Sequential, 4 KiB segments · short gap · 1 access · low pressure")
    ax.legend(ncol=3, loc="upper left")
    save(fig, out, "copy_size_latency")

    fig, axes = plt.subplots(1, 2, figsize=(8.7, 3.3), sharey=True, layout="constrained")
    for ax, pattern, title in zip(axes, ("sequential", "random_segments"),
                                  ("Sequential", "Random segment order")):
        data = anchor(rows, pattern=pattern)
        ax.set_xscale("log", base=2)
        ax.set_yscale("log", base=2)
        line_plot(ax, data, [method for method in methods if method != "async"],
                  x, "speedup", bands=True)
        ax.axhline(1, color=COLORS["async"], ls="--", lw=1)
        ax.set(xlabel="Copy size", title=title)
    axes[0].set_ylabel("Speedup over async memcpy (×)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside upper center", ncol=5)
    fig.supxlabel("4 KiB segments · short gap · 1 access · low pressure · bands are 95% bootstrap CIs",
                  fontsize=8)
    save(fig, out, "copy_size_speedup")


def interval(ax, x, row, method):
    y = float(row["speedup"])
    lo = float(row["speedup_ci_low"])
    hi = float(row["speedup_ci_high"])
    ax.vlines(x, lo, hi, color=color(method), lw=1.2)
    ax.plot(x, lo, marker="_", ms=4, color=color(method))
    ax.plot(x, hi, marker="_", ms=4, color=color(method))
    ax.plot(x, y, "o", ms=4, color=color(method))


def constrain_speedup(axes, rows):
    lower = min([1.0] + [float(r["speedup_ci_low"]) for r in rows])
    upper = max([1.0] + [float(r["speedup_ci_high"]) for r in rows])
    margin = max(.12, np.log2(upper / lower) * .06)
    limits = lower / 2 ** margin, upper * 2 ** margin
    ticks = [2. ** p for p in range(-9, 10) if limits[0] <= 2. ** p <= limits[1]]
    for ax in axes:
        ax.set_ylim(*limits)
        ax.set_yticks(ticks, [f"{tick:g}" for tick in ticks])
        ax.yaxis.set_minor_locator(NullLocator())


def categorical(rows, methods, field, values, names, out, file_name):
    fig, axes = plt.subplots(1, 2, figsize=(8.0, 3.1), sharey=True, layout="constrained")
    shown = []
    for ax, size in zip(axes, (256 * KIB, 4 * MIB)):
        ax.set_title(size_label(size))
        for index, method in enumerate(methods):
            for loc, value in enumerate(values):
                data = anchor(rows, **{"method": method, "size_bytes": size, field: value})
                if data:
                    shown.extend(data)
                    interval(ax, loc + (index - (len(methods) - 1) / 2) * .13, data[0], method)
        ax.set_xticks(range(len(names)), names)
        ax.tick_params(axis="x", labelrotation=14 if field == "pattern" else 0)
        ax.set_yscale("log", base=2)
        ax.axhline(1, ls="--", lw=1, color=COLORS["async"])
        ax.grid(axis="y")
    axes[0].set_ylabel("Speedup over async memcpy (×)")
    constrain_speedup(axes, shown)
    handles = [plt.Line2D([], [], color=color(m), marker="o", ls="", label=label(m)) for m in methods]
    fig.legend(handles=handles, loc="outside upper center", ncol=5)
    fig.supxlabel("4 KiB segments · short gap · low pressure · 95% bootstrap CIs", fontsize=8)
    save(fig, out, file_name)


def window_figure(rows, out):
    names = ("async", "window_1", "window_2", "window_4", "window_8", "window_16", "window_adaptive")
    profiles = [dict(pattern="sequential"), dict(pattern="random_segments"),
                dict(pattern="random_segments", gap="medium", pressure="high", reuse=5, bursty=1)]
    fig, axes = plt.subplots(1, 3, figsize=(9.4, 3.2), sharey=True, layout="constrained")
    shown = []
    for ax, profile, title in zip(axes, profiles,
                                  ("Sequential", "Random segments", "Random segments, bursty")):
        for i, method in enumerate(names):
            data = anchor(rows, method=method, size_bytes=4 * MIB, **profile)
            if data:
                shown.extend(data)
                interval(ax, i, data[0], method)
        ax.set_xticks(range(len(names)), ("∞", "1", "2", "4", "8", "16", "Adapt."))
        ax.set(xlabel="Max. unconsumed segments", title=title)
        ax.set_yscale("log", base=2)
        ax.axhline(1, ls="--", lw=1, color=COLORS["async"])
        ax.grid(axis="y")
    constrain_speedup(axes, shown)
    axes[0].set_ylabel("Speedup over unlimited async (×)")
    fig.supxlabel("4 MiB copies · 4 KiB segments · error bars are 95% bootstrap CIs", fontsize=8)
    save(fig, out, "copy_window_size")


def comparison_figure(rows, methods, out):
    cohorts = [
        ("16 KiB · sequential", dict(size_bytes=16 * KIB)),
        ("4 MiB · random segments", dict(size_bytes=4 * MIB, pattern="random_segments")),
        ("4 MiB · random lines, 20 passes",
         dict(size_bytes=4 * MIB, pattern="random_within_segment", reuse=20,
              gap="long", pressure="medium")),
    ]
    fig, axes = plt.subplots(1, 3, figsize=(8.8, 3.1), sharey=True, layout="constrained")
    shown = []
    for ax, (title, profile) in zip(axes, cohorts):
        for i, method in enumerate(methods):
            data = anchor(rows, method=method, **profile)
            if data:
                shown.extend(data)
                interval(ax, i, data[0], method)
        ax.axhline(1, color=COLORS["async"], ls="--", lw=1)
        ax.set(title=title)
        ax.set_yscale("log", base=2)
        ax.set_xticks(range(len(methods)), [label(m) for m in methods], rotation=37, ha="right")
        ax.grid(axis="y")
    constrain_speedup(axes, shown)
    axes[0].set_ylabel("Speedup over async memcpy (×)")
    fig.supxlabel("4 KiB segments · 95% bootstrap CIs · long gap and medium pressure in right panel",
                  fontsize=8)
    save(fig, out, "method_comparison")


def speed_ticks(ax, limits):
    start, end = limits
    values = [2. ** power for power in range(-8, 8) if start <= 2. ** power <= end]
    ax.set_xticks(values, [f"{value:g}×" for value in values])
    ax.xaxis.set_minor_locator(NullLocator())


def overall(ranking, out):
    fig, ax = plt.subplots(figsize=(6.6, 4.8), layout="constrained")
    ranking = sorted(ranking, key=lambda row: float(row["geomean_speedup"]))
    for i, row in enumerate(ranking):
        med, lo, hi = (float(row[key]) for key in ("geomean_speedup", "ci_low", "ci_high"))
        ax.hlines(i, lo, hi, lw=1.7, color=color(row["method"]))
        ax.plot(med, i, "o", ms=4, color=color(row["method"]))
    ax.set_xscale("log", base=2)
    ax.axvline(1, color=COLORS["async"], ls="--", lw=1)
    ax.set_yticks(range(len(ranking)), [label(row["method"]) for row in ranking])
    ax.set_xlabel("Geometric mean speedup over async memcpy")
    ax.grid(axis="x")
    speed_ticks(ax, ax.get_xlim())
    panel_size = ranking[0]["workloads"]
    ax.set_title(f"{panel_size} held-out workloads · fixed-panel 95% bootstrap CIs", loc="left")
    save(fig, out, "overall_method_ranking")


def heatmap(rows, out):
    names = [method for method in EVAL if method != "async" and
             any(r["method"] == method for r in rows)]
    sizes = sorted({int(r["size_bytes"]) for r in anchor(rows)})
    values = np.array([[float(anchor(rows, method=m, size_bytes=size)[0]["speedup"])
                        for size in sizes] for m in names])
    exponents = np.log2(values)
    extent = max(1, float(np.max(np.abs(exponents))))
    fig, ax = plt.subplots(figsize=(8.1, 4.8), layout="constrained")
    raster = ax.imshow(exponents, cmap="RdBu", aspect="auto",
                       norm=TwoSlopeNorm(vmin=-extent, vcenter=0, vmax=extent))
    ax.set_xticks(range(len(sizes)), [size_label(size) for size in sizes], rotation=25, ha="right")
    ax.set_yticks(range(len(names)), [label(method) for method in names])
    for i, row in enumerate(values):
        for j, value in enumerate(row):
            ax.text(j, i, f"{value:.2g}", ha="center", va="center", fontsize=7.5,
                    color="white" if abs(exponents[i, j]) > extent * .56 else "#192330")
    bar = fig.colorbar(raster, label="Speedup over async memcpy (×)", shrink=.88)
    ticks = list(range(-int(extent), int(extent) + 1, 2))
    if 0 not in ticks:
        ticks = sorted(ticks + [0])
    bar.set_ticks(ticks, labels=[f"{2. ** tick:g}×" for tick in ticks])
    ax.set(xlabel="Copy size", title="Sequential · 4 KiB segments · short gap · 1 access · low pressure")
    save(fig, out, "speedup_heatmap")


def probe_figure(rows, methods, out):
    fig, axes = plt.subplots(1, 2, figsize=(7.7, 3.2), sharey=True, layout="constrained")
    for ax, size in zip(axes, (256 * KIB, 4 * MIB)):
        ax.set_title(size_label(size))
        for method in methods:
            data = [anchor(rows, method=method, size_bytes=size, pressure=level)
                    for level in ("low", "medium", "high")]
            if all(data):
                ax.plot(range(3), [float(items[0]["hot_probe_ns_median"]) / 1000 for items in data],
                        "-o", ms=4, color=color(method), label=label(method))
        ax.set_xticks(range(3), ("32 KiB", "2 MiB", "20 MiB"))
        ax.set_yscale("log")
        ax.grid(axis="y")
        ax.set_xlabel("Pre-touched working set")
    axes[0].set_ylabel("Post-copy probe median (µs)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside upper center", ncol=5)
    save(fig, out, "hot_working_set_probe")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--results", type=Path, default=ROOT / "results")
    cli.add_argument("--figures", type=Path, default=ROOT / "figures")
    args = cli.parse_args()
    args.figures.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((args.results / "run_manifest.json").read_text())
    if manifest["nt_backend"] == "aarch64_stnp_hint":
        LABEL["non_temporal"] = "STNP hint"
    rows = [r for r in load(args.results / "summary.csv") if r["phase"] == "evaluation"]
    ranking = [r for r in load(args.results / "method_ranking.csv") if r["phase"] == "evaluation"]
    prefetch = next(r["method"] for r in ranking if r["family"] == "prefetch")
    nt = ["non_temporal"] if any(r["method"] == "non_temporal" for r in ranking) else []
    methods = ["async", "sync", "adaptive_copy", *nt, prefetch]
    size_figures(rows, methods, args.figures)
    categorical(rows, methods[1:], "pattern", PATTERNS, PATTERN_NAMES, args.figures, "access_pattern")
    categorical(rows, methods[1:], "reuse", (1, 5, 20), ("1 pass", "5 passes", "20 passes"),
                args.figures, "data_reuse")
    window_figure(rows, args.figures)
    comparison_figure(rows, methods[1:], args.figures)
    overall(ranking, args.figures)
    heatmap(rows, args.figures)
    probe_figure(rows, methods, args.figures)


if __name__ == "__main__":
    main()
