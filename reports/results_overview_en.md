# Cache-Aware Copier Benchmark Results

[한국어 보고서](results_overview_ko.md)

This report covers the **Copier-inspired user-space benchmark** run on an Apple M4 on December 4, 2026. It documents the implementation, experiment design, correctness checks, results for individual methods and combinations, and a proposal for testing the findings in the original Copier.

[Independent evaluation](#5-independent-evaluation) · [Combination experiment](#6-combination-experiment) · [Implications for Copier](#7-implications-for-copier) · [Figures](#8-figures) · [Data and logs](#9-result-file-index) · [Per-workload results](#appendix-lowest-median-latency-by-workload)

## 1. Key findings

- **Synchronous `memcpy` led the overall evaluation.** Across 56 workloads, its geometric mean speedup over asynchronous `memcpy` was **1.748×**. Adaptive copy selection led the proposed methods at **1.679×**. In a direct comparison with always using synchronous `memcpy`, adaptive selection achieved **0.960×**.
- **Asynchronous copying won when it could overlap enough independent work.** For a 4 MiB sequential copy with a long computation gap, median end-to-end latency was **137.8 µs** with the asynchronous baseline and **225.5 µs** with the synchronous baseline. The adaptive policy chose the synchronous path for this workload. Predicting crossovers like this at each call site is the priority for follow-up work in Copier.
- **Prefetching eight segments ahead achieved 1.033× overall.** It reached **1.238×** for a 4 MiB workload that accessed cache lines in random order and reread each segment 20 times. In the combination experiment, adding prefetching to adaptive selection yielded **0.994×** on the four workloads where prefetching ran.
- **The Arm `STNP` hint achieved 1.120× over the explicit `STP` control.** It achieved **0.988×** over asynchronous libc, with a confidence interval spanning 1×. The unlimited copy window performed best among the window configurations. Enforced CPU placement and hardware counter measurements were unavailable on this host.

## 2. Host environment and the original Copier

| Item | Recorded environment |
| --- | --- |
| System | MacBook Air Mac16,13, macOS 27.0.1, arm64, 16 GiB RAM, AC power |
| Processor | Apple M4, 10 physical cores and 10 logical CPUs, with 4 performance cores and 6 efficiency cores |
| Performance-core caches | 128 KiB L1 data cache and 192 KiB L1 instruction cache per core. All 4 performance cores share a 16 MiB L2 cache. |
| Efficiency-core caches | 64 KiB L1 data cache and 128 KiB L1 instruction cache per core. All 6 efficiency cores share a 4 MiB L2 cache. |
| Cache line | 128 B. The queried sysctls did not expose the L3 or system-level cache topology. |
| Build | C11, Apple clang 21.0.0, `-O3`, and pthreads. Experiment scripts and analysis used Python 3.9.6. |
| Store and prefetch instructions | The generated code contains AArch64 `STNP` and `PRFM` instructions. x86 SSE/SSE2 and AVX/AVX2 paths are marked `UNSUPPORTED` on this host. |
| CPU placement | The experiment used the default macOS scheduler. Pinning to cores in the same last-level cache (LLC), to cores in different LLCs, or to SMT siblings is marked `UNSUPPORTED`. |
| Hardware counters | Linux `perf` was unavailable. `powermetrics` required elevated privileges, and `xctrace` was unavailable in the installed toolchain. Performance monitoring unit (PMU) metrics are recorded as `N/A`. |

[Environment JSON](../results/environment.json) · [Raw sysctl output](../results/apple_sysctl.txt) · [Platform support](../results/unsupported_methods.json)

We inspected the official Copier artifact on its `artifact` branch at commit `311b1b3a5da9a84b594140995fb54da80e1e6737`. The `hello-world` example creates a worker through a custom Linux system call and uses a shared queue and segment-level completion state. The `micro/tp` benchmark submits batches to a kernel worker and compares the copy throughput of ERMS, AVX, DMA, and Copier. [Official Copier artifact](https://github.com/SJTU-IPADS/copier/tree/311b1b3a5da9a84b594140995fb54da80e1e6737)

| Paper section | Original Copier and the scope of this benchmark |
| --- | --- |
| §3, §4.1 | Copier provides a system-wide copy service through `amemcpy()` and `csync()`. We model copy–compute overlap with one pthread worker, a single-entry request queue, and segment-level completion checking. |
| §4.3 | Copier dispatches work across AVX and DMA. Our CPU worker compares libc, explicit `STP` stores, and `STNP` hints. |
| §4.5 | Copier serves multiple clients and supports scheduling by bytes copied, cgroup isolation, and worker management. Our experiment uses a single client that submits requests serially. |
| §4.6 | Copier describes when to fall back to synchronous copying based on copy size and time to first use. We fit a rule on calibration workloads and evaluate it on a separate set. |
| §6.3.5 | The original paper measures CPI and cache effects in Redis. Our cache-related timing measurement is a scan of a separate working set. |

[He et al., SOSP 2025](https://ipads.se.sjtu.edu.cn/zh/publications/sosp25-he.pdf#page=2) · [Detailed methodology](methodology.md)

## 3. Implementation and validation

| Baseline or method | Implementation and comparison |
| --- | --- |
| Synchronous and asynchronous baselines | The synchronous path performs `memcpy`, independent work, and data consumption in sequence. The asynchronous path queues the request to a persistent pthread worker, performs the same independent work, and waits for the segments it needs. Atomic memory ordering protects publication and observation of segment completion. |
| Adaptive copy selection | Candidate rules use the copy size in bytes, the number of independent work iterations, and the reuse count. The calibrated rule selects asynchronous copying when `copy_bytes + 64 × independent_iterations ≥ 16 MiB`, with the threshold expressed in bytes. The selected reuse coefficient was 0. |
| Non-temporal copy hint | The AArch64 `LDP/STNP` implementation is compared with a matched explicit temporal `LDP/STP` control. Both issue a store barrier before publishing completion. libc handles unaligned prefixes and remaining bytes. |
| Consumer prefetching | Tests lookahead distances of 0, 1, 2, 4, and 8 segments. The consumer issues a hint for one address per cache line only after confirming that the target segment has been copied. |
| Cache affinity | The Linux implementation can discover CPU topology and bind pthreads. Measurements on the Apple M4 used default scheduling. |
| Copy window | Tests unlimited copy-ahead, fixed limits of 1, 2, 4, 8, and 16 segments, and an adaptive limit. The adaptive setting starts at 8 and adjusts within 2–64 segments based on consumer progress and waiting. In random-segment workloads, the copy worker follows the consumer's predetermined segment order. |

The optimized, AddressSanitizer plus UndefinedBehaviorSanitizer (ASan/UBSan), and ThreadSanitizer (TSan) builds each passed **948 cases**. Tests checked full byte equality, checksums, guard regions, unaligned addresses, partial segments, copy path selection, and window bounds. The suite also repeatedly tested bounded queues with randomized access order. Timed runs used the optimized build and retained the sampled checksum check. The disassembly confirms `STNP`, `STP`, `DMB ISHST`, and `PRFM`. [Correctness log](../results/correctness.log) · [ASan/UBSan log](../results/asan_ubsan.log) · [TSan log](../results/tsan.log) · [Instruction verification](../results/instruction_check.txt)

## 4. Experiment design and metrics

| Phase | Workloads | Configurations | Measured runs per cell | Measurements |
| --- | ---: | ---: | ---: | ---: |
| Calibration | 28 | 38 | 11 | 11,704 |
| Screening | 8 | 15 | 11 | 1,320 |
| Independent evaluation | 56 | 15 | 30 | 25,200 |
| Combination experiment | 12 | 9 | 30 | 3,240 |
| Total | | | | **41,464** |

The **28,440 primary measurements** come from the independent evaluation and the combination experiment. The phases used distinct sets of workload configurations. Each configuration had 5 warm-up runs. Execution order was shuffled each round, and all methods used the same pregenerated randomized access sequence within a workload. Calibration compared 36 policy candidates and two baselines. The strongest setting in each of the three leading families advanced from screening to combination testing. Those settings were adaptive selection (**2.030×**), prefetching four segments ahead (**1.068×**), and `STNP` (**0.968×**). Four segments was the best prefetch distance in screening, while eight segments led in the independent evaluation. [Calibrated policy](../results/calibration_policy.json) · [Screening selection](../results/screening_selection.json) · [Run manifest](../results/run_manifest.json)

| Experiment dimension | Settings |
| --- | --- |
| Copy size | 1, 4, 16, 64, and 256 KiB, plus 1, 4, 16, and 32 MiB. A 32 MiB copy exceeds the measured L2 capacity of either core cluster. |
| Segment size | 512 B, 1 KiB, 4 KiB, and 16 KiB |
| Access order | Sequential, strided in steps of 4 cache lines, random cache-line order within a segment, and random segment order |
| Reuse | Read each segment 1, 5, or 20 times |
| Computation between copy and use | Immediate, short, medium, and long, corresponding to 0, 256, 4,096, and 65,536 independent ALU-loop iterations |
| Working-set pressure | Touch a 32 KiB, 2 MiB, or 20 MiB working set before the request and scan it again after copying and consumption finish |
| Variable consumption rate | In selected workloads, add computation to the last 64 segments in each group of 128 |

**Speedup** is the median end-to-end latency of the asynchronous baseline divided by the median latency of the comparison method under the same workload. Values **above 1×** indicate faster execution. Overall scores are geometric means of the workload-level speedups. We computed 95% confidence intervals using 2,000 bootstrap resamples of paired randomized rounds. P95 is the 95th percentile of observations. The interquartile range (IQR) is the difference between the 75th and 25th percentiles.

- `e2e_ns` runs from immediately before the copy call or request submission until the consumer has computed its result. **End-to-end latency is the primary outcome.**
- `copy_ns` starts at the same point and ends when the synchronous copy returns or the worker publishes final completion. On the asynchronous path, it includes queue dispatch and any wait for room in the copy window. `copy_gbps` divides copied bytes by this interval in decimal GB/s.
- `consume_ns` is the time in the consumption loop with measured completion waits subtracted. `stall_ns` measures how long the consumer waits for completion. `credit_stall_ns` measures how long the worker waits for room in the copy window. `dispatch_ns` runs from submission to the start of worker processing. Some intervals overlap.
- `app_cpu_ns` and `worker_cpu_ns` record CPU time for the application and worker threads. `total_cpu_ns` is their per-sample sum. These differ from elapsed wall time. `hot_probe_ns` times the working-set scan after the end-to-end interval.
- The clock reported zero copy duration for 3 primary samples because of its resolution. Their throughput is recorded as `N/A`, and their end-to-end observations are included in the analysis. [Measurement diagnostics](../results/diagnostics.json) · [Analysis code](../scripts/analyze_results.py)

## 5. Independent evaluation

Best, worst, and point-estimate wins summarize the observed speedups across 56 workloads. For example, 38/56 means the method's median latency was lower on 38 workloads. The **CI wins/losses** column counts workload-level 95% intervals entirely above or below 1×. These counts are exploratory and use unadjusted intervals. Variability is the median across workloads of `IQR ÷ median latency`.

| Method | Geometric mean [95% CI] | Best | Worst | Variability | Point-estimate wins | CI wins/losses |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Synchronous memcpy | 1.748× [1.713, 1.778] | 10.917× | 0.611× | 19.4% | 40/56 | 37/13 |
| Adaptive selection | 1.679× [1.645, 1.706] | 10.905× | 0.615× | 20.6% | 38/56 | 35/11 |
| Prefetch-8 | 1.033× [1.009, 1.050] | 1.238× | 0.817× | 21.1% | 36/56 | 8/1 |
| Prefetch-4 | 1.027× [1.012, 1.040] | 1.270× | 0.828× | 20.4% | 32/56 | 8/2 |
| Prefetch-1 | 1.022× [0.997, 1.033] | 1.235× | 0.809× | 20.3% | 32/56 | 8/3 |
| Prefetch-2 | 1.008× [0.992, 1.028] | 1.242× | 0.803× | 19.6% | 28/56 | 7/3 |
| Asynchronous memcpy | 1.000× [1.000, 1.000] | 1.000× | 1.000× | 20.5% | 0/56 | 0/0 |
| STNP hint | 0.988× [0.972, 1.005] | 1.470× | 0.594× | 25.1% | 26/56 | 11/10 |
| Explicit STP | 0.882× [0.866, 0.899] | 1.101× | 0.652× | 24.2% | 11/56 | 0/26 |
| Window-16 | 0.725× [0.712, 0.737] | 1.138× | 0.174× | 19.7% | 5/56 | 0/37 |
| Adaptive window | 0.691× [0.681, 0.700] | 1.093× | 0.173× | 14.6% | 5/56 | 1/42 |
| Window-8 | 0.478× [0.471, 0.486] | 1.055× | 0.086× | 9.8% | 2/56 | 0/49 |
| Window-4 | 0.275× [0.270, 0.277] | 1.132× | 0.045× | 8.3% | 4/56 | 0/50 |
| Window-2 | 0.159× [0.156, 0.160] | 1.176× | 0.032× | 7.3% | 1/56 | 0/52 |
| Window-1 | 0.106× [0.104, 0.108] | 1.200× | 0.017× | 12.1% | 2/56 | 0/52 |

[Full method ranking](../results/method_ranking.csv)

### Copy size

The sweep uses sequential access, 4 KiB segments, a short computation gap, one read, and low pressure. The asynchronous baseline column gives absolute latency in µs. The remaining columns show speedup over that baseline.

| Copy size | Async latency (µs) | Synchronous memcpy | Adaptive selection | STNP hint | Prefetch-8 | Window-16 | Adaptive window |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 KiB | 5.000 | 10.917× | 10.905× | 1.225× | 1.231× | 0.972× | 0.976× |
| 4 KiB | 4.833 | 8.291× | 8.918× | 0.892× | 1.084× | 0.910× | 1.064× |
| 16 KiB | 5.854 | 7.028× | 7.020× | 1.069× | 1.015× | 1.138× | 0.993× |
| 64 KiB | 7.042 | 3.249× | 2.840× | 1.063× | 1.050× | 1.066× | 0.655× |
| 256 KiB | 12.12 | 1.902× | 1.758× | 1.043× | 0.960× | 0.592× | 0.467× |
| 1 MiB | 46.50 | 1.837× | 1.504× | 1.092× | 1.034× | 0.675× | 0.692× |
| 4 MiB | 172.44 | 1.335× | 1.502× | 0.940× | 1.104× | 0.652× | 0.770× |
| 16 MiB | 840.31 | 1.232× | 0.978× | 1.063× | 1.027× | 0.720× | 0.849× |
| 32 MiB | 1,747.31 | 1.247× | 0.998× | 1.079× | 1.025× | 0.739× | 0.864× |

At 1 KiB, the **10.905×** speedup for adaptive selection corresponds to a reduction from **5.000 µs to 0.459 µs**. In the same workload, median asynchronous dispatch and consumer completion wait were 2.729 µs and 3.917 µs, respectively. Handing the request off to a sleeping user-space worker and waiting for completion are substantial costs at this copy size. [Absolute latency by size](../figures/copy_size_latency.pdf) · [Speedup by size](../figures/copy_size_speedup.pdf)

### Access order and reuse

All rows use 4 KiB segments, a short computation gap, and low pressure. The first four rows vary access order with one read per segment. The last three rows vary reuse under sequential access. Each entry gives speedup over asynchronous `memcpy` at **256 KiB / 4 MiB**.

| Condition | Synchronous memcpy | Adaptive selection | STNP hint | Prefetch-8 |
| --- | ---: | ---: | ---: | ---: |
| Sequential | 1.902× / 1.335× | 1.758× / 1.502× | 1.043× / 0.940× | 0.960× / 1.104× |
| Strided | 2.265× / 2.092× | 2.032× / 1.470× | 1.104× / 1.215× | 1.044× / 1.065× |
| Random lines | 2.123× / 1.301× | 2.044× / 1.630× | 0.972× / 1.005× | 1.095× / 1.028× |
| Random segments | 3.582× / 3.146× | 3.786× / 3.926× | 1.470× / 1.247× | 1.177× / 0.967× |
| Sequential, 1 read | 1.902× / 1.335× | 1.758× / 1.502× | 1.043× / 0.940× | 0.960× / 1.104× |
| Sequential, 5 reads | 1.399× / 0.640× | 1.392× / 0.738× | 0.979× / 0.983× | 0.962× / 0.959× |
| Sequential, 20 reads | 1.051× / 0.722× | 1.053× / 0.750× | 0.925× / 0.992× | 0.967× / 1.221× |

For a single read of 4 MiB, prefetching eight segments ahead achieved 1.104× with sequential access and 0.967× with random segment order. In the **random-line workload with 20 reads per segment, a long computation gap, and medium pressure**, prefetching four segments ahead achieved 1.244× [1.111, 1.313] and prefetching eight achieved 1.238× [1.110, 1.297]. Prefetching eight segments ahead reduced median consumer time from 273.9 µs to 206.7 µs, and both compared configurations had zero median completion wait. It also reached 1.221× for the sequential 4 MiB workload with 20 reads per segment and a long gap. Access order, reuse, and the computation gap all matter when interpreting prefetch performance. Randomizing segment order also changes the worker's copy order. [Access pattern figure](../figures/access_pattern.pdf) · [Reuse figure](../figures/data_reuse.pdf)

### Independent computation gap

The sweep uses sequential access, 4 KiB segments, one read, and low pressure. Each value is relative to the asynchronous baseline with the same gap.

| Computation gap | 256 KiB sync | 256 KiB adaptive | 4 MiB sync | 4 MiB adaptive |
| --- | ---: | ---: | ---: | ---: |
| Immediate | 1.653× | 2.049× | 1.897× | 1.545× |
| Short | 1.902× | 1.758× | 1.335× | 1.502× |
| Medium | 0.935× | 0.967× | 1.509× | 1.196× |
| Long | 0.946× | 0.946× | 0.611× | 0.615× |

For the 4 MiB workload with the long gap, synchronous copying delivered higher copy throughput, while asynchronous copying completed the full request sooner. The adaptive policy chose the asynchronous path for 5 of 28 calibration workloads and 5 of 56 evaluation workloads. It chose the synchronous path for the 4 MiB case below, which increased end-to-end latency by **62.7%** relative to the asynchronous baseline.

| Metric for 4 MiB sequential access with a long gap | Asynchronous | Synchronous |
| --- | ---: | ---: |
| Median end-to-end latency (µs) | **137.81** | 225.54 |
| P95 end-to-end latency (µs) | 170.18 | 262.51 |
| Median copy latency (µs) | 90.54 | 77.98 |
| Median copy throughput (GB/s) | 46.33 | 53.79 |
| Median consumption latency (µs) | 54.94 | 68.17 |
| Median completion wait (µs) | 0.00 | 0.00 |
| Median application CPU time (µs) | 137.98 | 225.79 |
| Median worker CPU time (µs) | 85.65 | 0.00 |
| Median total CPU time (µs) | 227.46 | 225.79 |

We computed total CPU time by summing the two threads' times for each sample before taking the median. [Per-workload statistics](../results/summary.csv) · [Adaptive selection versus always synchronous](../results/controlled_ranking.csv)

### Segment size and working-set pressure

Both sweeps use a 4 MiB sequential copy, a short computation gap, and one read. The segment-size sweep uses low pressure. The pressure sweep uses 4 KiB segments. Baseline latency and post-run scan times are in µs. The other columns show speedup relative to the asynchronous baseline.

| Segment size | Async end-to-end latency (µs) | Synchronous memcpy | STNP hint | Prefetch-8 | Window-16 | Adaptive window |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 512 B | 338.58 | 2.230× | 0.594× | 1.007× | 0.174× | 0.173× |
| 1 KiB | 270.46 | 2.061× | 0.756× | 0.986× | 0.259× | 0.269× |
| 4 KiB | 172.44 | 1.335× | 0.940× | 1.104× | 0.652× | 0.770× |
| 16 KiB | 101.06 | 0.852× | 0.818× | 0.978× | 0.952× | 0.920× |

| Pressure | Async end-to-end latency (µs) | Async post-run scan (µs) | Synchronous | STNP | Prefetch-8 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Low · 32 KiB | 172.44 | 0.209 | 1.335× | 0.940× | 1.104× |
| Medium · 2 MiB | 203.69 | 19.71 | 1.905× | 1.208× | 1.080× |
| High · 20 MiB | 222.02 | 367.25 | 1.470× | 1.180× | 1.018× |

Across the 56 evaluation workloads, `STNP` achieved **1.120× [1.098, 1.143]** over the explicit `STP` control. Compared with asynchronous libc, its best result was **1.470×** on a 256 KiB copy with random segment order, a short gap, and low pressure. Its worst result was **0.594×** on a 4 MiB sequential copy split into 512 B segments. `STNP` is an architectural hint. Determining which cache levels the stores bypassed would require direct measurement.

The Spearman correlation between end-to-end latency ratios and working-set scan time ratios was **0.453** across 784 workload–method cases excluding the baseline itself, and **0.133** across the 56 `STNP` cases. Working-set size, bandwidth, clock frequency, and scheduling can all affect scan time. The fields for cycles, instructions, cycles per instruction (CPI), cache references, cache misses, L1D and LLC misses, and cache-to-cache transfers are recorded as `N/A`. [Per-workload statistics](../results/summary.csv) · [Direct store comparison](../results/controlled_comparisons.csv) · [Working-set scan figure](../figures/hot_working_set_probe.pdf)

### Copy window and CPU placement

The unlimited window performed best overall. Among finite fixed limits, 16 segments led at **0.725×**, and the adaptive limit achieved **0.691×**. With a 4 MiB sequential copy split into 512 B segments, capping the window at one segment raised median end-to-end latency from **0.339 ms** with the unlimited asynchronous baseline to **20.06 ms**. The worker's median wait for room in the window was **16.48 ms**. The 16-segment and adaptive limits each took about **1.95 ms**. For a 4 MiB copy with random segment order and a variable consumption rate, the adaptive window had a median final limit of **4** and achieved **0.688×**. Waiting for window capacity accounted for much of the slowdown on this implementation. For every fixed limit tested, the lower bound of each workload's 95% interval was at or below 1×. [Copy-window figure](../figures/copy_window_size.pdf) · [Detailed measurements](../results/summary.csv)

CPU affinity comparisons require a Linux host with enforceable placement and available PMU measurements. That setup would let us test the effect of sharing an LLC, competing for cache capacity, or running in different LLC domains. [Platform support](../results/unsupported_methods.json)

## 6. Combination experiment

The experiment measured 9 configurations on 12 separate workloads, with 30 runs per configuration and workload. Each row uses asynchronous `memcpy` from the same experiment as its baseline.

| Configuration | Geometric mean | 95% CI |
| --- | ---: | ---: |
| Adaptive selection + Prefetch-4 | 1.314× | [1.285, 1.330] |
| Adaptive selection | 1.287× | [1.265, 1.304] |
| Synchronous memcpy | 1.269× | [1.239, 1.288] |
| Adaptive selection + Prefetch-4 + STNP hint | 1.256× | [1.227, 1.275] |
| Adaptive selection + STNP hint | 1.253× | [1.227, 1.271] |
| Prefetch-4 | 1.016× | [0.992, 1.031] |
| Asynchronous memcpy | 1.000× | [1.000, 1.000] |
| Prefetch-4 + STNP hint | 0.972× | [0.952, 0.989] |
| STNP hint | 0.966× | [0.944, 0.986] |

Compared with adaptive selection alone, adding prefetching achieved **1.021× [1.004, 1.035]** overall. On the **four workloads** where the adaptive policy selected the asynchronous path and prefetching ran, it achieved **0.994× [0.981, 1.003]**. The **eight synchronous-path workloads**, which issued zero prefetch hints, showed **1.035× [1.012, 1.055]**. The aggregate results therefore provide limited evidence for an additional prefetching benefit. Combining all three methods achieved **0.976× [0.959, 0.989]** relative to adaptive selection alone. [Raw combination measurements](../results/combination_results.csv) · [Direct comparisons between components](../results/controlled_ranking.csv)

## 7. Implications for Copier

| Method | Implementation effort and platform requirements | Proposed next step for Copier |
| --- | --- | --- |
| Adaptive selection | The branch is simple. Estimating time to first use, queue state, and worker availability adds cost. | **Test first.** Calibrate the synchronous fallback by call site and compare it with the original policy and an always-synchronous baseline under the same conditions. |
| Consumer prefetching | Issuing hints is straightforward. The implementation needs ahead-of-time addresses and completion state, and benefits depend on hardware and timing. | Evaluate it separately at call sites with frequent reuse and readily identifiable completed ranges. |
| `STNP` and streaming stores | Depend on architecture-specific instructions, alignment, and memory ordering. | Compare them with Copier's CPU and DMA paths on large buffers before deciding whether to adopt them. |
| CPU placement | Requires knowledge of the cache topology and enforceable placement. | Evaluate same-LLC, different-LLC, and SMT placements on Linux. |
| Copy window | Requires tracking consumption, waking the worker, and guaranteeing progress when demand changes. | Keep the current unlimited default. Reevaluate with cheaper queue coordination or measurements showing that excess copy-ahead is costly. |

The first hypothesis to test in original Copier is that **routing a copy to the synchronous path when its queue and synchronization costs are unlikely to be offset can preserve the gains from overlap on other calls**. Sample time to first `csync()` and whether the worker is idle. Compare end-to-end latency, P95/P99, CPU time, PMU metrics, and throughput under multiple clients against the original implementation. Also verify that the synchronous path preserves request ordering, completion callbacks, and buffer lifetimes. [Research proposal](paper_suggestion.md)

The results come from one session on one Mac, with a single client, synthetic access sequences, and reused buffers. The cost of waking a user-space worker through condition variables differs from the cost of Copier's kernel ring queues, polling, and AVX/DMA paths. The bootstrap intervals describe variation within the chosen workload set. Generalizing to other systems, kernels, or applications and quantifying cache miss effects require additional experiments. [Limitations and threats to validity](limitations.md)

He et al. motivate copy–use overlap and synchronous fallback. DMon uses selective runtime profiling, and Rus et al. use reuse distance to guide store selection. Mowry et al. study compiler-directed prefetching, Tam et al. study sharing-aware thread scheduling, and Ghost Threading studies the timing and throttling of work performed ahead of a consumer. [Related work and supporting sources](methodology.md#related-work) · [Six BibTeX entries](../references.bib)

## 8. Figures

| Figure | What it shows | Files |
| --- | --- | --- |
| End-to-end latency by copy size | Absolute latency in µs as sequential copy size increases | [PDF](../figures/copy_size_latency.pdf) · [PNG](../figures/copy_size_latency.png) |
| Speedup by copy size | Changes in speedup over asynchronous copying with sequential and random segment order shown separately | [PDF](../figures/copy_size_speedup.pdf) · [PNG](../figures/copy_size_speedup.png) |
| Speedup by access pattern | Sequential, strided, random-line, and random-segment access at 256 KiB and 4 MiB | [PDF](../figures/access_pattern.pdf) · [PNG](../figures/access_pattern.png) |
| Speedup by reuse count | Sequential access with 1, 5, and 20 reads per segment | [PDF](../figures/data_reuse.pdf) · [PNG](../figures/data_reuse.png) |
| Performance by copy-window size | Unlimited, fixed, and adaptive limits for 4 MiB workloads, including random segment order and variable consumption rate | [PDF](../figures/copy_window_size.pdf) · [PNG](../figures/copy_window_size.png) |
| Method comparison on selected workloads | Speedups and confidence intervals for 16 KiB sequential access, 4 MiB random-segment access, and 4 MiB random-line access with 20 reads per segment | [PDF](../figures/method_comparison.pdf) · [PNG](../figures/method_comparison.png) |
| Overall method ranking | Geometric mean speedup and 95% confidence intervals across 56 independent evaluation workloads | [PDF](../figures/overall_method_ranking.pdf) · [PNG](../figures/overall_method_ranking.png) |
| Speedup heatmap | Per-method speedup in the sequential size sweep, with the color scale centered at 1× | [PDF](../figures/speedup_heatmap.pdf) · [PNG](../figures/speedup_heatmap.png) |
| Working-set scan time | Post-run scan time in µs for 32 KiB, 2 MiB, and 20 MiB working sets | [PDF](../figures/hot_working_set_probe.pdf) · [PNG](../figures/hot_working_set_probe.png) |

For a four-page paper, prioritize **speedup by copy size**, **overall method ranking**, and **performance by copy-window size**, in that order. The working-set figure reports elapsed scan time. PMU cache miss data are unavailable.

## 9. Result file index

### CSV files

| File | Data rows | Contents |
| --- | ---: | --- |
| [raw_results.csv](../results/raw_results.csv) | 28,440 | Per-sample records for the independent evaluation and combination experiment. Includes `phase`, `round`, `run_order`, workload, method, and measured values. |
| [calibration_results.csv](../results/calibration_results.csv) | 11,704 | Measurements of policy candidates and two baselines on 28 calibration workloads. |
| [screening_results.csv](../results/screening_results.csv) | 1,320 | Measurements of individual method variants across 8 screening workloads. |
| [evaluation_results.csv](../results/evaluation_results.csv) | 25,200 | 56 independent evaluation workloads × 15 configurations × 30 runs. |
| [combination_results.csv](../results/combination_results.csv) | 3,240 | 12 combination workloads × 9 configurations × 30 runs. Individual methods and combinations can be compared on the same workload set. |
| [summary.csv](../results/summary.csv) | 948 | One row per phase, workload, and method. Contains median, mean, standard deviation, P95, IQR, speedup over asynchronous copying, and confidence intervals. |
| [method_ranking.csv](../results/method_ranking.csv) | 24 | Geometric means, best and worst observed speedups, win rates, and variability for 15 evaluation methods and 9 combination settings. |
| [best_configurations.csv](../results/best_configurations.csv) | 204 | Lowest median latency among the overall candidates and within the prefetch, window, and combination categories. The overall candidate list excludes asynchronous `memcpy`, which serves as the baseline. |
| [controlled_comparisons.csv](../results/controlled_comparisons.csv) | 280 | Matched workload comparisons of `STNP` versus `STP`, adaptive versus always synchronous, and combinations versus their components. |
| [controlled_ranking.csv](../results/controlled_ranking.csv) | 22 | Geometric means and 95% intervals for direct comparisons, including synchronous-path and asynchronous-path subgroups for adaptive combinations. |

`raw_results.csv` combines `evaluation_results.csv` and `combination_results.csv`. To aggregate all four phases, use each phase file once. The workload key follows `copy_bytes:segment_bytes:access_pattern:reuse_count:compute_gap:pressure:variable_consumption_rate`.

### Environment, policy, and run metadata

| File | Contents |
| --- | --- |
| [environment.json](../results/environment.json) | Operating system, CPU, RAM, cache topology, and detected measurement tools. |
| [unsupported_methods.json](../results/unsupported_methods.json) | Platform support, including reasons why particular affinity settings, instruction paths, kernel tests, and PMU readings were unavailable. |
| [run_manifest.json](../results/run_manifest.json) | Start and end times, seed `20261204`, repeat counts, non-temporal backend, SHA-256 of the executable, and selected combination components. |
| [calibration_policy.json](../results/calibration_policy.json) | Candidate scores, selected coefficients and threshold, and number of calibration workloads routed to the asynchronous path. |
| [screening_selection.json](../results/screening_selection.json) | Screening scores by method and the three methods selected for combination testing. |
| [diagnostics.json](../results/diagnostics.json) | Bootstrap resampling unit and count, post-run scan correlations, throughput omissions, and summary row counts per phase. |

### Logs and verification artifacts

| File | Contents |
| --- | --- |
| [experiment_progress.log](../results/experiment_progress.log) | Completion of all four phases through their last scheduled rounds. |
| [analysis.log](../results/analysis.log) | Geometric mean speedups and 95% confidence intervals for the independent evaluation and combination experiment. |
| [correctness.log](../results/correctness.log) | All 948 correctness tests passed in the optimized build. |
| [asan_ubsan.log](../results/asan_ubsan.log) | All 948 tests passed with AddressSanitizer and UndefinedBehaviorSanitizer. |
| [tsan.log](../results/tsan.log) | All 948 tests passed with ThreadSanitizer. |
| [instruction_check.txt](../results/instruction_check.txt) | Disassembly verifying the AArch64 store, barrier, and prefetch instructions. |
| [apple_sysctl.txt](../results/apple_sysctl.txt) | Raw CPU and cache sysctl output from the measured Mac. |

## 10. Reproduction and source code

- The [README reproduction instructions](../README.md#reproduce-the-experiment) cover the build, correctness checks, environment detection, smoke test, full experiment, statistics, and figures. A reproduction writes new results under `build/reproduction/`.
- [C benchmark driver](../src/benchmark.c) · [Asynchronous worker](../src/baseline_async.c) · [Synchronous copy](../src/baseline_sync.c) · [Adaptive selection](../src/adaptive_copy.c) · [Store comparison](../src/non_temporal.c) · [Prefetching](../src/consumer_prefetch.c) · [CPU affinity](../src/cache_affinity.c) · [Copy window](../src/copy_window.c)
- [Host detection](../scripts/detect_environment.py) · [Experiment design and runner](../scripts/run_experiments.py) · [Statistical analysis](../scripts/analyze_results.py) · [Figure generation](../scripts/plot_results.py) · [Correctness tests](../tests/correctness.py)
- [Short experimental report](experiment_report.md) · [Original Copier and detailed methodology](methodology.md) · [Follow-up proposal](paper_suggestion.md) · [Limitations](limitations.md)

## Appendix. Lowest median latency by workload

Each row gives the tested configuration with the lowest observed median end-to-end latency, **including the asynchronous baseline** as a candidate. Use this appendix to look up observed winners and the main results tables to assess overall method performance and uncertainty. [All workload-level statistics](../results/summary.csv)

### 56 independent evaluation workloads

| Copy size | Segment size | Access order | Reads per segment | Compute gap | Pressure and consumption rate | Lowest-latency configuration | Async (µs) | Lowest (µs) | Speedup |
| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | ---: |
| 1 KiB | 4 KiB | Sequential | 1 | Short | Low | Synchronous memcpy | 5.000 | 0.458 | 10.917× |
| 1 KiB | 4 KiB | Random segments | 1 | Short | Low | Adaptive selection | 4.000 | 0.438 | 9.143× |
| 4 KiB | 4 KiB | Sequential | 1 | Short | Low | Adaptive selection | 4.833 | 0.542 | 8.918× |
| 4 KiB | 4 KiB | Random segments | 1 | Short | Low | Synchronous memcpy | 4.812 | 0.541 | 8.887× |
| 16 KiB | 4 KiB | Sequential | 1 | Short | Low | Synchronous memcpy | 5.854 | 0.833 | 7.028× |
| 16 KiB | 4 KiB | Random segments | 1 | Short | Low | Adaptive selection | 5.833 | 0.875 | 6.667× |
| 64 KiB | 4 KiB | Sequential | 1 | Short | Low | Synchronous memcpy | 7.042 | 2.167 | 3.249× |
| 64 KiB | 4 KiB | Sequential | 1 | Long | Low | Prefetch-2 | 85.77 | 84.25 | 1.018× |
| 64 KiB | 4 KiB | Random segments | 1 | Short | Low | Adaptive selection | 6.938 | 2.063 | 3.363× |
| 256 KiB | 512 B | Sequential | 1 | Short | Low | Adaptive selection | 22.65 | 6.854 | 3.304× |
| 256 KiB | 1 KiB | Sequential | 1 | Short | Low | Adaptive selection | 16.46 | 6.667 | 2.469× |
| 256 KiB | 4 KiB | Sequential | 1 | Immediate | Low | Adaptive selection | 12.12 | 5.917 | 2.049× |
| 256 KiB | 4 KiB | Sequential | 1 | Short | Low | Synchronous memcpy | 12.12 | 6.375 | 1.902× |
| 256 KiB | 4 KiB | Sequential | 1 | Short | Medium | Adaptive selection | 12.33 | 6.125 | 2.014× |
| 256 KiB | 4 KiB | Sequential | 1 | Short | High | Adaptive selection | 17.83 | 8.146 | 2.189× |
| 256 KiB | 4 KiB | Sequential | 1 | Medium | Low | Prefetch-4 | 11.77 | 9.271 | 1.270× |
| 256 KiB | 4 KiB | Sequential | 1 | Long | Low | Asynchronous memcpy | 85.10 | 85.10 | 1.000× |
| 256 KiB | 4 KiB | Sequential | 5 | Short | Low | Synchronous memcpy | 12.79 | 9.146 | 1.399× |
| 256 KiB | 4 KiB | Sequential | 5 | Medium | High · variable rate | Adaptive selection | 22.79 | 17.83 | 1.278× |
| 256 KiB | 4 KiB | Sequential | 20 | Short | Low | Adaptive selection | 20.58 | 19.54 | 1.053× |
| 256 KiB | 4 KiB | Sequential | 20 | Long | Medium | Prefetch-8 | 98.48 | 96.88 | 1.017× |
| 256 KiB | 4 KiB | Strided | 1 | Short | Low | Synchronous memcpy | 14.44 | 6.375 | 2.265× |
| 256 KiB | 4 KiB | Random lines | 1 | Short | Low | Synchronous memcpy | 13.67 | 6.438 | 2.123× |
| 256 KiB | 4 KiB | Random lines | 5 | Medium | High · variable rate | Adaptive selection | 21.69 | 18.42 | 1.178× |
| 256 KiB | 4 KiB | Random lines | 20 | Long | Medium | Prefetch-2 | 100.35 | 97.88 | 1.025× |
| 256 KiB | 4 KiB | Random segments | 1 | Short | Low | Adaptive selection | 23.58 | 6.229 | 3.786× |
| 256 KiB | 4 KiB | Random segments | 5 | Medium | High · variable rate | Synchronous memcpy | 30.19 | 17.25 | 1.750× |
| 256 KiB | 4 KiB | Random segments | 20 | Long | Medium | Explicit STP | 96.54 | 96.31 | 1.002× |
| 256 KiB | 16 KiB | Sequential | 1 | Short | Low | Synchronous memcpy | 10.06 | 6.333 | 1.589× |
| 1 MiB | 4 KiB | Sequential | 1 | Short | Low | Synchronous memcpy | 46.50 | 25.31 | 1.837× |
| 1 MiB | 4 KiB | Random segments | 1 | Short | Low | Synchronous memcpy | 93.92 | 31.25 | 3.005× |
| 4 MiB | 512 B | Sequential | 1 | Short | Low | Synchronous memcpy | 338.58 | 151.81 | 2.230× |
| 4 MiB | 1 KiB | Sequential | 1 | Short | Low | Adaptive selection | 270.46 | 116.71 | 2.317× |
| 4 MiB | 4 KiB | Sequential | 1 | Immediate | Low | Synchronous memcpy | 189.98 | 100.17 | 1.897× |
| 4 MiB | 4 KiB | Sequential | 1 | Short | Low | Adaptive selection | 172.44 | 114.81 | 1.502× |
| 4 MiB | 4 KiB | Sequential | 1 | Short | Medium | Synchronous memcpy | 203.69 | 106.92 | 1.905× |
| 4 MiB | 4 KiB | Sequential | 1 | Short | High | Synchronous memcpy | 222.02 | 151.00 | 1.470× |
| 4 MiB | 4 KiB | Sequential | 1 | Medium | Low | Synchronous memcpy | 167.00 | 110.69 | 1.509× |
| 4 MiB | 4 KiB | Sequential | 1 | Long | Low | Prefetch-8 | 137.81 | 118.15 | 1.166× |
| 4 MiB | 4 KiB | Sequential | 5 | Short | Low | Asynchronous memcpy | 146.67 | 146.67 | 1.000× |
| 4 MiB | 4 KiB | Sequential | 5 | Medium | High · variable rate | Prefetch-4 | 491.75 | 408.73 | 1.203× |
| 4 MiB | 4 KiB | Sequential | 20 | Short | Low | Prefetch-4 | 254.69 | 206.44 | 1.234× |
| 4 MiB | 4 KiB | Sequential | 20 | Long | Medium | Prefetch-2 | 345.77 | 282.79 | 1.223× |
| 4 MiB | 4 KiB | Strided | 1 | Short | Low | Synchronous memcpy | 195.75 | 93.58 | 2.092× |
| 4 MiB | 4 KiB | Random lines | 1 | Short | Low | Adaptive selection | 168.58 | 103.44 | 1.630× |
| 4 MiB | 4 KiB | Random lines | 5 | Medium | High · variable rate | Prefetch-8 | 483.92 | 413.54 | 1.170× |
| 4 MiB | 4 KiB | Random lines | 20 | Long | Medium | Prefetch-4 | 359.29 | 288.85 | 1.244× |
| 4 MiB | 4 KiB | Random segments | 1 | Short | Low | Adaptive selection | 369.02 | 94.00 | 3.926× |
| 4 MiB | 4 KiB | Random segments | 5 | Medium | High · variable rate | Prefetch-1 | 432.27 | 423.85 | 1.020× |
| 4 MiB | 4 KiB | Random segments | 20 | Long | Medium | Prefetch-1 | 305.04 | 284.81 | 1.071× |
| 4 MiB | 16 KiB | Sequential | 1 | Short | Low | Prefetch-2 | 101.06 | 96.60 | 1.046× |
| 16 MiB | 4 KiB | Sequential | 1 | Short | Low | Synchronous memcpy | 840.31 | 681.96 | 1.232× |
| 16 MiB | 4 KiB | Sequential | 1 | Long | Low | Asynchronous memcpy | 572.92 | 572.92 | 1.000× |
| 16 MiB | 4 KiB | Random segments | 1 | Short | Low | Synchronous memcpy | 1,922.69 | 741.92 | 2.592× |
| 32 MiB | 4 KiB | Sequential | 1 | Short | Low | Synchronous memcpy | 1,747.31 | 1,401.10 | 1.247× |
| 32 MiB | 4 KiB | Random segments | 1 | Short | Low | Synchronous memcpy | 4,127.56 | 1,556.52 | 2.652× |

### 12 combination workloads

| Copy size | Segment size | Access order | Reads per segment | Compute gap | Pressure and consumption rate | Lowest-latency configuration | Async (µs) | Lowest (µs) | Speedup |
| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | ---: |
| 64 KiB | 16 KiB | Sequential | 1 | Immediate | Low | Adaptive selection + Prefetch-4 | 6.958 | 1.812 | 3.839× |
| 64 KiB | 16 KiB | Sequential | 5 | Long | High | Synchronous memcpy | 87.21 | 83.40 | 1.046× |
| 64 KiB | 16 KiB | Random lines | 20 | Medium | High · variable rate | Synchronous memcpy | 15.46 | 9.771 | 1.582× |
| 64 KiB | 16 KiB | Random segments | 1 | Short | Medium | Adaptive selection + Prefetch-4 | 7.292 | 2.042 | 3.571× |
| 1 MiB | 16 KiB | Sequential | 1 | Immediate | Low | Adaptive selection + Prefetch-4 | 32.48 | 31.29 | 1.038× |
| 1 MiB | 16 KiB | Sequential | 5 | Long | High | Prefetch-4 | 111.92 | 109.42 | 1.023× |
| 1 MiB | 16 KiB | Random lines | 20 | Medium | High · variable rate | Prefetch-4 | 80.58 | 74.33 | 1.084× |
| 1 MiB | 16 KiB | Random segments | 1 | Short | Medium | Adaptive selection + Prefetch-4 | 47.83 | 31.08 | 1.539× |
| 16 MiB | 16 KiB | Sequential | 1 | Immediate | Low | Asynchronous memcpy | 526.62 | 526.62 | 1.000× |
| 16 MiB | 16 KiB | Sequential | 5 | Long | High | Prefetch-4 | 779.06 | 757.31 | 1.029× |
| 16 MiB | 16 KiB | Random lines | 20 | Medium | High · variable rate | Adaptive selection + Prefetch-4 | 1,603.92 | 1,578.73 | 1.016× |
| 16 MiB | 16 KiB | Random segments | 1 | Short | Medium | Synchronous memcpy | 948.96 | 697.62 | 1.360× |
