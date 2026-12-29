"""Local OpenAI-compatible HTTPS adapter. Never expose requests or response bodies in errors."""

import http.client
import json
import re
import socket
import threading
import time
from urllib.parse import urlsplit

from .domain import METRICS, checked, rule

MAX_REPLY = 131072
SUFFIX = "/chat/completions"
ERRORS = {
    400: "请检查模型和接口参数",
    401: "密钥无效或已过期",
    402: "可用余额不足",
    403: "没有模型访问权限",
    404: "接口或模型不存在",
    429: "请求过于频繁",
}


def endpoint(raw):
    url = raw.strip().rstrip("/")
    if len(url) > 400 or not re.fullmatch(
        r"https://[A-Za-z0-9.-]+(?::\d{1,5})?(?:/[A-Za-z0-9._~-]+)*", url
    ):
        raise ValueError("请填写 HTTPS 服务地址，不要附加密钥、参数或用户名")
    parts = urlsplit(url)
    try:
        if (
            not parts.hostname
            or parts.port == 0
            or any(item in (".", "..") for item in parts.path.split("/"))
        ):
            raise ValueError
    except ValueError:
        raise ValueError("请检查服务地址和端口") from None
    return url if url.endswith(SUFFIX) else url + SUFFIX


def valid_model(model):
    return isinstance(model, str) and bool(re.fullmatch(r"[\w./:+@-]{1,128}", model))


def guard(cancel):
    if cancel.is_set():
        raise ValueError("AI 已取消")


def request(url, key, cancel, timeout, data=None, progress=lambda _: None):
    guard(cancel)
    if not re.fullmatch(r"[!-~]{1,1024}", key):
        raise ValueError("请填写 API Key")
    parts = urlsplit(url)
    limit = max(1, min(120, timeout))
    conn = http.client.HTTPSConnection(
        parts.hostname, parts.port, timeout=min(8, limit)
    )
    deadline = time.monotonic() + limit
    done = threading.Event()
    try:
        conn.connect()
        sock = conn.sock

        def interrupt():
            while not done.wait(0.15):
                if cancel.is_set() or time.monotonic() >= deadline:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return

        threading.Thread(target=interrupt, daemon=True, name="ra-api-timeout").start()
        guard(cancel)
        sock.settimeout(limit)
        progress("网络可达 · 正在验证密钥")
        payload = (
            None if data is None else json.dumps(data, ensure_ascii=False).encode()
        )
        if payload and len(payload) > 32768:
            raise ValueError("分析内容过长")
        conn.request(
            "GET" if payload is None else "POST",
            parts.path,
            body=payload,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        with conn.getresponse() as response:
            guard(cancel)
            if response.status != 200:
                if 300 <= response.status < 400:
                    raise ValueError("接口发生重定向，请直接填写最终 HTTPS 地址")
                if data is None and response.status in (404, 405):
                    raise ValueError("无法获取模型列表，请手动填写模型名")
                raise ValueError(ERRORS.get(response.status, "模型服务未成功响应"))
            raw = response.read(MAX_REPLY + 1)
            guard(cancel)
            if len(raw) > MAX_REPLY:
                raise ValueError("模型响应过大")
            try:
                reply = json.loads(raw)
                if not isinstance(reply, dict):
                    raise TypeError
                return reply
            except (ValueError, TypeError, RecursionError):
                raise ValueError("模型返回的格式无效，请重试") from None
    except (OSError, http.client.HTTPException, UnicodeError) as exc:
        guard(cancel)
        if time.monotonic() >= deadline or isinstance(exc, TimeoutError):
            raise ValueError("AI 响应超时，规则仍有效") from None
        raise ValueError("无法连接检测地址，请检查网络、证书或服务域名") from None
    finally:
        done.set()
        conn.close()


def invoke(cfg, prompt, cancel, progress=lambda _: None, probe=False):
    url = endpoint(cfg["api_url"])
    model = cfg["model"]
    if not valid_model(model):
        raise ValueError("请检查模型名称")
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "max_tokens": 48 if probe else 1024,
    }
    if urlsplit(url).hostname == "api.deepseek.com":
        body["thinking"] = {"type": "disabled"}
    key = cfg["api_key"]
    reply = request(url, key, cancel, cfg["timeout"], body, progress)
    try:
        answer = reply["choices"][0]["message"]["content"]
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 8192:
            raise ValueError
    except (KeyError, TypeError, IndexError, ValueError):
        raise ValueError("模型返回的格式无效，请重试") from None
    return answer.strip().replace(key, "***")


def preflight(cfg, cancel, progress=lambda _: None):
    url = endpoint(cfg["api_url"])
    model = cfg["model"].strip()
    key = cfg["api_key"]
    if len(key) >= 8 and (key in url or key in model):
        raise ValueError("请勿将密钥填入地址或模型名")
    progress("正在测试 HTTPS 连接")
    models = []
    if not model:
        listing = request(
            url[: -len(SUFFIX)] + "/models",
            cfg["api_key"],
            cancel,
            cfg["timeout"],
            progress=progress,
        ).get("data")
        if isinstance(listing, list):
            models = list(
                dict.fromkeys(
                    item["id"]
                    for item in listing
                    if isinstance(item, dict)
                    and valid_model(item.get("id"))
                    and cfg["api_key"] not in item["id"]
                    and not re.search(
                        r"embed|moderation|whisper|tts-|rerank|dall-e", item["id"], re.I
                    )
                )
            )[:128]
        if not models:
            raise ValueError("无法获取模型列表，请手动填写模型名")
        model = next(
            (m for m in models if m in ("deepseek-flash", "deepseek-chat")), models[0]
        )
        progress("密钥验证通过 · 正在测试模型")
    answer = invoke(
        dict(cfg, model=model),
        "Reply with only RA_OK.",
        cancel,
        (lambda _: None) if models else progress,
        True,
    )
    if answer != "RA_OK":
        raise ValueError("服务已响应，但未通过 AI 校验")
    return model, models or [model]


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
    except (ValueError, TypeError, RecursionError):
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
