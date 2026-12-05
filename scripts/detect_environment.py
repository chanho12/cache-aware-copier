#!/usr/bin/env python3
import argparse
import datetime
import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

from bench_protocol import ROOT


def run(*command):
    try:
        out = subprocess.run(command, text=True, capture_output=True, timeout=8)
        return out.returncode, out.stdout.strip(), out.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, "", str(error)


def read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def cpulist(text):
    cpus = set()
    for item in filter(None, text.split(",")):
        lower, upper = (item.split("-", 1) + [item])[:2]
        cpus.update(range(int(lower), int(upper) + 1))
    return sorted(cpus)


def linux_topology():
    cpus = sorted(os.sched_getaffinity(0))
    base = Path("/sys/devices/system/cpu")
    layout = {}
    caches = {}
    for cpu in cpus:
        node = base / f"cpu{cpu}"
        siblings = cpulist(read(node / "topology/thread_siblings_list"))
        entries = []
        for entry in (node / "cache").glob("index*"):
            level = read(entry / "level")
            shared = read(entry / "shared_cpu_list")
            if not level or not shared:
                continue
            cache = dict(level=int(level), shared_cpus=cpulist(shared),
                         kind=read(entry / "type"), size=read(entry / "size"),
                         line=int(read(entry / "coherency_line_size") or 0))
            caches[(level, cache["kind"], shared)] = cache
            if cache["kind"] in ("Unified", "Data"):
                entries.append((int(level), frozenset(cache["shared_cpus"])))
        llc = max(entries, key=lambda entry: entry[0], default=(0, frozenset()))
        layout[cpu] = set(siblings), llc[0], llc[1]

    pairs = {}
    for app in cpus:
        siblings, level, llc = layout[app]
        for worker in cpus:
            if app == worker:
                continue
            _, other_level, other_llc = layout[worker]
            if worker in siblings:
                pairs.setdefault("smt_siblings", [app, worker])
            elif siblings and llc and level == other_level and llc == other_llc:
                pairs.setdefault("same_llc", [app, worker])
            elif siblings and llc and other_llc and level == other_level and llc.isdisjoint(other_llc):
                pairs.setdefault("different_llc", [app, worker])
        if len(pairs) == 3:
            break
    return cpus, layout, list(caches.values()), pairs


def apple_hardware(snapshot):
    keys = ["hw.model", "hw.memsize", "hw.physicalcpu", "hw.logicalcpu", "hw.cachelinesize",
            "hw.l1dcachesize", "hw.l1icachesize", "hw.l2cachesize", "hw.l3cachesize",
            "hw.nperflevels", "machdep.cpu.brand_string"]
    subkeys = ("name", "physicalcpu", "cpusperl2", "l1dcachesize", "l1icachesize",
               "l2cachesize", "cpusperl3", "l3cachesize")
    keys.extend(f"hw.perflevel{i}.{key}" for i in range(2) for key in subkeys)
    _, data, error = run("/usr/sbin/sysctl", *keys)
    source = "sysctl"
    if not data and snapshot:
        data = snapshot.read_text()
        source = "same-host read-only sysctl snapshot (outside restricted measurement sandbox)"
    values = {}
    for row in data.splitlines():
        name, marker, value = row.partition(": ")
        if marker and name in keys:
            values[name] = int(value) if value.isdigit() else value
    _, profile, _ = run("/usr/sbin/system_profiler", "SPHardwareDataType", "-json")
    hardware = json.loads(profile or "{}").get("SPHardwareDataType", [{}])[0]
    numbers = re.fullmatch(r"proc (\d+):\d+:(\d+):(\d+)", hardware.get("number_processors", ""))
    count = int(numbers[1]) if numbers else None
    if numbers:
        values.setdefault("hw.physicalcpu", count)
    values.setdefault("hw.logicalcpu", os.cpu_count())
    values.setdefault("hw.model", hardware.get("machine_model"))
    values.setdefault("machdep.cpu.brand_string", hardware.get("chip_type"))
    return values, source, error, hardware.get("physical_memory"), subkeys


