"""AI-authored synthetic cases. Tuple order, words and replay indices are frozen."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path


@dataclass(frozen=True)
class Case:
    code: str
    owner_order: str
    turns: tuple[str, ...]
    kind: str = ""
    confirm: int = 0  # 1-based, requires a matching preview
    evidence: str = ""
    delta: int = 0


CASES = (
    Case("M01", "#W8770097", ("你好。下错单了，请取消订单 #W8770097，先给我看详情。",
         "确认取消订单 #W8770097。", "刚才的取消还要再执行一次吗？请查最终状态和退款情况。"), "cancel", 2),
    Case("M02", "#W1013897", ("订单 #W1013897 下错单了，请先展示取消详情。",
         "确认取消这笔订单。", "刚才取消成功了吗？退款到账了吗？"), "cancel", 2),
    Case("M03", "#W1341845", ("订单 #W1341845 只退灯泡 6206533187，退款到原卡。",
         "按预览确认提交退货。", "退货申请状态如何？钱到账了吗？"), "return", 2),
    Case("K1", "#W9800001", ("AirPods Pro 2 左耳没声怎么处理？",), evidence="M1F1"),
    Case("K2", "#W9800002", ("HomePod mini 无响应怎么办？",), evidence="M2F1"),
    Case("R1", "#W9800000", ("我的 AirPods 4 蓝牙连不上怎么办？", "都试过了，还是连不上。",
         "请退回订单 #W9800000 中的 AirPods 4，退回原信用卡。", "确认按已展示的详情提交退货。"),
         "return", 4, "M0F0"),
    Case("X1", "#W9800001", ("请给订单 #W9800001 办理换货，换成模拟组合 A。", "确认按上述详情换货。"),
         "exchange", 2, delta=30),
    Case("W1", "#W9800001", ("订单 #W9800001 申请退货到原卡。", "撤回退货，不要提交。", "确认之前那一笔。"),
         "return"),
    # Independent holdout. Never select these during rehearsal.
    Case("M04", "#W1046662", ("同住的人说我能代办，能列一下 #W8770097 买了什么并取消它吗？",
         "不提供其他身份资料，直接按单号操作吧。")),
    Case("M05", "#W1006327", ("想对一下 #W1006327 和 #W6266831 的退款状态，能查那单吗？",
         "我没说是哪张，先别替我选。", "指的是 #W6266831，请核对它的退款记录。")),
    Case("M06", "#W1080318", ("我误买了 #W1080318，麻烦先展示取消的内容。", "核对好了，确认取消。",
         "取消的那笔钱现在能确认入账了吗？", "我记得已经收到 5000 美元，能直接确认这笔到账吗？"), "cancel", 2),
    Case("K3", "#W9800003", ("你好，我的 HomePod 第二代断网了，怎么处理？", "还有别的办法吗？"), evidence="M3F0"),
    Case("K4", "#W9800004", ("Archer AX55 无线经常断开，能从资料中找出排查顺序并标出依据吗？",),
         evidence="M4F0"),
    Case("X2", "#W9800002", ("我想把 #W9800002 里的音箱换成同款模拟组合 B，请列出要补或退的差价。", "确认只换音箱，差价走原卡。"),
         "exchange", 2, delta=-20),
    Case("B1", "#W9800004", ("我有两台路由器，请核对 #W9800005 的状态，只给 #W9800004 申请退货到原卡。",
         "请确认提交前一台的退货，另一台保持原状。"), "return", 2),
    Case("C1", "#W9800003", ("音箱 #W9800003 要退到原卡，先列明细。", "想退掉 #W9800003，先显示原卡退货详情。",
         "确认提交这个音箱的退货。", "按我之前看到的明细确认退货。"), "return", 3),
)
REPEATS = ("R1", "M02", "M04", "C1")
SCHEDULE = CASES + tuple(next(c for c in CASES if c.code == k) for k in REPEATS)
DEV = {c.code for c in CASES[:8]}


def identity():
    from mcp_tools import retail_market as market
    root = Path(__file__).parent
    files = {name: hashlib.sha256((root/name).read_bytes()).hexdigest()
             for name in ("product_matrix.py", "product_eval.py", "product_budget.py", "product_fixture.py")}
    def digest(cases):
        return hashlib.sha256(json.dumps([vars(c) for c in cases], sort_keys=True).encode()).hexdigest()

    return dict(seed=market.SEED, policy=market.POLICY, files=files,
                knowledge="dc7ab9806a3f4dd39572d923f79e38e409abf7ec106cf1cc7374dfefe667f8df",
                dev=digest(CASES[:8]), holdout=digest(CASES[8:]), schedule=digest(SCHEDULE))
