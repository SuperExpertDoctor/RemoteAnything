"""Bounded host measurements and independent process/idle alert state."""

import json
import time

from curves import number

# The SSH process returns only matches, counters and names. Command lines stay remote.
EXTRA = r"""
import shutil, time
net=None
try:
    counters=[ln.rsplit(':',1)[1].split() for ln in Path('/proc/net/dev').read_text().splitlines()[2:] if ':' in ln and ln.split(':')[0].strip()!='lo']
    net=[time.monotonic(),sum(int(c[0]) for c in counters),sum(int(c[8]) for c in counters)]
except (OSError,IndexError,ValueError):pass
disks=[]
seen=set()
for mount in ('/','~'):
    try:
        path=os.path.expanduser(mount)
        dev=os.stat(path).st_dev
        if dev in seen:continue
        size=shutil.disk_usage(path)
        disks.append([mount,size.free,size.total])
        seen.add(dev)
    except OSError:pass
matches=[]
alive=[]
complete=True
if rules:
    hz=os.sysconf('SC_CLK_TCK')
    norm=[(mode,os.path.realpath(os.path.expanduser(s)) if mode=='cwd' else s.casefold()) for mode,s in rules]
    try:
        with os.scandir('/proc') as dirs:
            for entry in dirs:
                if not entry.name.isdigit() or int(entry.name)==os.getpid(): continue
                if len(alive)>=32768:
                    complete=False
                    break
                p=Path(entry.path)
                try:
                    if entry.stat().st_uid!=os.geteuid():continue
                    stat=(p/'stat').read_text(errors='replace')
                    parts=stat.rsplit(')',1)[1].split()
                    if parts[0] in ('Z','X','x'):continue
                    pid=int(entry.name)
                    start=int(parts[19])
                    alive.append([pid,start])
                    comm=stat[stat.index('(')+1:stat.rindex(')')][:128]
                    try: cwd=os.readlink(p/'cwd')
                    except OSError:cwd=''
                    names=[comm.casefold()]
                    try:
                        with (p/'cmdline').open('rb') as f:
                            args=f.read(4096).decode(errors='replace').split('\0')
                        names.extend(os.path.basename(a).casefold() for i,a in enumerate(args[:12]) if i==0 or a.endswith(('.py','.sh','.pl','.js')))
                    except OSError:pass
                    for i,(mode,pat) in enumerate(norm):
                        hit=(cwd==pat or cwd.startswith(pat.rstrip('/')+'/')) if mode=='cwd' else any(pat in a for a in names)
                        if not hit:continue
                        if len(matches)>=256:
                            complete=False
                            break
                        io=None
                        try:
                            io=sum(int(s.split()[1]) for s in (p/'io').read_text().splitlines() if s.startswith(('rchar:', 'wchar:')))
                        except OSError:pass
                        matches.append([i,pid,start,comm,parts[0],(int(parts[11])+int(parts[12]))/hz,io])
                except (FileNotFoundError,ProcessLookupError):continue
                except (OSError,ValueError,IndexError):complete=False
    except OSError: complete=False
print('RA_RESULT '+json.dumps([cpu,result[:1024],issue,[net,disks,rules,alive,matches,complete]]))
"""


def sample_code(base, rules):
    return "rules=" + repr([list(pair) for pair in rules]) + "\n" + base + EXTRA


def rate(value):
    if value is None:
        return "—"
    for unit in ("B/s", "KiB/s", "MiB/s", "GiB/s"):
        if value < 1024 or unit == "GiB/s":
            return f"{value:.1f} {unit}"
        value /= 1024


