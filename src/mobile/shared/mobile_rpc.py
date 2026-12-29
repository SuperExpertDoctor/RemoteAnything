# Appended to one fixed script (agent, worktree or reader). No network listener.
import json
import sys
import shlex


def mobile_request():
    # The native host sets the operation and the explicitly unlocked repo.
    # An elevated call has stdin reserved exclusively for sudo. Only the
    # non-secret PID/port identities from the native confirmation are in argv.
    action, root = sys.argv[1:3]
    privileged = len(sys.argv) > 3
    data = sys.argv[3] if privileged else sys.stdin.buffer.readline(1048577)
    if len(data) > 1048576:
        raise ValueError("请求太大")
    req = json.loads(data)
    req["action"] = action
    if privileged and (action not in {"inspect", "end"} or "ident" not in globals()):
        raise ValueError("只允许授权检测和结束进程")
    module = globals()
    if "read_artifacts" in module:
        if privileged or action not in ("scan", "part", "processes", "browse", "observe"):
            raise ValueError("操作无效")
        return module["read_artifacts"](req)
    if "dispatch_related" in module:
        if privileged or action not in ("scan", "stop"):
            raise ValueError("操作无效")
        req["owner"] = ""
        return module["dispatch_related"](req)
    if "ident" in module:
        ident, same = module["ident"], module["same"]
        if action == "watch":
            rows = []
            for x in req.get("items", [])[:32]:
                now = ident(int(x["pid"]))
                rows.append(now if same(now, x) else None)
            return rows
        if action == "launch" and isinstance(req.get("args"), str):
            req["args"] = shlex.split(req["args"])
        if action == "list":
            return module["dispatch"](req)[:1024]
        return module["dispatch"](req)
    if "WRITE" in globals():
        req["writable"] = bool(root and root == req.get("path"))
        return module["dispatch"](req)
    if action not in {"page", "changes", "diff"}:
        raise ValueError("未知的读取请求")
    try:
        return module["run"](req)
    except module["Problem"] as exc:
        return {"error": str(exc)}


try:
    answer = mobile_request()
    encoded = json.dumps(
        answer, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    )
    if len(encoded) > 3500000:
        raise ValueError("返回数据过大，请缩小范围")
except Exception as failure:
    encoded = json.dumps({"error": str(failure)[:1000] or "操作失败"})
print("RA_RESULT " + encoded)
