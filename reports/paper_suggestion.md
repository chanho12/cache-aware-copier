# Research Proposal for the Original Copier

## Proposed method and motivation

Evaluate a **call-site-calibrated synchronous fallback** as an extension of Copier's existing dispatch options. Copies with limited independent work may remain on the critical path while paying queue admission and synchronization costs. Copies with long or useful overlap can complete off-core while an application works. A dispatch decision based on available overlap and recent call-site behavior can potentially retain the latter benefit while avoiding the former cost. Copier already discusses synchronous fallback in §4.6. The proposed contribution is a cheap, online-capable decision mechanism and a method for assessing it against both existing paths. [He et al., SOSP 2025](https://ipads.se.sjtu.edu.cn/zh/publications/sosp25-he.pdf#page=2).

## Experimental evidence

In the user-space evaluation, the fixed calibrated rule achieved 1.679× over always-async on 56 held-out workloads. Always-sync achieved 1.748× and outperformed the rule overall. At 1 KiB with a short gap, the async worker's median dispatch was 2.729 µs and the median consumer stall was 3.917 µs. With a 4 MiB sequential copy and a long gap, async reduced median end-to-end latency from 225.5 to 137.8 µs. The frozen rule incorrectly selected sync there. This evidence motivates a better crossover predictor and gives always-sync a central role in the next evaluation.

Consumer prefetching is a secondary, opt-in experiment. Eight-segment lookahead achieved 1.033× overall and 1.238× in a 4 MiB high-reuse random-line workload. However, the four active async cells in the independent adaptive-plus-prefetch panel achieved 0.994× relative to adaptive alone. STNP outperformed its matched STP kernel, while its interval against async libc spans parity. The measured windows imposed substantial producer waits. These outcomes favor testing selection independently before adding optional optimizations.

## Integration into Copier and feasibility

1. Place a decision before publishing an eligible request to the copy queue, using the standard synchronous path when predicted queue and synchronization costs exceed likely overlap. Begin with private buffers and call sites whose copy has no pending cross-queue dependency. Extend eligibility only after verifying ordering, callbacks and allocation lifetimes under the original API.
2. Use request length, declared first-use or a lightly sampled call-site first-`csync` history, plus queue occupancy and an estimate of worker availability. Consider reuse metadata when the application or compiler can provide it cheaply. The benchmark's ALU-iteration coefficient is specific to its synthetic workload. It supplies a testable structure for the predictor.
3. Evaluate fixed per-call-site thresholds first. A running estimate of the copy–use gap can then be updated on a sampled slow path. Store compact per-call-site state and keep one lookup plus a bounded decision on the fast path. Sparse sampling and fallback simplify rollout. DMon offers an example of runtime locality diagnostics using selective instrumentation. [Khan et al., OSDI 2021](https://www.usenix.org/conference/osdi21/presentation/khan).
4. Preserve `amemcpy`/ `csync` semantics. Define how synchronous completion becomes visible so handlers and dependent requests observe the same ordering. Treat early return, cross-address-space copies, DMA completion and copy absorption as explicit design and verification cases.
5. In an original Copier deployment, compare original dispatch, always-sync and the gate on distinct training and evaluation call sites. Report absolute end-to-end latency, P95/P99, CPU time, PMU events, and throughput under one and many clients. Include an always-async replay of requests that the gate would reroute and quantify both false-offload and missed-overlap cases. Measure queuing and copy when the worker is spinning and when it sleeps.

The initial instrumentation is feasible at a small number of library call sites. Kernel-wide eligibility and preserving dependency semantics carry higher implementation cost. A fallback threshold should be selected against always-sync and original Copier on its deployment hardware, with sensitivity checks for changes in queue occupancy, CPU placement and DMA policy.

## Limitations and threats to validity

The measured crossover is conditioned on a single Apple M4 system, one client, a sleeping user-space worker, synthetic consumers and reused buffers. Copier's kernel queues can change dispatch cost and therefore the threshold. Real call sites may know neither reuse count nor the expected first-use gap. The gate can cost more than it saves on some short copies. A per-call-site predictor can drift across phases or transfer poorly across application versions. Selection must also preserve isolation and ordering when multiple clients share the service.

The deployment hypothesis is that a low-cost gate can improve latency relative to original Copier on workloads where worker handoff fails to overlap useful work, while preserving gains in copy-heavy workloads. The measurements support evaluating this hypothesis. Kernel experiments would quantify its magnitude and generality.
