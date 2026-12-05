"""Protocol shared by the experiment driver and correctness suite."""

import os
import select
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
METRICS = (
    "e2e_ns", "copy_ns", "consume_ns", "stall_ns", "copy_gbps", "app_cpu_ns",
    "worker_cpu_ns", "total_cpu_ns", "hot_probe_ns", "dispatch_ns", "worker_span_ns",
    "credit_stall_ns", "checksum", "initially_unready", "prefetched_segments",
    "max_ready_ahead", "final_window", "credit_waits", "selected_path",
)
COUNTERS = ("cycles", "instructions", "cpi", "cache_references", "cache_misses",
            "l1d_misses", "llc_misses", "cache_to_cache_transfers")


class Benchmark:
    def __init__(self, binary=ROOT / "build/copier_bench"):
        self.binary = binary

    def __enter__(self):
        self.process = subprocess.Popen(
            [self.binary, "--stream"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True,
        )
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type:
            self.process.kill()
        self.process.stdin.close()
        self.process.stdout.close()
        if self.process.wait(timeout=5) and not exc_type:
            raise RuntimeError("benchmark process returned a failure")

    def sample(self, values):
        self.process.stdin.write(" ".join(map(str, values)) + "\n")
        self.process.stdin.flush()
        if not select.select([self.process.stdout], [], [], 30)[0]:
            raise TimeoutError(f"benchmark response timed out for {values}")
        reply = self.process.stdout.readline().strip().split(",")
        if len(reply) != len(METRICS):
            raise RuntimeError(f"unexpected benchmark response {reply!r} for {values}")
        return dict(zip(METRICS, reply))


def backend(binary=ROOT / "build/copier_bench"):
    return subprocess.check_output([binary, "--capabilities"], text=True).strip()
