#!/usr/bin/env python3
"""Run calibration, screening, held-out evaluation and combination trials."""

import argparse
import csv
import datetime
import hashlib
import itertools
import json
import math
import random
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from bench_protocol import Benchmark, COUNTERS, METRICS, ROOT, backend

KIB = 1024
MIB = 1024 * KIB
PATTERNS = ("sequential", "strided", "random_within_segment", "random_segments")
GAPS = {"immediate": 0, "short": 256, "medium": 4096, "long": 65536}
PRESSURE = {"low": 32 * KIB, "medium": 2 * MIB, "high": 20 * MIB}
MASTER_SEED = 20261204


@dataclass(frozen=True)
class Workload:
    size_bytes: int
    segment_bytes: int = 4096
    pattern: str = "sequential"
    reuse: int = 1
    gap: str = "short"
    pressure: str = "low"
    bursty: int = 0

    @property
    def key(self):
        return (f"{self.size_bytes}:{self.segment_bytes}:{self.pattern}:"
                f"{self.reuse}:{self.gap}:{self.pressure}:{self.bursty}")


@dataclass(frozen=True)
class Method:
    name: str
    family: str
    mode: int = 1
    kernel: int = 0
    prefetch: int = 0
    window: int = 0
    app_cpu: int = -1
    worker_cpu: int = -1
    threshold: int = 0
    gap_bonus: int = 0
    reuse_penalty: int = 0


ASYNC = Method("async", "baseline")
SYNC = Method("sync", "baseline", mode=0)


def calibration_workloads():
    sizes = [2 * KIB, 8 * KIB, 32 * KIB, 128 * KIB, 512 * KIB, 2 * MIB, 8 * MIB]
    return [
        Workload(size, (1024, 4096, 16384)[i % 3], PATTERNS[(i + j) % 4],
                 (1, 5, 20)[(i + j) % 3], tuple(GAPS)[(i + 2 * j) % 4],
                 tuple(PRESSURE)[(i + j) % 3])
        for i, size in enumerate(sizes) for j in range(2)
    ] + [
        Workload(128 * KIB, 1024, "sequential", 1, "long", "medium"),
        Workload(8 * MIB, 16384, "random_within_segment", 20, "immediate", "low"),
        *(Workload(size, segment, "sequential", reuse, gap, "low")
          for size, segment in ((32 * KIB, 4096), (2 * MIB, 16384),
                                (12 * MIB, 16384), (24 * MIB, 16384))
          for reuse, gap in ((1, "immediate"), (1, "long"), (20, "long"))),
    ]


def screening_workloads():
    return [
        Workload(4 * KIB, 512, "sequential", 1, "immediate", "medium"),
        Workload(16 * KIB, 1024, "random_within_segment", 5, "short", "high"),
        Workload(64 * KIB, 16384, "strided", 20, "medium", "medium"),
        Workload(256 * KIB, 1024, "random_segments", 1, "immediate", "medium"),
        Workload(1 * MIB, 512, "sequential", 1, "long", "medium"),
        Workload(4 * MIB, 16384, "random_within_segment", 1, "long", "high"),
        Workload(4 * MIB, 4096, "sequential", 20, "medium", "high"),
        Workload(16 * MIB, 16384, "random_segments", 5, "medium", "high", 1),
    ]


def evaluation_workloads():
    sizes = [KIB, 4 * KIB, 16 * KIB, 64 * KIB, 256 * KIB, MIB, 4 * MIB, 16 * MIB, 32 * MIB]
    panel = {Workload(size) for size in sizes}
    for size in (256 * KIB, 4 * MIB):
        base = Workload(size)
        for field, values in (
            ("segment_bytes", (512, 1024, 4096, 16384)), ("pattern", PATTERNS),
            ("reuse", (1, 5, 20)), ("gap", GAPS), ("pressure", PRESSURE),
        ):
            panel.update(replace(base, **{field: value}) for value in values)
        for pattern in ("sequential", "random_segments", "random_within_segment"):
            panel.add(Workload(size, 4096, pattern, 5, "medium", "high", 1))
            panel.add(Workload(size, 4096, pattern, 20, "long", "medium"))
    panel.update(Workload(size, 4096, "random_segments") for size in sizes)
    panel.update(Workload(size, 4096, "sequential", 1, "long") for size in (64 * KIB, 16 * MIB))
    return sorted(panel, key=lambda w: (w.size_bytes, w.segment_bytes, w.key))


