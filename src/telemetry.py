"""Bounded host measurements and independent process/idle alert state."""

from i18n import tr

import json
import time
from collections import deque
from dataclasses import dataclass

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
paths=[('/','/'),('~',os.path.expanduser('~'))]
try:
    with open('/proc/self/mountinfo',errors='replace') as mounts:
        for row in mounts:
            fields,sep,info=row.partition(' - ')
            if not sep or len(fields.split())<5 or len(info.split())<2:continue
            fs,source=info.split()[:2]
            if fs in ('squashfs','iso9660','tmpfs','devtmpfs','proc','sysfs','ramfs','autofs'):continue
            target=re.sub(r'\\([0-7]{3})',lambda m:chr(int(m.group(1),8)),fields.split()[4])
            if (source.startswith('/dev/') or fs=='zfs' or
                (fs in ('9p','drvfs') and re.fullmatch(r'/mnt/[a-zA-Z]',target))):
                if not target.startswith(('/proc/','/sys/','/dev/','/run/','/var/lib/docker/')):
                    paths.append((target,target))
            if len(paths)>=1024:break
except OSError:pass
for mount,path in paths:
    try:
        dev=os.stat(path).st_dev
        if dev in seen or not os.path.isdir(path):continue
        size=shutil.disk_usage(path)
        if size.total<=0:continue
        disks.append([mount[:512],size.free,size.total,size.used])
        seen.add(dev)
        if len(disks)>=128:break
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
                        if mode=='pid': hit=str(pid)==pat
                        elif mode=='cwd': hit=cwd==pat or cwd.startswith(pat.rstrip('/')+'/')
                        elif mode=='script': hit=any(pat in a for a in names[1:])
                        else: hit=any(pat in a for a in names)
                        if not hit:continue
                        if len(matches)>=256:
                            complete=False
                            break
                        io=None
                        try:
                            io=sum(int(s.split()[1]) for s in (p/'io').read_text().splitlines() if s.startswith(('rchar:', 'wchar:')))
                        except OSError:pass
                        matches.append([i,pid,start,comm,parts[0],(int(parts[11])+int(parts[12]))/hz,io,int(parts[21])*os.sysconf("SC_PAGE_SIZE")/1048576])
                except (FileNotFoundError,ProcessLookupError):continue
                except (OSError,ValueError,IndexError):complete=False
    except OSError: complete=False
