"""Remote scripts. Arguments are always shell-quoted separately from the code."""

import shlex
from pathlib import Path

MANAGER = (Path(__file__).parent / "boards" / "worker.py").read_text(encoding="utf8")

GPU_COMMAND = (
    "LC_ALL=C nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,"
    "memory.total,temperature.gpu,power.draw --format=csv,noheader,nounits"
)

# stdin belongs to this supervisor, never to TensorBoard. The lease also handles
# broken networks where the remote sshd has not yet noticed a dead client.
SUPERVISOR = (
    MANAGER
    + r"""
task=prepare(*sys.argv[1:])
if not isinstance(task,socket.socket):
    if task:
        print("RA_MANAGED "+json.dumps(task),flush=True)
        print("RA_STARTED "+str(task["port"]),flush=True)
    sys.exit(0)
print("RA_COMPAT", flush=True)

import importlib.util, os, select, signal, socket, subprocess, sys, time

folder, port,last,reserved = sys.argv[1:5]
if not os.path.isdir(folder) or not os.access(folder, os.R_OK | os.X_OK):
    sys.exit("无法读取日志目录，请检查远端路径和权限。")
if importlib.util.find_spec("tensorboard") is None:
    sys.exit("该环境缺少 TensorBoard，请在此环境执行 python -m pip install tensorboard")
manual=int(port)
blocked={int(n) for n in reserved.split(',') if n}
candidates=[manual] if manual else ([int(last)] if int(last) else [])+list(range(6006,6134))+[0]
# Serialize automatic launch selection across concurrent sessions on this host.
for candidate in dict.fromkeys(candidates):
    if not manual and candidate in blocked:continue
    lock=socket.socket(socket.AF_UNIX)
    try:
        with socket.socket() as check:
            check.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            check.bind(("127.0.0.1",candidate))
            check.listen()
            port=str(check.getsockname()[1])
            lock.bind("\0RemoteAnything.tensorboard."+port)
            break
    except OSError as e:
        lock.close()
        if manual:sys.exit("无法监听远端端口 "+port+"，请更换端口或选择仅转发。"+str(e))
else:sys.exit("远端没有可用端口")

def stop(*args):
    raise SystemExit(0)

for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
    signal.signal(sig, stop)
if select.select([0], [], [], 0)[0] and not os.read(0, 1024):
    sys.exit(0)
child = subprocess.Popen(
    [sys.executable, "-m", "tensorboard.main", "--host", "127.0.0.1",
     "--port", port, "--logdir", folder],
    start_new_session=True, stdin=subprocess.DEVNULL)
try:
    print("RA_CHILD "+str(child.pid),flush=True)
    print("RA_STARTED " + port, flush=True)
    deadline = time.monotonic() + 60
    while child.poll() is None and time.monotonic() < deadline:
        if select.select([0], [], [], 0.5)[0]:
            if not os.read(0, 4096):
                break
            deadline = time.monotonic() + 60
finally:
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, signal.SIG_IGN)
    if child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGTERM)
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
        except ProcessLookupError:
            pass
sys.exit(child.returncode or 0)
"""
)

BOOT = r"""
set -e
expand_home() {
    case "$1" in
        '~') printf '%s' "$HOME" ;;
        '~/'*) printf '%s/%s' "$HOME" "${1:2}" ;;
        *) printf '%s' "$1" ;;
    esac
}
tool=$(expand_home "$1")
env_name=$(expand_home "$2")
folder=$(expand_home "$3")
port="$4"
program="$5"
if [ -z "$tool" ]; then
    tool=$(type -P conda || true)
    if [ -z "$tool" ]; then
        for d in "$HOME"/{miniconda3,anaconda3,miniforge3,mambaforge} /opt/{conda,miniconda3,anaconda3,miniforge3} /usr/local/{miniconda3,anaconda3}; do
            if [ -x "$d/bin/conda" ]; then tool="$d/bin/conda"; break; fi
        done
    fi
fi
if [ -d "$tool" ]; then tool="$tool/bin/conda"; fi
if [ ! -x "$tool" ]; then
    echo '找不到 Conda，请填写远端 conda 的完整路径，例如 ~/miniconda3/bin/conda。' >&2
    exit 1
fi
base=$("$tool" info --base)
source "$base/etc/profile.d/conda.sh"
conda activate "$env_name"
if [ ! -x "$CONDA_PREFIX/bin/python" ]; then
    echo '目标 Conda 环境缺少 Python。' >&2
    exit 1
fi
cd "$HOME"
exec "$CONDA_PREFIX/bin/python" -u -c "$program" "$folder" "$port" "$6" "$7" "$8"
"""


def start_command(config, owner=""):

    return shlex.join(
        [
            "bash",
            "-lc",
            BOOT,
            "tensordesk",
            config.conda,
            config.env,
            config.logdir,
            str(config.remote),
            SUPERVISOR,
            str(config.last_remote),
            ",".join(map(str, config.reserved_remote)),
            owner,
        ]
    )
