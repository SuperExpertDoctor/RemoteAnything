"""On-demand diagnostics over the existing SSH transport, scoped to this account."""

import json
import os
import socket
import time
from monitor import run_json

PROGRAM = r"""
import json,os,pwd,time,signal,socket
from pathlib import Path

uid=os.geteuid()
user=pwd.getpwuid(uid).pw_name
hz=os.sysconf('SC_CLK_TCK')
uptime=float(Path('/proc/uptime').read_text().split()[0])
def info(pid):
    p=Path('/proc',str(pid))
    if pid<=1 or pid==os.getpid() or p.stat().st_uid!=uid: return
    stat=(p/'stat').read_text(errors='replace')
    parts=stat.rsplit(')',1)[1].split()
    if parts[0] in ('Z','X','x'):return
    name=stat[stat.index('(')+1:stat.rindex(')')][:128]
    start=int(parts[19])
    elapsed=max(.01,uptime-start/hz)
    cpu=round(100*(int(parts[11])+int(parts[12]))/hz/elapsed,1)
    try:cwd=os.readlink(p/'cwd')
    except OSError:cwd='—'
    return dict(pid=pid,name=name,user=user,start=start,cwd=cwd,rss=round(int(parts[21])*os.sysconf('SC_PAGE_SIZE')/1048576,1),cpu=cpu,since=int(time.time()-elapsed))

def processes():
    for p in Path('/proc').iterdir():
        if p.name.isdigit():
            try:
                row=info(int(p.name))
                if row:yield row
            except (ValueError,IndexError,OSError):pass

def available(port):
    try:
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            s.bind(('127.0.0.1',port))
            s.listen()
            return True
    except OSError:return False

def inspect_port(port):
    inodes=set()
    for f in ['/proc/net/tcp','/proc/net/tcp6']:
        if not os.path.isfile(f):continue
        with open(f) as stream:
            next(stream,None)
            for line in stream:
                parts=line.split()
                if int(parts[1].split(':')[1],16)==port and parts[3]=='0A':
                    inodes.add('socket:['+parts[9]+']')
    if not inodes and available(port):
        return dict(name='空闲',free=True)
    found=[]
    for item in processes():
        base=Path('/proc',str(item['pid']))
        try:
            if any(os.readlink(fd) in inodes for fd in (base/'fd').iterdir()):
                try:
                    with (base/'cmdline').open('rb') as args:
                        words=args.read(8192).decode(errors='replace').split('\0')
                    item['board']=any(os.path.basename(s) in ('tensorboard','tensorboard.main') for s in words[:5])
                    if item['board']:
                        for i,s in enumerate(words[:-1]):
                            if s=='--logdir':item['logdir']=words[i+1]
                            if s.startswith('--logdir='):item['logdir']=s[9:]
                except OSError:pass
                found.append(item)
        except OSError:pass
    if len(found)==1:return found[0]
    return dict(name='多个进程共享' if found else '占用或无权限',cwd='—')

def act(item,port,force):
    pid=item['pid']
    fd=None
    try:
        if hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal'):
            try:fd=os.pidfd_open(pid)
            except OSError:pass
        now=info(pid)
        if not now or now['start']!=item['start'] or now['name']!=item['name']:
            return '身份已变化，已跳过'
        if port and inspect_port(port).get('pid')!=pid:return '端口已变化，已跳过'
        sig=signal.SIGKILL if force else signal.SIGTERM
        if fd is not None:signal.pidfd_send_signal(fd,sig)
        else:os.kill(pid,sig)
        return '已发送退出请求'
    except ProcessLookupError:return '已退出'
    except OSError:return '无法操作，请检查权限'
    finally:
        if fd is not None:os.close(fd)

def request(action,port,items,force):
    if action=='list':
        import itertools
        return list(itertools.islice(processes(),4096))
    if action=='inspect':
        row=inspect_port(port)
        if not row.get('free'):
            row['suggest']=next((i for i in range(6006,6134) if available(i)),None)
        return row
    if action=='end':
        result=[str(x['pid'])+' '+act(x,port,force) for x in items]
        time.sleep(.4)
        return result
    raise ValueError()
"""


def remote(transport, action, port=0, items=(), force=False):
    args = json.dumps(
        [
            action,
            port,
            [{k: r[k] for k in ("pid", "start", "name")} for r in items],
            force,
        ]
    )
    return run_json(
        transport,
        PROGRAM + f"\nprint('RA_RESULT '+json.dumps(request(*json.loads({args!r}))))",
    )


def local_available(port):
    try:
        with socket.socket() as s:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            s.bind(("127.0.0.1", port))
            s.listen()
            return True
    except OSError:
        return False


def local_info(port):
    import psutil

    pids = {
        c.pid
        for c in psutil.net_connections(kind="tcp")
        if c.laddr.port == port and c.status == psutil.CONN_LISTEN
    }
    if not pids and local_available(port):
        return dict(name="空闲", free=True)
    result = dict(
        name="多个进程共享" if len(pids) > 1 else "占用或无权限",
        suggest=next((p for p in range(16006, 16134) if local_available(p)), None),
    )
    if len(pids) == 1 and None not in pids:
        pid = pids.pop()
        result["pid"] = pid
        try:
            p = psutil.Process(pid)
            result.update(name=p.name(), start=p.create_time(), user=p.username())
            result["cwd"] = p.cwd()
        except psutil.Error:
            pass
    return result


def release_local(port, old):
    import psutil

    now = local_info(port)
    pid = now.get("pid")
    if (
        not pid
        or pid in (1, os.getpid())
        or now.get("start") != old.get("start")
        or pid != old["pid"]
    ):
        raise ValueError("端口或进程已变化，已取消")
    p = psutil.Process(pid)
    if (
        p.create_time() != old.get("start")
        or p.username() != psutil.Process().username()
    ):
        raise ValueError("无法管理此进程")
    p.terminate()
    time.sleep(0.4)
    return ["已请求结束本地进程"]
