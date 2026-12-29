"""Prepare shared assets and the signed-by-hash OHPM dependency for DevEco Studio."""
import base64
import hashlib
import io
from pathlib import Path
import shutil
import tarfile
import urllib.request

root = Path(__file__).resolve().parent
main = root / "entry/src/main"
assets = main / "resources/rawfile"
assets.mkdir(parents=True, exist_ok=True)
src = root.parent.parent
for script in (root.parent/"shared/probe.py", src/"boards/worker.py", src/"boards/related_agent.py", root.parent/"shared/mobile_board.py", root.parent/"shared/mobile_rpc.py",
               root.parent/"shared/workbench.html", root.parent/"shared/artifacts.py", src/"training/events.py",
               src/"tasks/agent.py", src/"gitgraph/worktree.py", src/"gitgraph/reader.py"):
    shutil.copyfile(script, assets/script.name)

# Extract only the platform-neutral headers, arm64 library, CMake target and
# notices. The complete HAR declares a 2in1 demo module, not a phone ability.
url = "https://ohpm.openharmony.cn/ohpm/libssh2-oh/-/libssh2-oh-0.1.1.har"
digest = "zJaPmgC3tkZMFrtMnqb9CgIcGeKpehDPnPDr+y/kyfjzcnXedEYs7UJosC0SEQbAagMB2qYiyTW5gmtJxVOpSQ=="
with urllib.request.urlopen(url, timeout=40) as stream:
    payload = stream.read(1024*1024)
if hashlib.sha512(payload).digest() != base64.b64decode(digest):
    raise RuntimeError("Invalid libssh2-oh archive")
target = main / "cpp/vendor"
with tarfile.open(fileobj=io.BytesIO(payload)) as package:
    for name in ("include/libssh2.h", "include/libssh2_sftp.h", "include/libssh2_publickey.h",
                 "include/libssh2-oh.cmake", "libs/arm64-v8a/libssh2.a",
                 "LICENSE", "NOTICE", "licenses/libssh2-COPYING"):
        path = target/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(package.extractfile("package/"+name).read())
        if name.startswith("licenses/") or name in ("LICENSE","NOTICE"):
            shutil.copyfile(path, assets/path.name)
print("Prepared scripts, library, headers and licenses")
