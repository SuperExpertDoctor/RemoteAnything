"""Opt-in desktop CLI adapters. Only typed, numeric evidence crosses the boundary."""

import json
import os
import re
import signal
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .domain import METRICS, checked, rule

PROVIDERS = {
    "codex": ("Codex CLI", "api.openai.com"),
    "claude": ("Claude Code", "api.anthropic.com"),
    "gemini": ("Gemini CLI", "generativelanguage.googleapis.com"),
    "opencode": ("OpenCode", "opencode.ai"),
}


def executable(cfg):
    name = cfg["provider"]
    path = cfg.get("binary", "").strip()
    if name not in PROVIDERS:
        raise ValueError("请选择支持的 CLI")
    if path:
        p = Path(path).expanduser()
        if not p.is_absolute() or not p.is_file() or not os.access(p, os.X_OK):
            raise ValueError("请选择已安装的 CLI")
        path = str(p)
    else:
        # Do not discover binaries in the working directory or from empty PATH elements.
        # An extracted portable app may be launched from an untrusted downloads folder.
        path = None
        for part in os.get_exec_path():
            folder = Path(part.strip('"'))
            if not folder.is_absolute() or folder == Path.cwd():
                continue
            if os.name == "nt" and str(folder).startswith("\\\\"):
                continue
            suffixes = (".exe", ".cmd", ".bat") if os.name == "nt" else ("",)
            for suffix in suffixes:
                candidate = folder / (name + suffix)
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    path = str(candidate)
                    break
            if path:
                break
    if not path:
        raise ValueError("找不到可执行程序，请安装或指定 CLI 路径")
    if os.name == "nt" and (
        re.search(r'[%!^&|<>\r\n"]', path)
        or Path(path).suffix.lower() not in (".cmd", ".exe", ".bat")
    ):
        raise ValueError("请指定可执行文件或标准 npm 启动器")
    return path


def codex_route():
    """Respect a named HTTPS provider without importing hooks, plugins or MCPs."""
    from urllib.parse import urlsplit

    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10 on Ubuntu 22.04
        import tomli as tomllib

    f = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    if not f.is_file():
        return [], ""
    conf = tomllib.loads(f.read_text(encoding="utf-8-sig"))
    name = conf.get("model_provider")
    opts = []
    model = conf.get("model", "")
    if re.fullmatch(r"[a-zA-Z0-9_./:-]{1,100}", model):
        opts += ["-c", "model='" + model + "'"]
    if not name or name == "openai":
        return opts, ""
    p = conf.get("model_providers", {}).get(name, {})
    url = p.get("base_url", "")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::443)?(?:/v[0-9]+)?/?", url):
        raise ValueError("当前 CLI 服务地址无法安全用于隔离分析")
    provider = "model_providers.ra_review."
    opts += [
        "-c",
        "model_provider='ra_review'",
        "-c",
        provider + "name='RA'",
        "-c",
        provider + "base_url='" + url + "'",
        "-c",
        provider + "wire_api='responses'",
    ]
    for key in ("supports_websockets", "requires_openai_auth"):
        if isinstance(p.get(key), bool):
            opts += ["-c", provider + key + "=" + str(p[key]).lower()]
    if re.fullmatch("[A-Za-z_][A-Za-z0-9_]{0,63}", p.get("env_key", "")):
        opts += ["-c", provider + "env_key='" + p["env_key"] + "'"]
    return opts, urlsplit(url).hostname


def network(cfg):
    host = (
        cfg.get("probe", "").strip()
        or (codex_route()[1] if cfg["provider"] == "codex" else "")
        or PROVIDERS[cfg["provider"]][1]
    )
    if not re.fullmatch("[a-zA-Z0-9.-]{1,240}", host):
        raise ValueError("联网检测请只填写 HTTPS 域名")
    try:
        with (
            socket.create_connection((host, 443), timeout=7) as sock,
            ssl.create_default_context().wrap_socket(sock, server_hostname=host),
        ):
            pass
    except OSError as exc:
        raise ValueError("无法连接检测地址，请检查网络、证书或服务域名") from exc
    return host


def _empty_mcp(folder):
    conf = folder / "none.json"
    conf.write_text('{"mcpServers":{}}', encoding="utf8")
    return conf


def flags(cfg, folder):
    name = cfg["provider"]
    if name == "codex":
        return [
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-user-config",
            "--sandbox",
            "read-only",
            "--disable",
            "shell_tool",
            "--disable",
            "unified_exec",
            "-c",
            "web_search='disabled'",
            *codex_route()[0],
            "-",
        ]
    if name == "claude":
        return [
            "-p",
            "--tools",
            "",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--mcp-config",
            str(_empty_mcp(folder)),
        ]
    if name == "gemini":
        file = folder / "policy.toml"
        file.write_text(
            '[[rule]]\ntoolName="*"\ndecision="deny"\npriority=999\n', encoding="utf8"
        )
        return [
            "-p",
            "Read the request on stdin. Reply only in the requested format.",
            "--policy",
            str(file),
            "--output-format",
            "text",
        ]
    if name == "opencode":
        return ["run", "--pure", "--format", "json"]
    raise ValueError("不支持该 CLI")