def combinations_workloads():
    return [replace(Workload(size, segment_bytes=16384), pattern=pattern, pressure=pressure,
                    gap=gap, reuse=reuse, bursty=bursty)
            for size in (64 * KIB, MIB, 16 * MIB)
            for pattern, gap, reuse, pressure, bursty in (
                ("sequential", "immediate", 1, "low", 0),
                ("sequential", "long", 5, "high", 0),
                ("random_segments", "short", 1, "medium", 0),
                ("random_within_segment", "medium", 20, "high", 1),
            )]


def policy_candidates():
    return [
        Method(f"t{threshold}_g{bonus}_r{penalty}", "adaptive_copy", mode=2,
               threshold=threshold, gap_bonus=bonus, reuse_penalty=penalty)
        for threshold, bonus, penalty in itertools.product(
            (16 * KIB, 256 * KIB, MIB, 4 * MIB, 8 * MIB, 16 * MIB), (0, 4, 64), (0, 4096))
    ]


def individual_methods(policy, implementation, affinity):
    methods = [ASYNC, SYNC, policy]
    if implementation != "UNSUPPORTED":
        methods += [Method("temporal", "control", kernel=1),
                    Method("non_temporal", "non_temporal", kernel=2)]
    methods.extend(Method(f"prefetch_{distance}", "prefetch", prefetch=distance)
                   for distance in (1, 2, 4, 8))
    methods.extend(Method(f"window_{window}", "copy_window", window=window)
                   for window in (1, 2, 4, 8, 16))
    methods.append(Method("window_adaptive", "copy_window", window=-1))
    methods.extend(Method(f"affinity_{label}", "affinity", app_cpu=pair[0], worker_cpu=pair[1])
                   for label, pair in sorted(affinity.items()))
    return methods


def combinations(methods):
    for size in range(2, len(methods) + 1):
        for pair in itertools.combinations(methods, size):
            yield Method("+".join(method.name for method in pair), "combination",
                         mode=max(m.mode for m in pair), kernel=max(m.kernel for m in pair),
                         prefetch=max(m.prefetch for m in pair),
                         window=next((m.window for m in pair if m.window), 0),
                         app_cpu=max(m.app_cpu for m in pair), worker_cpu=max(m.worker_cpu for m in pair),
                         threshold=max(m.threshold for m in pair),
                         gap_bonus=max(m.gap_bonus for m in pair),
                         reuse_penalty=max(m.reuse_penalty for m in pair))


def dump(path, data):
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.replace(path)


def score(rows, methods):
    samples = defaultdict(list)
    for row in rows:
        samples[row["method"], row["workload"]].append(int(row["e2e_ns"]))
    medians = {key: statistics.median(value) for key, value in samples.items()}
    workloads = sorted({row["workload"] for row in rows})
    return {
        method.name: math.exp(statistics.mean(math.log(medians["async", workload] /
                                                       medians[method.name, workload])
                                              for workload in workloads))
        for method in methods
    }


