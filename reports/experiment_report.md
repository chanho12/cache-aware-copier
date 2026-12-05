# Cache-Aware Copy on Apple M4

## Abstract

We evaluate five candidate optimizations in a **Copier-inspired User-space Microbenchmark**. Four were measurable on macOS. Across 56 held-out workloads with 30 samples per cell, synchronous libc copy achieved a geometric mean speedup of **1.748×** over asynchronous libc copy. A calibrated selector led the proposed methods at **1.679×**. The result shifts with the opportunity for overlap. For a sequential 4 MiB copy with a long independent computation, the asynchronous baseline completed in **137.8 µs** compared with **225.5 µs** for synchronous copy. Consumer prefetching offered a smaller overall gain and larger gains in some high-reuse workloads. The measured benefit of combining selection and prefetching did not persist on the workloads where prefetching ran.

## Experimental Results

The main evaluation contains 25,200 timed requests across 56 workloads and 15 settings. The combination experiment adds 3,240 timed requests across 12 separately defined workloads and nine settings. Calibration contains 11,704 measurements across 28 workloads, and screening adds 1,320 measurement records. Five randomized warm-up rounds per phase precede timed rounds.

| Timing comparison | Geometric mean and 95% CI | Best | Worst | Point estimates above 1× | Median cell IQR / median |
| --- | ---: | ---: | ---: | ---: | ---: |
| Sync memcpy | 1.748× [1.713, 1.778] | 10.917× | 0.611× | 40/56 | 19.4% |
| Adaptive selection | **1.679× [1.645, 1.706]** | 10.905× | 0.615× | 38/56 | 20.6% |
| Prefetch, 8 segments | 1.033× [1.009, 1.050] | 1.238× | 0.817× | 36/56 | 21.1% |
| Prefetch, 4 segments | 1.027× [1.012, 1.040] | 1.270× | 0.828× | 32/56 | 20.4% |
| Prefetch, 1 segment | 1.022× [0.997, 1.033] | 1.235× | 0.809× | 32/56 | 20.3% |
| Prefetch, 2 segments | 1.008× [0.992, 1.028] | 1.242× | 0.803× | 28/56 | 19.6% |
| Async memcpy | 1.000× [1.000, 1.000] | 1.000× | 1.000× | 0/56 | 20.5% |
| AArch64 STNP hint | 0.988× [0.972, 1.005] | 1.470× | 0.594× | 26/56 | 25.1% |
| Explicit temporal STP | 0.882× [0.866, 0.899] | 1.101× | 0.652× | 11/56 | 24.2% |
| Window, 16 segments | 0.725× [0.712, 0.737] | 1.138× | 0.174× | 5/56 | 19.7% |
| Adaptive window | 0.691× [0.681, 0.700] | 1.093× | 0.173× | 5/56 | 14.6% |
| Window, 8 segments | 0.478× [0.471, 0.486] | 1.055× | 0.086× | 2/56 | 9.8% |
| Window, 4 segments | 0.275× [0.270, 0.277] | 1.132× | 0.045× | 4/56 | 8.3% |
| Window, 2 segments | 0.159× [0.156, 0.160] | 1.176× | 0.032× | 1/56 | 7.3% |
| Window, 1 segment | 0.106× [0.104, 0.108] | 1.200× | 0.017× | 2/56 | 12.1% |
| Forced affinity | Unsupported | — | — | — | — |

The reference is async libc on the same workload. Best and worst denote observed workload-level point estimates. Confident improvement, defined as a cell interval entirely above 1×, occurs in 35/56 cells for adaptive selection, 8/56 for prefetch-8, 11/56 for STNP and 1/56 for the adaptive window. These exploratory cell counts use unadjusted intervals. Consult [the full ranking](../results/method_ranking.csv) and [cell statistics](../results/summary.csv) for intervals, absolute timings, and exact workload definitions.

### Size, access, reuse and gap

