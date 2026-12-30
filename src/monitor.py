"""Linux process samples. A missing measurement is never a zero."""

import json
import shlex
import time
from collections import deque
from dataclasses import dataclass, field

from session import close_ssh, read_available

PROCESS_SCRIPT = r"""
import subprocess,xml.etree.ElementTree as ET,os,json,re
from pathlib import Path
stats=[int(i) for i in Path('/proc/stat').read_text().splitlines()[0].split()[1:9]]
mem={s.split(':')[0]:int(s.split()[1]) for s in Path('/proc/meminfo').read_text().splitlines() if ':' in s}
total=mem['MemTotal']
avail=mem.get('MemAvailable',mem.get('MemFree',0))
cpu=[sum(stats),sum(stats[3:5]),os.cpu_count(),(total-avail)/1048576,total/1048576]
result=[]
issue=''
try:
    root=ET.fromstring(subprocess.check_output(['nvidia-smi','-q','-x'],timeout=9))
    result=[]
    by_pid={}
    for idx,device in enumerate(root.findall('gpu')):
        for proc in device.findall('processes/process_info'):
            pid=proc.findtext('pid','')
            if not pid.isdigit(): continue
            name=proc.findtext('process_name') or '—'
            mem=proc.findtext('used_memory') or ''
            gpu=float(mem.split()[0]) if re.match(r'^\d+(\.\d+)?\s+MiB',mem) else None
            if pid not in by_pid:
                rss=start=None
                comm=''
                try:
                    with open('/proc/'+pid+'/stat',errors='replace') as f:
                        stat=f.read()
                        body,tail=stat.rsplit(')',1)
                        comm=body.partition('(')[2].strip()
                        parts=tail.split()
                        start=int(parts[19])
                        rss=int(parts[21])*os.sysconf('SC_PAGE_SIZE')/1048576
                except (OSError,IndexError,ValueError):
                    try:
                        with open('/proc/'+pid+'/status',errors='replace') as f:
                            for line in f:
                                if line.startswith('Name:'): comm=line[5:].strip()
                                elif line.startswith('VmRSS:'): rss=int(line.split()[1])/1024
                    except (OSError,IndexError,ValueError): pass
                by_pid[pid]=rss,start,comm
            rss,start,comm=by_pid[pid]
            if name.strip().lower() in ('','—','n/a','[not found]','[unknown]','<unknown>','unknown'):
                name=comm or '—'
            result.append([idx,int(pid),name,gpu,rss,start])
except Exception:
    issue='无法读取 NVIDIA 进程，请检查 nvidia-smi 和驱动。'

"""
DISCOVER = r"""
import json,os,glob
ports=set()
for fn in glob.glob(os.path.expanduser('~/.tensorboard-info/pid-*.info')):
    try:
        with open(fn) as f: info=json.load(f)
        os.kill(int(info['pid']),0)
        port=int(info['port'])
        if 0<port<65536: ports.add(port)
    except (ValueError,TypeError,KeyError,OSError): pass
print('RA_RESULT '+json.dumps(sorted(ports)))
"""


class Sampler:
    """Repeated requests use one channel. EOF closes the remote reader."""

    def __init__(self, transport, code):
        self.transport = transport
        self.code = code
        self.channel = None

    def close(self):
        if self.channel is not None:
            ch, self.channel = self.channel, None
            close_ssh(ch)

    def read(self, rules):
        try:
            if self.channel is None:
                self.channel = self.transport.open_session(timeout=8)
                self.channel.set_combine_stderr(True)
                self.channel.settimeout(14)
                self.channel.exec_command(
                    "LC_ALL=C python3 -u -c " + shlex.quote(self.code)
                )
            ch = self.channel
            ch.sendall((json.dumps(rules, separators=(",", ":")) + "\n").encode())
            deadline = time.monotonic() + 14
            data = bytearray()
            received = 0
            while True:
                ch.settimeout(max(0.05, deadline - time.monotonic()))
                block = ch.recv(32768)
                received += len(block)
                if received > 4 * 1024 * 1024 or time.monotonic() > deadline:
                    raise TimeoutError("远端查询超时或结果过大")
                if not block:
                    raise ValueError("采集通道关闭，请检查远端 python3 环境。")
                data.extend(block)
                while b"\n" in data:
                    line, _, data = data.partition(b"\n")
                    if line.startswith(b"RA_RESULT "):
                        return json.loads(line[10:])
        except Exception:
            self.close()
            raise


def run_json(transport, code):
    with transport.open_session(timeout=8) as ch:
        ch.set_combine_stderr(True)
        ch.exec_command("LC_ALL=C python3 -c " + shlex.quote(code))
        deadline = time.monotonic() + 14
        data = bytearray()
        while True:
            data.extend(read_available(ch))
            if len(data) > 4 * 1024 * 1024 or time.monotonic() > deadline:
                raise TimeoutError("远端查询超时或结果过大")
            if ch.exit_status_ready() and not ch.recv_ready():
                break
            time.sleep(0.05)
    for line in reversed(data.decode("utf8", "replace").splitlines()):
        if line.startswith("RA_RESULT "):
            return json.loads(line[10:])
    raise ValueError("进程采集需要远端 python3 和 nvidia-smi。")


def existing_port(transport):
    try:
        ports = run_json(transport, DISCOVER)
    except Exception:
        ports = []
    if len(ports) > 1:
        raise ValueError("发现多个已有实例，请在任务中明确远端端口。")
    return ports[0] if ports else 6006


def mib(value):
    return "—" if value is None else f"{value:.1f}".removesuffix(".0") + " MiB"


@dataclass
class Process:
    pid: int
    name: str
    rss: float | None
    devices: dict = field(default_factory=dict)
    start: int | None = None

    def cells(self):
        order = sorted(self.devices)
        return (
            str(self.pid),
            self.name.rsplit("/", 1)[-1] or self.name,
            "/".join(map(str, order)),
            "/".join(mib(self.devices[i]) for i in order),
            mib(self.rss),
        )


def group_processes(rows):
    """Replace the previous sample. RSS belongs to the PID, VRAM to each GPU."""
    result = {}
    for gpu, pid, name, vram, rss, _start in rows:
        pid, gpu = int(pid), int(gpu)
        if pid not in result:
            result[pid] = Process(pid, name, rss, start=_start)
        proc = result[pid]
        if proc.name == "—" and name and name != "—":
            proc.name = name
        if proc.rss is None:
            proc.rss = rss
        prev = proc.devices.get(gpu)
        if vram is not None:
            proc.devices[gpu] = (prev or 0) + vram
        elif gpu not in proc.devices:
            proc.devices[gpu] = None
    return result


class CPU:
    def __init__(self):
        self.prev = None
        self.samples = deque(maxlen=3900)
        self.total = 0
        self.cores = 0

    def add(self, t, data):
        ticks, idle, self.cores, used, self.total = data
        util = None
        if self.prev and ticks > self.prev[0]:
            util = max(
                0, min(100, 100 * (1 - (idle - self.prev[1]) / (ticks - self.prev[0])))
            )
        self.prev = ticks, idle
        self.samples.append((t, util, used))
        while self.samples[0][0] < t - 3610:
            self.samples.popleft()