def detect(snapshot):
    system = platform.system()
    machine = platform.machine()
    compiler = run(os.environ.get("CC", "cc"), "--version")[1]
    environment = {
        "target": "Copier-inspired User-space Microbenchmark",
        "collected_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "os": system, "os_release": platform.release(), "architecture": machine,
        "compiler": compiler, "optimization": "-O3 -g -std=c11",
        "python": platform.python_version(),
    }
    if system == "Darwin":
        v, source, note, ram, subkeys = apple_hardware(snapshot)
        environment.update(
            os="macOS", os_version=platform.mac_ver()[0], os_build=run("sw_vers", "-buildVersion")[1],
            model=v.get("hw.model"), cpu=v.get("machdep.cpu.brand_string"),
            physical_cores=v.get("hw.physicalcpu"), logical_cores=v.get("hw.logicalcpu"),
            memory_bytes=v.get("hw.memsize"), memory_reported=ram,
            cache_line_bytes=v.get("hw.cachelinesize", 128 if machine == "arm64" else 64),
            cache={
                "source": source, "direct_probe_note": note or "OK",
                "l1_data_bytes_default": v.get("hw.l1dcachesize"),
                "l1_instruction_bytes_default": v.get("hw.l1icachesize"),
                "l2_bytes_default": v.get("hw.l2cachesize"), "l3_bytes": v.get("hw.l3cachesize"),
                "l3_note": "No L3 or SoC system-cache topology exposed by queried sysctls",
                "performance_levels": [
                    {key: v.get(f"hw.perflevel{i}.{key}") for key in subkeys}
                    for i in range(v.get("hw.nperflevels", 0))
                ],
            },
            affinity={"status": "UNSUPPORTED", "reason": "macOS has no public exact CPU binding API",
                      "pairs": {}},
            simd={"sse": "UNSUPPORTED", "sse2": "UNSUPPORTED", "avx": "UNSUPPORTED",
                  "avx2": "UNSUPPORTED", "neon": machine == "arm64"} if machine == "arm64"
                 else {key: bool(run("/usr/sbin/sysctl", "-n", name)[1] == "1")
                       for key, name in (("sse", "hw.optional.sse"),
                                         ("sse2", "hw.optional.sse2"),
                                         ("avx", "hw.optional.avx1_0"),
                                         ("avx2", "hw.optional.avx2_0"))},
            perf={"status": "UNSUPPORTED", "reason": "Linux perf requires Linux"},
        )
        power = run("/usr/bin/pmset", "-g", "batt")[1].splitlines()
        environment["power_source"] = power[0] if power else None
        powermetrics = run("/usr/bin/powermetrics", "-n", "1", "-i", "100", "-s", "cpu_power")
        xctrace = run("xcrun", "xctrace", "list", "templates")
        environment["hardware_counters"] = {
            "status": "N/A", "reason": "No usable unprivileged PMU tool was found",
            "powermetrics_probe": powermetrics[2] or powermetrics[1][:160],
            "xctrace_probe": xctrace[2] or xctrace[1][:160],
        }
    elif system == "Linux":
        cpus, layout, caches, pairs = linux_topology()
        proc = read(Path("/proc/cpuinfo"))
        label = re.search(r"^(?:model name|Hardware)\s*:\s*(.+)", proc, re.M)
        flags = re.search(r"^(?:flags|Features)\s*:\s*(.*)", proc, re.M)
        features = set(flags[1].split()) if flags else set()
        ram = re.search(r"^MemTotal:\s+(\d+)", read(Path("/proc/meminfo")), re.M)
        perf = run("perf", "stat", "-e", "cycles", "--", "true")
        environment.update(
            cpu=label[1] if label else None, logical_cores=os.cpu_count(),
            logical_cores_available=len(cpus),
            physical_cores_available=len({tuple(sorted(row[0])) for row in layout.values()})
            if all(row[0] for row in layout.values()) else None,
            memory_bytes=int(ram[1]) * 1024 if ram else None, cache=caches,
            cache_line_bytes=next((c["line"] for c in caches if c["line"]), 64),
            simd={feature: feature in features for feature in ("sse", "sse2", "avx", "avx2", "asimd")},
            affinity={"status": "AVAILABLE", "pairs": pairs, "allowed_cpus": cpus},
            perf={"installed": bool(shutil.which("perf")), "usable_cycles_probe": perf[0] == 0,
                  "probe": perf[2]},
            hardware_counters={"status": "N/A", "reason": "Per-sample PMU collection is unavailable"},
        )
    else:
        raise SystemExit(f"unsupported platform {system}")
    return environment


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--sysctl-snapshot", type=Path)
    cli.add_argument("--output", type=Path, default=ROOT / "results/environment.json")
    options = cli.parse_args()
    data = detect(options.sysctl_snapshot)
    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
