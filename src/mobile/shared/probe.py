"""One Linux snapshot. No writes, remote packages, process arguments or elevated permissions."""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path


def gpu_data():
    binary = shutil.which("nvidia-smi")
    if not binary:
        return []
    fields = "index,name,utilization.gpu,memory.used,memory.total,temperature.gpu"
    try:
        lines = subprocess.check_output(
            [binary, "--query-gpu=" + fields, "--format=csv,noheader,nounits"],
            timeout=4, stderr=subprocess.DEVNULL, universal_newlines=True
        )
    except (OSError, subprocess.SubprocessError):
        return []
    result = []
    for row in lines.splitlines()[:256]:
        values = [x.strip() for x in row.split(",")]
        if len(values) != 6:
            continue
        nums = [int(x) if x.isdigit() else -1 for x in values[2:]]
        result.append([values[0], values[1]] + nums)
    return result


def snapshot():
    cpu = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    mem = {x.split()[0]: int(x.split()[1]) for x in Path("/proc/meminfo").read_text().splitlines()}
    net = [x.split(":")[1].split() for x in Path("/proc/net/dev").read_text().splitlines()[2:]
           if ":" in x and x.split(":")[0].strip() != "lo"]
    counters = [time.monotonic(), sum(cpu), cpu[3]+cpu[4], sum(int(x[0]) for x in net), sum(int(x[8]) for x in net)]
    disks = []
    seen = set()
    for path in ("/", "/data", os.path.expanduser("~"), "/mnt", "/home"):
        try:
            device = os.stat(path).st_dev
            if device not in seen:
                disk = shutil.disk_usage(path)
                disks.append([path, disk.used, disk.total])
                seen.add(device)
        except OSError:
            pass
    return dict(counters=counters, memory=[mem["MemTotal:"]-mem["MemAvailable:"], mem["MemTotal:"]],
                cores=os.cpu_count(), disks=disks, gpu=gpu_data())


if __name__ == "__main__":
    print("RA_METRICS " + json.dumps(snapshot()))