def run_phase(bench, output, phase, workloads, methods, repeats, warmup, line, seed):
    rng = random.Random(seed)
    scenarios = list(itertools.product(workloads, methods))
    phase_name = f"{phase}_results.csv"
    fields = ("phase", "round", "run_order", "workload", *asdict(workloads[0]).keys(),
              "gap_iterations", "hot_set_bytes", "pattern_seed", "cache_line_bytes",
              "method", *list(asdict(methods[0]))[1:], *METRICS, *COUNTERS)
    rows = []
    data_seed = {workload: int.from_bytes(hashlib.sha256(
        f"{MASTER_SEED}:{workload.key}".encode()).digest()[:4], "big") for workload in workloads}
    temporary = output / (phase_name + ".part")
    sequence = 0
    print(f"{phase}: {len(workloads)} workloads × {len(methods)} methods × {repeats} measured rounds",
          flush=True)
    with temporary.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for block in range(-warmup, repeats):
            rng.shuffle(scenarios)
            for workload, method in scenarios:
                values = (workload.size_bytes, workload.segment_bytes, PRESSURE[workload.pressure],
                          workload.reuse, GAPS[workload.gap], PATTERNS.index(workload.pattern),
                          workload.bursty, line, 0, data_seed[workload], method.mode, method.kernel,
                          method.prefetch, method.window, method.app_cpu, method.worker_cpu,
                          method.threshold, method.gap_bonus, method.reuse_penalty, 0)
                metrics = bench.sample(values)
                if block < 0:
                    continue
                sequence += 1
                config = asdict(method)
                del config["name"]
                row = dict(phase=phase, round=block, run_order=sequence, workload=workload.key,
                           **asdict(workload), gap_iterations=GAPS[workload.gap],
                           hot_set_bytes=PRESSURE[workload.pressure], pattern_seed=data_seed[workload],
                           cache_line_bytes=line, method=method.name, **config, **metrics,
                           **dict.fromkeys(COUNTERS, "N/A"))
                writer.writerow(row)
                rows.append(row)
            file.flush()
            if block >= 0 and ((block + 1) % 5 == 0 or block + 1 == repeats):
                print(f"  completed {block + 1}/{repeats} rounds", flush=True)
    temporary.replace(output / phase_name)
    return rows