print('RA_RESULT '+json.dumps([cpu,result[:1024],issue,[net,disks,rules,alive,matches,complete]]))
"""


def sample_code(base):
    # One Python process per SSH transport, reading a JSON request for each sample.
    # Use a function so request-local process lists are released after each pass.
    from textwrap import indent

    return (
        "import sys,json\ndef sample(rules):\n"
        + indent(base + EXTRA, "    ")
        + "\nfor request in sys.stdin:\n    sample(json.loads(request))\n"
    )


def rate(value):
    if value is None:
        return "—"
    for unit in ("B/s", "KiB/s", "MiB/s", "GiB/s"):
        if value < 1024 or unit == "GiB/s":
            return f"{value:.1f} {unit}"
        value /= 1024


@dataclass(frozen=True)
class NetworkStatus:
    text: str
    kind: str
    show_speed: bool = False


class Host:
    def __init__(self):
        self.net = None
        self.network = deque(maxlen=3900)
        self.speed = (None, None)
        self.disks = []
        self.latency = None
        self.probe_missed = False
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
        self.network.append((now, *self.speed))
        while self.network and self.network[0][0] < now - 3610:
            self.network.popleft()
        if sent != [list(r) for r in rules]:
            return []
        self.complete = complete
        if not complete:
            return []
        visible = {tuple(x) for x in alive}
        next_items = {}
        for idx, pid, start, name, state, cpu, io, *extra in matches:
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
                rss=extra[0] if extra else None,
                first=prev["first"] if prev else now,
            )
        ended = []
        for key, prev in self.tracked.items():
            if key in next_items or key[1:] in visible:
                continue
            if prev["miss"]:
                ended.append(
                    tr("{0}  ·  PID {1}  ·  {2}  ·  {3}  ·  已监视 {4} 秒").format(
                        prev["name"],
                        key[1],
                        rules[key[0]][1],
                        time.strftime("%H:%M:%S", time.localtime(now)),
                        int(now - prev["first"]),
                    )
                )
            else:
                next_items[key] = dict(prev, miss=1, status=tr("核实中"), motion=None)
        self.tracked = next_items
        return list(dict.fromkeys(ended))

    def probe(self, latency):
        self.latency = latency
        self.probe_missed = latency is None

    def network_status(self, interval, failed=False):
        """SSH liveness and readable interface counters are independent."""
        if failed:
            return NetworkStatus(tr("SSH 连接异常"), "offline")
        stale = (
            self.updated is not None
            and time.monotonic() - self.updated > max(15, interval * 3)
        )
        has_rate = bool(self.network) and any(
            value is not None for value in self.network[-1][1:]
        )
        if self.probe_missed:
            return NetworkStatus(
                tr("SSH 探测超时 · 重试中"), "warning", has_rate and not stale
            )
        if stale:
            return NetworkStatus(tr("SSH 在线 · 采样延迟"), "warning")
        if not has_rate:
            if self.network and self.net is None:
                return NetworkStatus(tr("SSH 在线 · 速率不可用"), "warning")
            return NetworkStatus(tr("SSH 在线 · 采样中"), "waiting")
        status = tr("SSH 已连接")
        if self.latency is not None:
            status += f"  ·  {self.latency:.0f} ms"
        return NetworkStatus(status, "online", True)

    def summary(self, status=None):
        status = status or self.network_status(3)
        rx, tx = self.speed if status.show_speed else (None, None)
        speed = tr("接收 ↓ {0}     发送 ↑ {1}").format(rate(rx), rate(tx))
        disk = "    ".join(
            f"{d}   {avail / 2**30:.1f} / {total / 2**30:.1f} GiB"
            for d, avail, total, *_ in self.disks
        )
        return status.text, speed, disk or "—"

    def detail(self, i):
        items = [
            f"PID {pid}   {v['name']}   ·   {tr(v['status'])}   {v['motion'] or ''}"
            for (idx, pid, _), v in self.tracked.items()
            if idx == i
        ]
        if not self.complete:
            return tr("采集不完整，已暂停退出判断")
        if not items:
            return tr("等待匹配的进程")
        return "\n".join(items[:8]) + (
            tr("\n另有 {0} 条").format(len(items) - 8) if len(items) > 8 else ""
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
        if not 0 <= self.filters["status"] <= 3:
            self.filters["status"] = 0
        self.streak = {}

    def configure(self, values, *, save=True):
        if values["notify"] != self.filters["notify"]:
            self.streak.clear()
        self.filters = values
        if save:
            self.save()

    def save(self):
        self.path.write_text(
            json.dumps(self.filters, ensure_ascii=False), encoding="utf8"
        )

    @staticmethod
    def valid(row):
        use, used, total = map(number, row[2:5])
        return (
            None not in (use, used, total)
            and total > 0
            and 0 <= use <= 100
            and 0 <= used <= total
        )

    def data(self, row):
        use, used, total = map(number, row[2:5])
        if not self.valid(row):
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
            and (status == 0 or idle is (True, False, None)[status - 1])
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
            idle, _ = self.data(d.row)
            if idle is False:
                self.streak.pop(key, None)
            elif idle is None:
                if self.streak.get(key) != 2:
                    self.streak.pop(key, None)
            elif self.streak.get(key) != 2 and self.matches(d.row, True):
                self.streak[key] = self.streak.get(key, 0) + 1
                if self.streak[key] < 2:
                    continue
                ready.append(
                    tr("GPU {0} · {1} · 可用 {2:.1f} GiB").format(
                        idx, d.row[1], self.data(d.row)[1]
                    )
                )
            elif self.streak.get(key) == 1:
                self.streak.pop(key, None)
        return ready