def stop(p):
    if p.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                [
                    os.path.join(os.environ["SystemRoot"], "System32", "taskkill.exe"),
                    "/PID",
                    str(p.pid),
                    "/T",
                    "/F",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if p.poll() is None:
        p.kill()


def failure_message(stderr, raw):
    """Classify a bounded diagnostic, never return response text or credentials."""
    text = (stderr + raw).decode("utf8", errors="ignore").casefold()
    kinds = (
        (
            r"insufficient.?quota|insufficient.{0,8}(?:credit|balance)|billing|payment required|\b402\b|余额不足",
            "额度不足，请检查服务账单",
        ),
        (
            r"\b401\b|unauthori[zs]ed|invalid[ _-]?(?:api[ _-]?)?key|not (?:logged|signed) in|login required|authentication",
            "鉴权失败，请在 CLI 中重新登录",
        ),
        (r"\b403\b|forbidden|access denied", "服务拒绝访问，请检查模型权限"),
        (r"\b429\b|rate.?limit|too many requests", "请求受限，请稍后重试"),
        (
            r"\b(?:404|modelnotfounderror)\b|unknown model|model not found",
            "模型或接口不存在，请检查 CLI 配置",
        ),
        (
            r"unexpected (?:argument|option)|unrecognized|unknown (?:flag|option)|invalid option",
            "CLI 版本不兼容，请更新后重试",
        ),
        (
            r"certificate|ssl error|econn|enotfound|network error|connection refused|fetch failed|timed out",
            "模型服务连接失败，请检查网络和证书",
        ),
    )
    return next(
        (msg for pattern, msg in kinds if re.search(pattern, text)),
        "CLI 不可用，请检查版本、登录、网络及模型权限",
    )


def invoke(cfg, prompt, cancel, version=False):
    if cancel.is_set() or not cfg.get("ai"):
        raise ValueError("AI 已关闭")
    path = executable(cfg)
    if len(prompt.encode()) > 10000:
        raise ValueError("分析输入过长")
    with tempfile.TemporaryDirectory(
        prefix="ra-review-", ignore_cleanup_errors=True
    ) as temp:
        folder = Path(temp)
        command = [path] + (["--version"] if version else flags(cfg, folder))
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(("SSH_", "GIT_", "RA_JOB", "SUDO_"))
        }
        env.update(
            NO_COLOR="1",
            CI="1",
            OPENCODE_CONFIG_CONTENT='{"permission":{"*":"deny"}}',
            OPENCODE_DISABLE_AUTOUPDATE="1",
            GEMINI_CLI_NO_RELAUNCH="true",
        )
        # Bound both output streams in memory. No prompt in argv or error text.
        opts = (
            {"creationflags": subprocess.CREATE_NO_WINDOW}
            if os.name == "nt"
            else {"start_new_session": True}
        )
        try:
            proc = subprocess.Popen(
                command,
                cwd=folder,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **opts,
            )
        except OSError as exc:
            raise ValueError("无法启动 CLI，请检查路径和权限") from exc
        raw = bytearray()
        overflow = threading.Event()

        diag = bytearray()

        def diagnostic():
            try:
                while chunk := proc.stderr.read(4096):
                    diag.extend(chunk[: max(0, 16384 - len(diag))])
            except (OSError, ValueError):
                pass

        def drain():
            try:
                while chunk := proc.stdout.read(4096):
                    if len(raw) + len(chunk) > 131072:
                        overflow.set()
                        break
                    raw.extend(chunk)
            except (OSError, ValueError):
                pass

        def send():
            try:
                with proc.stdin:
                    if prompt:
                        proc.stdin.write((prompt + "\n").encode())
            except (OSError, ValueError):
                pass

        reader = threading.Thread(target=drain, daemon=True)
        writer = threading.Thread(target=send, daemon=True)
        errors = threading.Thread(target=diagnostic, daemon=True)
        errors.start()
        reader.start()
        writer.start()
        try:
            deadline = time.monotonic() + (
                8 if version else min(120, max(10, cfg["timeout"]))
            )
            while proc.poll() is None:
                if cancel.wait(0.08):
                    raise ValueError("AI 已取消")
                if overflow.is_set():
                    raise ValueError("CLI 输出过长")
                if time.monotonic() > deadline:
                    raise ValueError("AI 响应超时，规则仍有效")
            reader.join(1)
            errors.join(1)
            if cancel.is_set():
                raise ValueError("AI 已取消")
            if proc.returncode or not raw or overflow.is_set():
                raise ValueError(failure_message(diag, raw))
            txt = raw.decode(errors="replace").strip()
            if cfg["provider"] == "opencode" and not version:
                txt = "".join(
                    x.get("part", {}).get("text", "")
                    for x in (json.loads(l) for l in txt.splitlines())
                    if x.get("type") == "text"
                ).strip()
            if not txt:
                raise ValueError(failure_message(diag, raw))
            return txt
        finally:
            stop(proc)
            proc.wait(timeout=3)
            reader.join(1)
            writer.join(1)
            errors.join(1)
            if not errors.is_alive():
                proc.stderr.close()
            if not reader.is_alive():
                proc.stdout.close()