- **Size.** With a short gap, sequential consumption and 4 KiB segments, adaptive selection yields 10.91× at 1 KiB, 7.02× at 16 KiB, 1.76× at 256 KiB, 1.50× at 4 MiB and 1.00× at 32 MiB. The 1 KiB contrast is 5.000 µs async versus 0.459 µs adaptive, with 2.729 µs median worker dispatch and 3.917 µs measured consumer stall. Those two quantities can overlap. At 16 and 32 MiB the selector uses the asynchronous path and its intervals include parity with async libc. STNP gives 1.063× at 16 MiB and 1.079× at 32 MiB in this sequential sweep. The 32 MiB prefetch-8 result is 1.025× [1.004, 1.056].
- **Access order.** At 4 MiB, single-use and short gap, the adaptive selector gives 1.50× for sequential access and 3.93× for random segment order. STNP gives 0.94× versus 1.25× in the same cells. The random segment order also reorders worker copies and so changes producer locality. Prefetch-8 gives 1.10× in the sequential cell and 0.97× in the random-segment cell. High-reuse random-line access can favor prefetching even though a single-pass random pattern offers no consistent advantage.
- **Reuse.** At 4 MiB sequential, low pressure and short gap, prefetch-8 moves from 1.104× at one pass to 0.959× at five and 1.221× at 20. The five-pass interval includes parity. With 20 random-line passes at 4 MiB, a long gap and medium pressure, prefetch-4 achieves 1.244× [1.111, 1.313], while prefetch-8 achieves 1.238× [1.110, 1.297]. Both had zero measured median completion stall. Prefetch-8 reduces median consumer time from 273.9 to 206.7 µs in that cell, consistent with an effect in the consumption phase. Sequential 20-pass long-gap data also yield a 1.221× prefetch-8 speedup, so random access alone is insufficient as a gating rule.
- **Copy–use gap.** At 4 MiB sequential with one pass and low pressure, the sync speedup is 1.90×, 1.33×, 1.51×, and 0.61× across the immediate, short, medium, and long conditions. The meaningful crossover occurs at the long condition. Async is then about 1.64× as fast as sync, with 137.8 µs median and 170.2 µs P95 versus 225.5 µs median and 262.5 µs P95 for sync. Median total CPU time is approximately 227.5 µs for async versus 225.8 µs for sync. In that cell, median copy throughput is 46.33 GB/s for async and 53.79 GB/s for sync, while the end-to-end ranking favors async. The calibrated rule routes the cell to sync, generating its worst observed 0.615× speedup, or 62.7% additional end-to-end latency. The selected parameters use a 16 MiB threshold, a gap weight of 64 bytes per declared iteration, and a reuse coefficient of zero. The rule routes 5/28 calibration workloads and 5/56 main evaluation workloads to async. The evaluation-wide speedup relative to always-sync is 0.960× [0.939, 0.981].
- **Exposed variability.** The largest results arise where user-space dispatch and waiting matter in absolute terms. For example, the 1 KiB async P95 is 6.76 µs. The ratio of IQR to median is roughly 20% for a typical async, adaptive, or prefetch cell. System placement, effective cache state, and condition-variable behavior can shift cells whose observed ratios are near 1×.

### Explicit store type and cache effects

STNP is **1.120×** [1.098, 1.143] faster than the matched explicit STP kernel across the full panel. Relative to async libc, the 0.988× [0.972, 1.005] interval spans parity. The highest cell ratio versus async libc is 1.470× [1.124, 2.059] for 256 KiB, random segment order, low pressure and a short gap. Its worst result is 0.594×, or about 68.4% more latency, with 4 MiB copies partitioned into 512-byte segments. The instruction choice and segment overhead both merit attention. Cache allocation requires direct measurement.

The Spearman correlation between matched hot-working-set scan ratios and end-to-end latency ratios is **0.453** over 784 non-async cells, and **0.133** in the 56 STNP cells. This descriptive relationship shares workloads and mixes mechanisms. The working-set scan includes the effects of memory throughput, scheduling and placement. Cache miss counts, CPI, and cache-to-cache transfers are unavailable. No causal link between cache misses and end-to-end latency can be estimated from this run.

### Copy-ahead limits

Unlimited copy-ahead has the best overall result in the measured window family. If a finite cap is required, 16 is the best tested fixed cap overall. The adaptive policy reaches a final median cap of 4 in the 4 MiB bursty random-segment workload and yields about 0.688× relative to unlimited in that cell. At 4 MiB with sequential 512-byte segments, the producer's median wait for capacity grows from zero in the unlimited baseline to **16.48 ms** with a one-segment window. Median end-to-end time rises from 0.339 ms to 20.06 ms. The adaptive and 16-segment caps both take about 1.95 ms. The capacity waits account for much of the latency and make a cache-only explanation untenable. No fixed limit has a cell-level 95% interval entirely above parity.

### Combination experiment

