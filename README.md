# Cache-Aware Copier Benchmark

A C11 **Copier-inspired User-space Microbenchmark** for an Operating Systems term paper. The benchmark measures copy, controlled independent computation, and segment-by-segment consumption in one process.

The recorded Apple M4 run includes **28,440** primary timed requests, plus calibration and screening. Across 56 held-out workloads, sync libc achieved **1.748×** and adaptive selection **1.679×** over async libc. Async won in some long-gap workloads. The project reports a matched temporal control, prefetch distances, copy windows, and independently tested combinations. Apple M4 supports the tested `STNP` hint. Forced affinity and hardware PMUs are unavailable in this run.

## Reading order

- Full results [English](reports/results_overview_en.md) · [한국어](reports/results_overview_ko.md)
- [Short experimental report](reports/experiment_report.md)
- [Methodology, original Copier analysis and related work](reports/methodology.md)
- [Proposed integration](reports/paper_suggestion.md) and [limitations](reports/limitations.md)
- [Method ranking](results/method_ranking.csv), [summary statistics](results/summary.csv), [raw evaluation and combination data](results/raw_results.csv)
- [Measured system](results/environment.json), [capability status](results/unsupported_methods.json), [run manifest](results/run_manifest.json), [references](references.bib)
- Recommended figures [size versus speedup](figures/copy_size_speedup.pdf), [overall ranking](figures/overall_method_ranking.pdf), and [copy-window sensitivity](figures/copy_window_size.pdf). Matching 300 dpi PNGs are in `figures/`.

## Reproduce the experiment

Run from this directory with a C11 compiler, pthreads, GNU-compatible Make, and Python 3.9 or newer. Setup needs internet access only if installing Python packages or cloning the official artifact. Performance and analysis are independent of the official checkout.

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt

make
make check
make sanitize
make tsan

python3 scripts/detect_environment.py --output build/environment.json
python3 scripts/run_experiments.py --quick --environment build/environment.json --output build/smoke
python3 scripts/run_experiments.py --environment build/environment.json --output build/reproduction
python3 scripts/analyze_results.py --results build/reproduction
python3 scripts/plot_results.py --results build/reproduction --figures build/reproduction/figures
```

When rerunning on the recorded Mac in the same sandbox, add `--sysctl-snapshot results/apple_sysctl.txt` to environment detection to recover the same-host read-only cache report when direct sysctl access is restricted. Other systems should use their own detected topology. The `--output` options keep these example runs alongside the recorded data. When a compiler lacks sanitizer support, use the optimized correctness target and record the sanitizer error separately.

The official Copier artifact is pinned as a Git submodule at `third_party/copier`. To retrieve it after cloning this project, run:

```sh
git submodule update --init --depth 1
git -C third_party/copier rev-parse HEAD
```

The recorded artifact commit is `311b1b3a5da9a84b594140995fb54da80e1e6737`. The research benchmark needs neither kernel installation nor privileged operations. Linux topology and x86 paths are provided for follow-up validation.

## Result files

| Artifact | Contents |
| --- | --- |
| `raw_results.csv` | Randomized measured samples in the evaluation and combination panels. |
| `calibration_results.csv`, `screening_results.csv` | Training samples and exploratory measurements. The JSON policy and shortlist files show which settings advanced. |
| `summary.csv` | Per-workload medians, means, standard deviations, P95, IQR, ratios and bootstrap intervals. |
| `method_ranking.csv`, `best_configurations.csv` | Fixed-panel rankings and descriptive per-cell winners. |
| `controlled_comparisons.csv`, `controlled_ranking.csv` | STNP versus STP, selection versus sync, and combinations versus their components, including the active-prefetch subgroup. |
| `environment.json`, `unsupported_methods.json`, `run_manifest.json` | Host topology and tools, unsupported cases, phase sizes, seeds and binary hash. |
| `correctness.log`, `asan_ubsan.log`, `tsan.log`, `instruction_check.txt` | Correctness test and opcode verification evidence. |

End-to-end latency is the primary metric. Copy times include admission and any producer backpressure. Consumer time excludes measured completion stalls. Copy throughput uses decimal GB/s, and resolution-limited zero-duration copy samples retain `N/A` throughput. Memory counters unavailable on this host remain `N/A`. A hot-working-set scan is provided as timing evidence. See the methodology for timing boundaries and the fixed-panel bootstrap.