def preflight(cfg, cancel, progress=lambda s: None):
    progress("检查 CLI")
    version = invoke(cfg, "", cancel, True)
    if cancel.is_set():
        raise ValueError("AI 已取消")
    progress("HTTPS 联网检测")
    host = network(cfg)
    if cancel.is_set():
        raise ValueError("AI 已取消")
    progress("验证 AI 访问")
    answer = invoke(cfg, "Return only the exact literal RA_OK. No tools.", cancel)
    if answer.strip() != "RA_OK":
        raise ValueError("服务已响应，但未通过 AI 校验")
    return str(executable(cfg)), re.sub(r"[^\w.() -]", "", version[:60]), host


def prompt(event, hint=""):
    data = {
        "scope": event["scope"],
        "observed": {k: v for k, v in event["data"].items() if k in METRICS},
        "elapsed_seconds": int(event["stamp"] - event["since"]),
        "conditions": [x["conditions"] for x in event["rules"][:8]],
    }
    data["evidence"] = []
    for r in event["rules"][:8]:
        fact = event.get("proof", {}).get(r["id"], event)
        points = [v for _, v in fact.get("trend", ()) if isinstance(v, (int, float))]
        data["evidence"].append(
            {
                "version": r["version"],
                "measure": fact.get("metric", r["conditions"][0][0]),
                "how": r["join"],
                "observed": {k: fact["data"].get(k) for k, _, _ in r["conditions"]},
                "duration": int(fact["stamp"] - fact["since"]),
                "samples": len(points),
                "start": points[0] if points else None,
                "end": points[-1] if points else None,
            }
        )
    return (
        """仅根据下列数值判断科研服务器资源异常。只解释观测值、证据、无法确定的原因、下一步人工检查建议。
禁止执行动作、使用工具、读取文件、输出命令或请求凭据。不得直接判定泄漏。单位为GiB、%、分钟、GPU张数。
返回一行JSON对象，所有值为中文短文本，字段为 summary,evidence,uncertainty,suggestion,action。
action 只允许 observe,notify,review。分析偏好："""
        + hint[:360]
        + "\n"
        + json.dumps(data, allow_nan=False)
    )


def obj(raw):
    try:
        value = json.loads(
            raw.strip()
            .removeprefix("```json")
            .removeprefix("```")
            .removesuffix("```")
            .strip()
        )
        if not isinstance(value, dict):
            raise TypeError
        return value
    except (ValueError, TypeError):
        raise ValueError("模型返回的格式无效，请重试") from None


def parse(raw):
    d = obj(raw)
    if d.get("action") not in ("observe", "notify", "review"):
        raise ValueError("AI 仅允许提供观察与复核建议")
    lines = []
    for key, label in (
        ("summary", "分析"),
        ("evidence", "依据"),
        ("uncertainty", "不确定项"),
        ("suggestion", "建议"),
    ):
        v = d.get(key)
        if (
            not isinstance(v, str)
            or not v.strip()
            or re.search(r"(?i)(?:sk-|Bearer\s|password=|BEGIN .*PRIVATE KEY)", v)
        ):
            raise ValueError("AI 返回了不支持的内容")
        lines.append(label + "  " + " ".join(v.split())[:256])
    return "\n".join(lines)


def draft_request(text):
    return """将用户描述转换为管理规则草案，仅输出 JSON 对象。不要调用工具。字段 name 为短名称，
scope 为 job、pid 或 member，hold 为持续秒数，join 为 all 或 any，conditions 为数组，
每项是 [metric,op,limit]，metric 为 rss、vram、disk（GiB）、cards（张）、cpu_rate、util（%）、elapsed（分钟）。
op 只允许 >、<、>=、<= 或 =。禁止输出任何执行动作。描述：""" + text[:800]


def parse_draft(raw):
    data = obj(raw)
    try:
        r = rule(str(data["name"])[:60])
        r.update(
            scope=data["scope"],
            conditions=data["conditions"],
            hold=int(data["hold"]),
            join=data.get("join", "all"),
        )
        return checked(r)
    except (KeyError, ValueError, TypeError, OverflowError):
        raise ValueError("规则草案无效，请改写要求") from None
