"""Local, synthetic onboarding data. Never passed to the experiment archive."""

from i18n import tr

from .model import Breakdown, Column, Data, Group, Report, Summary


def example():
    rows = [
        (0, 4, 10, 22, 0.12, 7.2, 68, 3, 1, 42, 30),
        (3, 18, 25, 40, 0.37, 5.5, 39, 14, 4, 63, 22),
        (5, 24, 38, 44, 0.51, 4.8, 32, 15, 9, 71, 16),
        (7, 21, 46, 35, 0.44, 5.6, 40, 13, 8, 58, 10),
    ]
    fields = [
        "task/success",
        "task/reach",
        "task/order",
        "task/reward",
        "task/steps",
        "task/repeat",
        "buy/now",
        "buy/later",
        "buy/ready",
        "buy/early",
    ]
    lines = {k: {r[0]: r[i + 1] for r in rows} for i, k in enumerate(fields)}
    lines["task/total"] = {r[0]: 100 for r in rows}
    units = {k: "%" for k in ("task/repeat", "buy/ready", "buy/early")}
    d = Data(tr("购物任务"), "demo", tr("固定验证集"), tr("示例数据"), lines, units)
    d.labels = {0: tr("基线"), 5: tr("最佳验证")}
    cols = [
        Column("task/success", tr("成功任务"), "task/total", "pair"),
        Column("task/reach", tr("优质到达"), "task/total", "pair"),
        Column("task/order", tr("实际下单"), "task/total", "pair"),
        Column("task/reward", tr("平均回报")),
        Column("task/steps", tr("平均步数")),
        Column("task/repeat", tr("重复或循环")),
    ]
    buy = [
        Column("buy/now", tr("立即买对")),
        Column("buy/later", tr("稍后买对")),
        Column("task/success", tr("到达后买对"), "task/reach", "both"),
        Column("task/success", tr("购买后满分"), "task/order", "both"),
        Column("buy/ready", tr("可满分时下单概率")),
        Column("buy/early", tr("未满足时下单概率")),
    ]
    paths = [
        Breakdown("task/total", mid, "task/success", tr(title))
        for mid, title in [("task/reach", "优质到达"), ("task/order", "实际下单")]
    ]
    return d, Report(
        [Group(tr("任务表现"), cols), Group(tr("购买决策"), buy)],
        Summary([cols[3], cols[4], cols[5]], paths),
    )
