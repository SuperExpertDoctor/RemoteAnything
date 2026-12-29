"""One-shot requests for a single TensorBoard log directory."""

import base64
from pathlib import Path
import zlib

from remote import MANAGER
from ssh_request import run_request
from tasks.operations import PROGRAM

# The process agent supplies panes(), annotate(), identity checks and act().
# The board helper supplies canonical(), describe() and session_name().
SOURCE = "\n".join(
    (
        MANAGER,
        PROGRAM,
        Path(__file__).with_name("related_agent.py").read_text(encoding="utf8"),
        "dispatch = dispatch_related",
    )
)


# Transfer only the bundled program, never user content. Compression keeps
# periodic service identity checks below the size of a full process survey.
PROGRAM_WIRE = (
    "import base64,zlib\nexec(compile(zlib.decompress(base64.b64decode("
    + repr(base64.b64encode(zlib.compress(SOURCE.encode("utf8"))))
    + ")), '<remoteanything-related>', 'exec'))"
)


def request(transport, folder, action, *, owner="", items=(), force=False, cancel=None):
    keys = (
        "pid",
        "uid",
        "name",
        "boot",
        "start",
        "kind",
        "directory",
        "port",
        "configured",
    )
    payload = dict(
        folder=folder,
        owner=owner,
        action=action,
        force=force,
        items=[{k: row[k] for k in keys if k in row} for row in items],
    )
    return run_request(transport, PROGRAM_WIRE, payload, cancelled=cancel)


def verify(transport, folder, row, cancel):
    if request(transport, folder, "verify", items=[row], cancel=cancel) is not True:
        raise RuntimeError("所选服务已变化，请重新检测。")
