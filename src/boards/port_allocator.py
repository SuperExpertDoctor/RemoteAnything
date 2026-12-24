"""Select automatic ports by attempting a real bind. Manual choices are strict."""

from dataclasses import replace
import time
from session import background


def bind(factory, transport, cfg):
    if cfg.local:
        return factory(transport, cfg)
    for p in dict.fromkeys(
        [cfg.last_local, *range(16006, 16134), 0]
        if cfg.last_local
        else [*range(16006, 16134), 0]
    ):
        if p and p in cfg.reserved_local:
            continue
        try:
            return factory(transport, replace(cfg, local=p))
        except ValueError:
            if not p:
                raise


def switch(task, tunnel, cfg, factory):
    """Probe an independent tunnel before retiring the old mapping."""
    current = task.cfg
    remote = cfg.remote or current.remote
    local = cfg.local or current.local
    target = replace(cfg, local=local, remote=remote)
    if (local, remote) == (current.local, current.remote):
        task.cfg = target
        return tunnel
    trial = bind(
        factory,
        task.transport,
        replace(target, local=local if local != current.local else 0),
    )
    background(trial.serve_forever, 0.1)
    keep = False
    try:
        for _ in range(4):
            if task.stop.is_set():
                raise RuntimeError("任务已停止")
            if trial.ready():
                break
            time.sleep(0.15)
        else:
            raise RuntimeError("新端口未检测到就绪的 TensorBoard")
        if local == current.local:
            tunnel.remote = remote
        else:
            tunnel.shutdown()
            tunnel.server_close()
            tunnel = trial
            keep = True
        task.cfg = target
        return tunnel
    finally:
        if not keep:
            trial.shutdown()
            trial.server_close()
