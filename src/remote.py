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
print("RA_DIRECT", flush=True)

import select, signal

folder, port,last,reserved = sys.argv[1:5]
number,lock = reserve_port(port,last,reserved)
port = str(number)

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
    # Popen has completed exec. Future launches can now identify this child in
    # /proc and offer forwarding without taking ownership of this SSH session.
    task.close()
    identity = describe(child.pid) or {}
    print("RA_CHILD", child.pid, identity.get("birth", ""), flush=True)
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
exec "$CONDA_PREFIX/bin/python" -u -c "$program" "$folder" "$port" "$6" "$7" "$8" "$9"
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
            getattr(config, "runtime", "tmux"),
        ]
    )