| Setting | Geometric mean over async | 95% CI |
| --- | ---: | ---: |
| Adaptive + prefetch-4 | 1.314× | [1.285, 1.330] |
| Adaptive | 1.287× | [1.265, 1.304] |
| Sync memcpy | 1.269× | [1.239, 1.288] |
| Adaptive + prefetch-4 + STNP | 1.256× | [1.227, 1.275] |
| Adaptive + STNP | 1.253× | [1.227, 1.271] |
| Prefetch-4 | 1.016× | [0.992, 1.031] |
| Async memcpy | 1.000× | [1.000, 1.000] |
| Prefetch-4 + STNP | 0.972× | [0.952, 0.989] |
| STNP | 0.966× | [0.944, 0.986] |

The paired comparison of adaptive + prefetch-4 against adaptive alone yields 1.021× [1.004, 1.035] over all 12 workloads. Eight route to sync and issue zero hints, yet give 1.035× [1.012, 1.055]. On the four workloads routed to async, where the hint is active, the ratio is **0.994× [0.981, 1.003]**. The apparent aggregate improvement provides insufficient evidence for an additive prefetch benefit. The three-way combination reaches 0.976× relative to adaptive alone. Screening ranked STNP third among distinct method families despite a point estimate below parity, which makes it a useful negative control in these combinations. [Matched comparison statistics](../results/controlled_ranking.csv).

### Implementation cost and integration value

| Method | Implementation complexity | Hardware dependency | Relevance to original Copier |
| --- | --- | --- | --- |
| Adaptive selection | Low for the dispatch check. Medium for call-site calibration and metadata. | Portable policy with platform-specific thresholds. | High as a small extension to existing synchronous fallback. A call-site-specific policy should track chances of completing work before demand and the cost of queue admission. |
| STNP or streaming stores | Medium. Requires alignment, architecture dispatch, and ordered publication. | High. AArch64 hints and x86 streaming stores have different guarantees. | Potential as a dispatcher choice for large, infrequently reused buffers. Compare directly with Copier's CPU and DMA paths on supported hardware. |
| Consumer prefetch | Low for a hint. Medium for exposing readily synchronized future ranges at selected call sites. | Moderate. Timeliness and hardware prefetch differ by architecture. | A targeted application-side extension for call sites with regular readiness and measured benefits. |
| Cache affinity | Medium implementation cost and high validation cost. | High. Requires enforceable topology and core placement. | Plausible complement to NUMA-local placement. Performance is unmeasured on this host. |
| Adaptive window | High. Requires tracking actual consumption, handling demand promotion, and preserving fairness. | Portable mechanism with synchronization costs that depend on the runtime. | Low as a default. Its value would need reevaluation with cheaper credits and evidence of harmful producer lead. |

## Figures for the four-page paper

1. [Copy Size versus Speedup](../figures/copy_size_speedup.pdf) shows the scale dependence and separates sequential from random segment order.
2. [Overall Method Ranking](../figures/overall_method_ranking.pdf) reports fixed-panel confidence intervals and includes the strongest baseline.
3. [Copy Window Size versus Performance](../figures/copy_window_size.pdf) illustrates why narrowing copy-ahead can hurt, including one changing-rate workload.

## 한국어 핵심 요약

- **본 실험 28,440건을 측정했다.** 평가 56개 워크로드에서 동기 `memcpy`가 비동기 기준 대비 **1.748배**로 가장 빨랐고, 제안 기법 중 적응형 선택이 **1.679배**로 가장 빨랐다. 1 KiB에서 적응형 선택의 최대 관측값은 10.91배이며, 그 차이에는 사용자 공간의 워커 시작과 대기 비용이 크게 반영된다.
- **복사 후 독립 연산이 충분하면 비동기가 유리할 수 있다.** 4 MiB 순차 복사에서 긴 연산 구간을 주면 비동기 137.8 µs, 동기 225.5 µs였다. 적응형 정책은 이 조건을 동기로 분류했다. 실제 Copier에 이식할 때는 호출 지점별로 기준을 보정하는 편이 타당하다.
- **프리페치는 일부 조건에서 효과가 있었다.** 8세그먼트 선행 프리페치의 전체 기하평균은 1.033배였고, 4 MiB 랜덤 라인·20회 재사용 조건에서 1.238배였다. 적응형 선택과의 조합은 프리페치가 실제로 실행된 네 조건에서 0.994배로, 추가 이득이 확인되지 않았다.
- **STNP는 명시적 STP 대조군보다 1.120배 빨랐고, 비동기 libc와의 차이는 불확실했다.** 복사 윈도우는 무제한이 가장 빨랐다. Apple M4에서 코어 고정과 하드웨어 카운터 수집을 수행할 수 없어 캐시 미스나 코어 간 전송에 대한 결론은 유보한다.
