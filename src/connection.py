"""Policy and clocks for independent SSH interruptions."""

from dataclasses import dataclass
import time

from i18n import tr


def number(settings, key, default, high):
    try:
        return min(high, max(1, int(settings.value(key, default))))
    except (TypeError, ValueError, OverflowError):
        return default


@dataclass(frozen=True)
class RetryPolicy:
    enabled: bool = True
    seconds: int = 30
    recovery: bool = True
    attempts: int = 5

    @classmethod
    def load(cls, prefs):
        return cls(
            prefs.value("ssh/alerts", True, type=bool),
            number(prefs, "ssh/seconds", 30, 3600),
            prefs.value("ssh/recovery", True, type=bool),
            number(prefs, "ssh/attempts", 5, 100),
        )

    @staticmethod
    def delay(attempt):
        return 3 << min(4, attempt)


@dataclass
class Outage:
    start: float | None = None
    stamp: str = ""
    notified: bool = False

    def begin(self):
        if self.start is None:
            self.start = time.monotonic()
            self.stamp = time.strftime("%H:%M:%S")

    def clear(self):
        self.start = None
        self.stamp = ""
        self.notified = False

    def duration(self):
        return int(time.monotonic() - self.start) if self.start is not None else 0

    def reminder(self, policy):
        if (
            self.start is None
            or self.notified
            or not policy.enabled
            or self.duration() < policy.seconds
        ):
            return None
        self.notified = True
        return tr("自 {0} 起已中断 {1} 秒，正在自动重连。").format(
            self.stamp, self.duration()
        )
