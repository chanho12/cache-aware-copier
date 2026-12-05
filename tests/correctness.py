#!/usr/bin/env python3
import itertools
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from bench_protocol import Benchmark, backend


def main(binary):
    randomizer = random.Random(3007)
    configurations = [
        (0, 0, 0, 0), (1, 0, 0, 0), (2, 0, 0, 0),
        *((1, 0, distance, 0) for distance in (1, 2, 4, 8)),
        *((1, 0, 0, window) for window in (1, 2, 4, 8, 16, -1)),
        (1, 0, 2, 4),
    ]
    if backend(binary) != "UNSUPPORTED":
        configurations += [(1, 1, 0, 0), (1, 2, 0, 0), (1, 2, 4, -1)]

    cases = [(1, 64, 0), (17, 127, 3), (511, 512, 15), (512, 512, 0),
             (513, 512, 0), (1041, 521, 7), (4096, 1024, 0), (16387, 4096, 1),
             (65539, 512, 0), (65539, 16384, 0), (262147, 4096, 2)]
    count = 0
    with Benchmark(binary) as bench:
        for (size, segment, offset), pattern in itertools.product(cases, range(4)):
            reference = None
            reuse = (1, 5, 20)[count % 3]
            line = randomizer.choice((64, 128))
            seed = randomizer.randrange(1, 2 ** 32)
            threshold = 1024 if size < 4096 else 1
            shuffled = randomizer.sample(configurations, len(configurations))
            for mode, kernel, distance, window in shuffled:
                sample = bench.sample((size, segment, 4096, reuse, 0, pattern, int(size > 16384),
                                       line, offset, seed, mode, kernel, distance, window,
                                       -1, -1, threshold, 0, 0, 1))
                if reference is None:
                    reference = sample["checksum"]
                assert sample["checksum"] == reference, (size, pattern)
                assert int(sample["stall_ns"]) <= int(sample["e2e_ns"])
                assert int(sample["prefetched_segments"]) <= (size + segment - 1) // segment
                assert sample["selected_path"] == (
                    "async" if mode == 1 or (mode == 2 and size >= threshold) else "sync"
                )
                if window > 0:
                    assert 0 < int(sample["max_ready_ahead"]) <= window
                if window == -1:
                    assert 2 <= int(sample["final_window"]) <= 64
                count += 1
        # Exercise queue reuse, tiny windows, immediate consumption, and changing demand.
        for seed in range(1, 201):
            window = randomizer.choice((1, 2, -1))
            bench.sample((65543, 512, 0, 1, seed % 3, 3, seed % 2, 128, seed % 16,
                          seed, 1, 0, seed % 9, window, -1, -1, 0, 0, 0, 1))
            count += 1

    print(f"PASS: {count} correctness cases (full memcmp, guards, sampled checksum, window bounds)")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