def capabilities(env, nt):
    affinity = env["affinity"]
    return {
        "non_temporal_copy": {
            "status": "UNSUPPORTED" if nt == "UNSUPPORTED" else "MEASURED",
            "backend": nt, "cache_bypass_guaranteed": False if nt == "aarch64_stnp_hint" else None,
        },
        "x86_streaming_store": {
            "status": "MEASURED" if "x86_64" in nt else "UNSUPPORTED",
            "reason": "Requires an x86-64 SSE2 backend",
        },
        "avx_streaming_store": {
            "status": "UNSUPPORTED" if env["simd"].get("avx") in (False, "UNSUPPORTED")
                      else "NOT_IMPLEMENTED",
            "reason": "This implementation uses SSE2 on x86-64 and STNP on AArch64",
        },
        "cache_affinity": {
            name: {"status": "MEASURED", "cpus": affinity["pairs"][name]}
            if name in affinity["pairs"] else
            {"status": "UNSUPPORTED", "reason": affinity.get("reason", "No eligible CPU pair found")}
            for name in ("same_llc", "different_llc", "smt_siblings")
        },
        "default_affinity": {"status": "MEASURED"},
        "hardware_counters": env["hardware_counters"], "linux_perf": env["perf"],
        "copier_kernel": {"status": "UNSUPPORTED", "reason": "The artifact requires a modified Linux kernel"},
    }


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--output", type=Path, default=ROOT / "results")
    cli.add_argument("--environment", type=Path, default=ROOT / "results/environment.json")
    cli.add_argument("--binary", type=Path, default=ROOT / "build/copier_bench")
    cli.add_argument("--repetitions", type=int, default=30)
    cli.add_argument("--quick", action="store_true", help="small pipeline check in a separate output dir")
    args = cli.parse_args()
    args.output = args.output.resolve()
    if args.quick and args.output == ROOT / "results":
        cli.error("--quick requires a separate --output")
    if args.repetitions < 30 and not args.quick:
        cli.error("the full evaluation requires at least 30 rounds")

    env = json.loads(args.environment.read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    implementation = backend(args.binary)
    line = env["cache_line_bytes"]
    if line not in (64, 128):
        cli.error(f"benchmark requires a 64 or 128 byte cache line, reported {line}")
    manifest = dict(target=env["target"], seed=MASTER_SEED, quick=args.quick,
                    started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    binary_sha256=hashlib.sha256(args.binary.read_bytes()).hexdigest(),
                    nt_backend=implementation, cache_line_bytes=line)
    dump(args.output / "unsupported_methods.json", capabilities(env, implementation))

    cal, screen, evaluation, combination = (calibration_workloads(), screening_workloads(),
                                             evaluation_workloads(), combinations_workloads())
    assert all(not set(a).intersection(b) for a, b in itertools.combinations(
        (cal, screen, evaluation, combination), 2))
    grid = policy_candidates()
    if args.quick:
        cal, screen, evaluation, combination, grid = cal[:3], screen[:3], evaluation[:5], combination[:3], grid[:4]
    warm, cal_rounds, scr_rounds, eval_rounds = (1, 2, 2, 2) if args.quick else (5, 11, 11, args.repetitions)
    with Benchmark(args.binary) as bench:
        rows = run_phase(bench, args.output, "calibration", cal, [ASYNC, SYNC, *grid],
                         cal_rounds, warm, line, MASTER_SEED + 1)
        scores = score(rows, grid)
        # Policies that make the same decision across calibration cells are
        # observationally equivalent. Pool their measured scores so scheduling
        # noise cannot choose a coefficient with no support in calibration.
        equivalent = {}
        for candidate in grid:
            path_vector = tuple(
                w.size_bytes + candidate.gap_bonus * GAPS[w.gap]
                - candidate.reuse_penalty * (w.reuse - 1) >= candidate.threshold
                for w in cal
            )
            equivalent.setdefault(path_vector, []).append(candidate)
        patterns = sorted(equivalent.items(), key=lambda pair: -statistics.median(
            scores[c.name] for c in pair[1]))
        chosen_vector, indistinguishable = patterns[0]
        winner = min(indistinguishable,
                     key=lambda c: (bool(c.gap_bonus) + bool(c.reuse_penalty),
                                    c.threshold, c.gap_bonus, c.reuse_penalty))
        policy = replace(winner, name="adaptive_copy")
        dump(args.output / "calibration_policy.json",
             {"rule": "async iff bytes + gap_bonus * gap_iterations - reuse_penalty * (reuse - 1) >= threshold",
              "objective": "median calibration geomean within each equivalent decision pattern",
              "calibration_workloads_routed_async": sum(chosen_vector),
              "calibration_workloads": len(cal),
              "equivalent_candidates": [c.name for c in indistinguishable],
              "policy": asdict(policy), "scores": dict(sorted(scores.items(),
                                                             key=lambda item: -item[1]))})

        methods = individual_methods(policy, implementation, env["affinity"]["pairs"])
        rows = run_phase(bench, args.output, "screening", screen, methods, scr_rounds,
                         warm, line, MASTER_SEED + 2)
        candidates = [m for m in methods if m.family not in ("baseline", "control")]
        scores = score(rows, candidates)
        selected = {}
        for candidate in sorted(candidates, key=lambda m: -scores[m.name]):
            selected.setdefault(candidate.family, candidate)
        shortlist = list(selected.values())[:3]
        dump(args.output / "screening_selection.json",
             {"selection": "one highest geomean configuration per family, then top three families",
              "selected": [asdict(method) for method in shortlist], "scores": scores})

        evaluation_rows = run_phase(bench, args.output, "evaluation", evaluation, methods,
                                    eval_rounds, warm, line, MASTER_SEED + 3)
        combo_methods = [ASYNC, SYNC, *shortlist, *combinations(shortlist)]
        combined_rows = run_phase(bench, args.output, "combination", combination, combo_methods,
                                  eval_rounds, warm, line, MASTER_SEED + 4)
    with (args.output / "raw_results.csv.part").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=evaluation_rows[0].keys())
        writer.writeheader()
        writer.writerows(evaluation_rows + combined_rows)
    (args.output / "raw_results.csv.part").replace(args.output / "raw_results.csv")

    manifest.update(finished_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    warmup_rounds=warm, cal_rounds=cal_rounds, screening_rounds=scr_rounds,
                    evaluation_rounds=eval_rounds, n_evaluation=len(evaluation_rows),
                    n_combination=len(combined_rows), screening_selection=[m.name for m in shortlist])
    dump(args.output / "run_manifest.json", manifest)


if __name__ == "__main__":
    main()