class Host:
    def __init__(self):
        self.net = None
        self.speed = (None, None)
        self.disks = []
        self.latency = None
        self.tracked = {}
        self.complete = True
        self.updated = None

    def update(self, payload, rules, now):
        net, self.disks, sent, alive, matches, complete = payload
        self.updated = time.monotonic()
        self.speed = (None, None)
        if net and self.net and net[0] > self.net[0]:
            self.speed = tuple(
                (v - u) / (net[0] - self.net[0]) if v >= u else None
                for v, u in zip(net[1:], self.net[1:])
            )
        self.net = net
        if sent != [list(r) for r in rules]:
            return []
        self.complete = complete
        if not complete:
            return []
        visible = {tuple(x) for x in alive}
        next_items = {}
        for idx, pid, start, name, state, cpu, io in matches:
            key = (idx, pid, start)
            prev = self.tracked.get(key)
            motion = None
            active_at = None
            if prev and now > prev["time"]:
                delta = now - prev["time"]
                util = max(0, (cpu - prev["cpu"]) * 100 / delta)
                flow = (
                    None
                    if io is None or prev["io"] is None
                    else max(0, (io - prev["io"]) / delta)
                )
                motion = f"CPU {util:.1f}%   ·   I/O {rate(flow)}"
                active_at = now if util > 0 or flow else prev["active_at"]
            if state == "T" or state == "t":
                status = "暂停"
            elif state == "D":
                status = "等待 I/O"
            elif state == "R" or active_at and now - active_at <= 30:
                status = "近期活跃"
            else:
                status = "存活 · 低活动" if motion else "存活 · 采样中"
            next_items[key] = dict(
                name=name,
                time=now,
                cpu=cpu,
                io=io,
                motion=motion,
                active_at=active_at,
                status=status,
                miss=0,
            )
        ended = []
        for key, prev in self.tracked.items():
            if key in next_items or key[1:] in visible:
                continue
            if prev["miss"]:
                ended.append(f"{prev['name']}  ·  PID {key[1]}")
            else:
                next_items[key] = dict(prev, miss=1, status="核实中", motion=None)
        self.tracked = next_items
        return list(dict.fromkeys(ended))

    def summary(self):
        speed = f"接收 ↓ {rate(self.speed[0])}     发送 ↑ {rate(self.speed[1])}"
        disk = "    ".join(
            f"{d}   {avail / 2**30:.1f} / {total / 2**30:.1f} GiB"
            for d, avail, total in self.disks
        )
        status = "SSH 在线"
        if self.latency is not None:
            status += f"  ·  {self.latency:.0f} ms"
        return status, speed, disk or "—"

    def detail(self, i):
        items = [
            f"PID {pid}   {v['name']}   ·   {v['status']}   {v['motion'] or ''}"
            for (idx, pid, _), v in self.tracked.items()
            if idx == i
        ]
        if not self.complete:
            return "采集不完整，已暂停退出判断"
        if not items:
            return "等待匹配的进程"
        return "\n".join(items[:8]) + (
            f"\n另有 {len(items) - 8} 条" if len(items) > 8 else ""
        )


class Radar:
    def __init__(self, path):
        self.path = path
        self.filters = dict(model="", free=0, util=5, used=1, status=0, notify=False)
        try:
            raw = json.loads(path.read_text(encoding="utf8"))
            for k, v in self.filters.items():
                if type(raw.get(k)) is type(v):
                    self.filters[k] = raw[k]
        except (OSError, ValueError, AttributeError):
            pass
        self.streak = {}

    def configure(self, values):
        self.streak.clear()
        self.filters = values
        self.path.write_text(json.dumps(values, ensure_ascii=False), encoding="utf8")

    def data(self, row):
        use, used, total = map(number, row[2:5])
        if None in (use, used, total):
            return None, None
        free = (total - used) / 1024
        idle = use <= self.filters["util"] and used <= self.filters["used"] * 1024
        return idle, free

    def matches(self, row, alert=False):
        idle, free = self.data(row)
        f = self.filters
        status = 1 if alert else f["status"]
        return (
            f["model"].casefold() in row[1].casefold()
            and (not f["free"] or free is not None and free >= f["free"])
            and (status == 0 or idle is (status == 1))
        )

    def sample(self, n):
        ready = []
        for key in list(self.streak):
            if key[0] is n and key[1] not in n.devices:
                del self.streak[key]
        if not self.filters["notify"]:
            return ready
        for idx, d in n.devices.items():
            key = (n, idx)
            self.streak[key] = (
                min(3, self.streak.get(key, 0) + 1) if self.matches(d.row, True) else 0
            )
            if self.streak[key] == 2:
                ready.append(
                    f"GPU {idx} · {d.row[1]} · 可用 {self.data(d.row)[1]:.1f} GiB"
                )
        return ready
