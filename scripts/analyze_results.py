#!/usr/bin/env python3
"""Summarize balanced randomized rounds and paired, fixed-panel bootstrap intervals."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from bench_protocol import COUNTERS, ROOT

WORKLOAD_FIELDS = ("size_bytes", "segment_bytes", "pattern", "reuse", "gap", "pressure", "bursty")
TIMED_METRICS = ("e2e_ns", "copy_ns", "consume_ns", "stall_ns", "copy_gbps", "app_cpu_ns",
                 "worker_cpu_ns", "total_cpu_ns", "hot_probe_ns", "dispatch_ns",
                 "worker_span_ns", "credit_stall_ns")
INTERNAL_METRICS = ("initially_unready", "prefetched_segments", "max_ready_ahead",
                    "final_window", "credit_waits")


def write_csv(path, rows):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def summarize(values):
    p25, p50, p75, p95 = np.percentile(values, (25, 50, 75, 95))
    return {"median": p50, "mean": np.mean(values), "stdev": np.std(values, ddof=1),
            "p95": p95, "iqr": p75 - p25}


def ci(bootstrap):
    return tuple(float(v) for v in np.quantile(bootstrap, (0.025, 0.975)))


def geomean(values, axis=None):
    return np.exp(np.mean(np.log(values), axis=axis))


def average_ranks(values):
    values = np.asarray(values)
    order = np.argsort(values)
    ranks = np.empty(len(values), dtype=float)
    sorted_values = values[order]
    _, first, counts = np.unique(sorted_values, return_index=True, return_counts=True)
    for index, count in zip(first, counts):
        ranks[order[index:index + count]] = index + (count + 1) / 2
    return ranks


def build_summary(rows, draws):
    samples = defaultdict(list)
    workload_checksums = defaultdict(set)
    for row in rows:
        phase, workload, method = row["phase"], row["workload"], row["method"]
        samples[phase, workload, method].append(row)
        workload_checksums[phase, workload].add(row["checksum"])
    assert all(len(checksums) == 1 for checksums in workload_checksums.values())
    phase_counts = {phase: max(int(row["round"]) + 1 for row in rows if row["phase"] == phase)
                    for phase in {row["phase"] for row in rows}}
    rng = np.random.default_rng(731287)
    bootstrap_rounds = {phase: rng.integers(0, count, (draws, count))
                        for phase, count in sorted(phase_counts.items())}
    boot_latency, summaries = {}, {}
    no_throughput = 0
    for key, observations in sorted(samples.items()):
        phase, workload, method = key
        observations.sort(key=lambda row: int(row["round"]))
        count = phase_counts[phase]
        assert [int(row["round"]) for row in observations] == list(range(count)), key
        first = observations[0]
        data = dict(phase=phase, workload=workload, method=method, family=first["family"],
                    n=count, **{field: first[field] for field in WORKLOAD_FIELDS})
        for metric in TIMED_METRICS:
            values = np.asarray([float(row[metric]) for row in observations if row[metric] != "N/A"])
            if metric == "e2e_ns":
                assert np.all(values > 0), key
                boot_latency[key] = np.median(values[bootstrap_rounds[phase]], axis=1)
            if metric == "copy_gbps":
                no_throughput += count - len(values)
            if len(values) >= 2:
                data.update({f"{metric}_{name}": value for name, value in summarize(values).items()})
            else:
                data.update(dict.fromkeys((f"{metric}_{name}" for name in
                                           ("median", "mean", "stdev", "p95", "iqr")), "N/A"))
        for metric in INTERNAL_METRICS:
            data[f"{metric}_median"] = statistics_median(row[metric] for row in observations)
        data["async_fraction"] = sum(row["selected_path"] == "async" for row in observations) / count
        data["e2e_iqr_over_median"] = data["e2e_ns_iqr"] / data["e2e_ns_median"]
        for counter in COUNTERS:
            data[counter] = "N/A"
        summaries[key] = data

    speed_boot = {}
    for key, data in summaries.items():
        phase, workload, _ = key
        ref = phase, workload, "async"
        data["speedup"] = ratio(ref, key, summaries)
        speed_boot[key] = boot_latency[ref] / boot_latency[key]
        data["speedup_ci_low"], data["speedup_ci_high"] = ci(speed_boot[key])
    return summaries, boot_latency, speed_boot, no_throughput


def statistics_median(values):
    return float(np.median([float(value) for value in values]))


def ratio(ref, method, summary):
    return float(summary[ref]["e2e_ns_median"] / summary[method]["e2e_ns_median"])


def groups_for(summaries, predicate=lambda row: True):
    groups = defaultdict(list)
    for key, row in summaries.items():
        if predicate(row):
            groups[row["phase"], row["method"]].append(key)
    return groups


def aggregate(summaries, speed_boot, groups):
    rankings = []
    for (phase, method), keys in groups.items():
        ordered = sorted(keys, key=lambda key: summaries[key]["speedup"])
        worst, best = summaries[ordered[0]], summaries[ordered[-1]]
        rows = [summaries[key] for key in keys]
        low, high = ci(geomean([speed_boot[key] for key in keys], axis=0))
        rankings.append(dict(
            phase=phase, method=method, family=best["family"], workloads=len(rows),
            geomean_speedup=geomean([row["speedup"] for row in rows]),
            ci_low=low, ci_high=high, best_speedup=best["speedup"], best_workload=best["workload"],
            worst_speedup=worst["speedup"], worst_workload=worst["workload"],
            worst_latency_change_pct=(1 / worst["speedup"] - 1) * 100,
            improved_ratio=sum(row["speedup"] > 1 for row in rows) / len(rows),
            ci_excludes_1_positive=sum(row["speedup_ci_low"] > 1 for row in rows),
            ci_excludes_1_negative=sum(row["speedup_ci_high"] < 1 for row in rows),
            median_iqr_ratio=np.median([row["e2e_iqr_over_median"] for row in rows]),
            async_workload_fraction=np.mean([row["async_fraction"] for row in rows]),
        ))
    return sorted(rankings, key=lambda row: (row["phase"] != "evaluation",
                                             -row["geomean_speedup"], row["method"]))


def best_configurations(summaries):
    workloads = defaultdict(list)
    for row in summaries.values():
        if row["method"] != "async":
            workloads[row["phase"], row["workload"]].append(row)

    output = []
    for rows in workloads.values():
        groups = {"all": rows}
        for family in ("prefetch", "copy_window", "combination"):
            matching = [row for row in rows if row["family"] == family]
            if matching:
                groups[family] = matching
        for scope, matching in groups.items():
            best = min(matching, key=lambda row: row["e2e_ns_median"])
            output.append(dict(scope=scope, **{key: best[key] for key in (
                "phase", "workload", *WORKLOAD_FIELDS, "method", "family", "n", "e2e_ns_median",
                "speedup", "speedup_ci_low", "speedup_ci_high",
            )}))
    return output


def controlled_comparisons(summaries, boot_latency):
    rows = []
    for key in summaries:
        phase, workload, method = key
        if phase == "evaluation" and method == "non_temporal" and (phase, workload, "temporal") in summaries:
            refs = ["temporal"]
        elif method == "adaptive_copy":
            refs = ["sync"]
        elif phase == "combination" and "+" in method:
            refs = [*method.split("+"), "sync"]
        else:
            continue
        for name in refs:
            ref = phase, workload, name
            low, high = ci(boot_latency[ref] / boot_latency[key])
            rows.append(dict(phase=phase, workload=workload, method=method, reference=name,
                             speedup=ratio(ref, key, summaries), ci_low=low, ci_high=high))
    return rows



def aggregate_comparisons(comparisons, boot_latency, summaries):
    groups = defaultdict(list)
    for row in comparisons:
        phase, method, reference = row["phase"], row["method"], row["reference"]
        groups[phase, method, reference, "all"].append(row)
        if phase == "combination" and "+" in method and reference == "adaptive_copy":
            path = "adaptive_async_cells" if summaries[phase, row["workload"], method]["async_fraction"] else "adaptive_sync_cells"
            groups[phase, method, reference, path].append(row)
    output = []
    for (phase, method, ref, scope), rows in sorted(groups.items()):
        distributions = [boot_latency[phase, row["workload"], ref] /
                         boot_latency[phase, row["workload"], method] for row in rows]
        low, high = ci(geomean(distributions, axis=0))
        output.append(dict(phase=phase, method=method, reference=ref, scope=scope, workloads=len(rows),
                           geomean_speedup=geomean([row["speedup"] for row in rows]),
                           ci_low=low, ci_high=high))
    return output


def diagnostics(summaries, no_throughput, draws):
    evaluation = {key: row for key, row in summaries.items() if key[0] == "evaluation"}
    by_family = {}
    for name in sorted({row["family"] for row in evaluation.values()} | {"all"}):
        items = [(key, row) for key, row in evaluation.items() if key[2] != "async" and
                 (name == "all" or row["family"] == name)]
        elapsed = []
        hot = []
        for (phase, workload, _), row in items:
            ref = evaluation[phase, workload, "async"]
            denominator = ref["hot_probe_ns_median"]
            if denominator > 0:
                elapsed.append(1 / row["speedup"])
                hot.append(row["hot_probe_ns_median"] / denominator)
        if len(hot) > 2 and len(set(hot)) > 1 and len(set(elapsed)) > 1:
            rho = float(np.corrcoef(average_ranks(hot), average_ranks(elapsed))[0, 1])
            by_family[name] = {"spearman": rho, "configurations": len(hot)}
    return {
        "bootstrap_draws": draws,
        "bootstrap_unit": "paired randomized round shared across all workloads in each phase",
        "confidence": 0.95,
        "latency_scope": "timed request with worker queue, independent computation and consumption",
        "counter_status": "N/A",
        "hot_probe_vs_e2e_spearman": by_family,
        "hot_probe_is_a_cache_miss_counter": False,
        "copy_gbps_omitted_at_unresolved_zero_copy_ns": no_throughput,
        "rows_per_phase": dict(Counter(key[0] for key in summaries)),
    }


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--results", type=Path, default=ROOT / "results")
    cli.add_argument("--draws", type=int, default=2000)
    args = cli.parse_args()
    with (args.results / "raw_results.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))
    summaries, boot_latency, speed_boot, no_throughput = build_summary(rows, args.draws)
    write_csv(args.results / "summary.csv", list(summaries.values()))
    ranking = aggregate(summaries, speed_boot, groups_for(summaries))
    write_csv(args.results / "method_ranking.csv", ranking)
    write_csv(args.results / "best_configurations.csv", best_configurations(summaries))
    comparisons = controlled_comparisons(summaries, boot_latency)
    if comparisons:
        write_csv(args.results / "controlled_comparisons.csv", comparisons)
        write_csv(args.results / "controlled_ranking.csv",
                  aggregate_comparisons(comparisons, boot_latency, summaries))
    (args.results / "diagnostics.json").write_text(json.dumps(
        diagnostics(summaries, no_throughput, args.draws), indent=2) + "\n")
    for row in ranking:
        print(f"{row['phase']:11} {row['method']:42} {row['geomean_speedup']:.3f}× "
              f"[{row['ci_low']:.3f}, {row['ci_high']:.3f}] ({row['workloads']} workloads)")


if __name__ == "__main__":
    main()
