"""Project recorded refund facts and render them without using the model draft."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
import unicodedata


_ORDER = re.compile(r"(?<![A-Za-z0-9])#?W\d+(?![A-Za-z0-9])", re.I)
_REFUND = re.compile(r"退款|\brefund(?:s|ed)?\b", re.I)
_RECEIPT = re.compile(
    r"到账|入账|结算|退款进度|收到退款|退到|"
    r"\b(?:credited|posted|received|arrived|arrive|settled|settlement|processed|processing|refund status)\b", re.I,
)
_LOOKUP = re.compile(
    r"查|核实|核对|确认|多少|哪张|哪种|哪里|状态|进度|退款记录|退款金额|"
    r"\b(?:check|verify|confirm|look up|status|how much|where|which|refund (?:amount|record|method))\b", re.I,
)
_POLICY = re.compile(
    r"政策|通常|一般|流程|规则|资格|如何申请|怎么申请|"
    r"\b(?:policy|usually|typically|eligible|how (?:do|can) I (?:get|request|apply for))\b", re.I,
)
_ESTIMATE = re.compile(
    r"预计|预估|估计|预览|能退多少|取消前|退货前|如果|假如|"
    r"\b(?:estimate(?:d)?|preview|if|would)\b", re.I,
)
_RECORDED_LOOKUP = re.compile(r"已登记|已记录|退款记录|已到账|实际到账|\brecord(?:ed|s)?\b", re.I)
_ORDER_STATUS_LOOKUP = re.compile(
    r"(?:订单|#W\d+).{0,20}(?:最终状态|当前状态|订单状态|的状态|是否已取消)"
    r"|订单状态|\border status\b"
    r"|(?<!refund )(?<!posting )(?<!payment )(?<!settlement )\bstatus (?:of|for) (?:the |my )?order\b"
    r"|\border\b.{0,25}\b(?:final|current) status\b", re.I,
)
_ORDER_STATUS_LABELS = {
    "pending": "待处理", "pending (item modified)": "待处理（商品已修改）",
    "processed": "订单已处理", "cancelled": "已取消", "delivered": "已送达",
    "shipped": "已发货", "return requested": "已申请退货", "exchange requested": "已申请换货",
}
_WRITE_REQUEST = re.compile(
    r"(?:请|帮我|我要)(?:先)?(?:取消|撤回|办理退货|提交|修改|换货)|"
    r"\b(?:please|can you|I want to)\s+(?:cancel|return|exchange|withdraw|change|submit)\b", re.I,
)
_REFERENCE = re.compile(r"那(?:笔|个|张|一笔)?订单|那(?:单|笔)|这(?:单|笔|个订单)|刚才|上一(?:单|笔)|"
                        r"\b(?:that|this|the same|previous) (?:order|refund|one)\b", re.I)
_SHORT_FOLLOWUP = re.compile(r"(?:刚才的?)?(?:那(?:笔订单|笔|单)|这(?:笔订单|笔|单))(?:呢|怎么样)?[？?。!]*"
                             r"|(?:and )?(?:that|the same|this) (?:order|refund|one)[?.!]*", re.I)
_COLLOQUIAL_REFUND_RECEIPT = re.compile(r"(?:那笔退款到了吗|我的钱退回来了吗)[?。.!]*")
_NEW_TARGET = re.compile(r"另(?:一|外)|其他订单|\b(?:another|different|other) order\b", re.I)
_PARTS = re.compile(r"[。！？!?；;，,\n]|\s+\band\b\s+|另外|同时|顺便|并且", re.I)
_CONTACT = re.compile(r"(?:我的邮箱(?:是|为)?|(?:my )?email(?: is)?\s*:?\s*)?[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}[。.!]?", re.I)
_BRAND = re.compile(r"[\w][\w -]{0,31}", re.UNICODE)
_CENTS = Decimal("0.01")


def order_ids(text: str) -> set[str]:
    return {"#" + match.group().lstrip("#").upper()
            for match in _ORDER.finditer(unicodedata.normalize("NFKC", text))}


@dataclass(frozen=True)
class RefundQuery:
    targets: frozenset[str]
    follow_up: bool
    include_order_status: bool = False


def refund_query(message: str, *, previous: dict, has_pending: bool = False) -> RefundQuery | None:
    """Recognize supported lookup requests from customer text and server context only."""
    text = unicodedata.normalize("NFKC", message).strip()
    if _COLLOQUIAL_REFUND_RECEIPT.fullmatch(text):
        return RefundQuery(frozenset(), follow_up=True)
    prior = bool(previous.get("refund_query_pending") or previous.get("refund_focus"))
    parts = _PARTS.split(text)
    inquiries = [part for part in parts if (
        (_REFUND.search(part) and (_LOOKUP.search(part) or _RECEIPT.search(part)))
        or (_RECEIPT.search(part) and (prior or _REFERENCE.search(part) or order_ids(part)))
    ) and not (_POLICY.search(part) and not _RECORDED_LOOKUP.search(part))
        and not (_ESTIMATE.search(part) and not _RECORDED_LOOKUP.search(part))
        and not (_WRITE_REQUEST.search(part) and not _RECORDED_LOOKUP.search(part))]

    ids = order_ids(text)
    if not inquiries:
        # A short answer to the service's immediately preceding identity/order question.
        order_answer = bool(_ORDER.fullmatch(text) or re.fullmatch(
            rf"(?:订单(?:号)?|order(?:\s+id)?)\s*[:：是为]?\s*{_ORDER.pattern}[.!。]?", text, re.I))
        if previous.get("refund_query_pending") and (order_answer or _CONTACT.fullmatch(text)):
            return RefundQuery(frozenset(ids), not ids)
        if previous.get("refund_query_order") and _SHORT_FOLLOWUP.fullmatch(text):
            return RefundQuery(frozenset(), True)
        return None
    if not any(_RECORDED_LOOKUP.search(part) or _RECEIPT.search(part) for part in inquiries):
        if has_pending or (_ESTIMATE.search(text) and len(ids) < 2):
            return None
        # When the same order is being cancelled/returned, an unqualified amount
        # question describes a prospective estimate. An independently scoped lookup remains active.
        inquiry_ids = set().union(*(order_ids(part) for part in inquiries))
        if _WRITE_REQUEST.search(text) and len(ids) < 2 and inquiry_ids == ids:
            return None

    # A list of order IDs in one lookup stays ambiguous even when a comma or
    # conjunction split the last ID from the query words. Narrow the set only
    # when the customer also made an independent business request.
    scoped_targets = set().union(*(order_ids(part) for part in inquiries))
    write_targets = set().union(*(order_ids(part) for part in parts
                                 if part not in inquiries and _WRITE_REQUEST.search(part)))
    targets = ids - (write_targets - scoped_targets)
    follows = not _NEW_TARGET.search(text) and (
        bool(previous.get("refund_query_pending")) or bool(_REFERENCE.search(text))
        or bool(previous.get("refund_query_order") and _RECEIPT.search(text))
    )
    return RefundQuery(frozenset(targets), follows, bool(_ORDER_STATUS_LOOKUP.search(text)))


def _recorded_cents(value: object) -> int | None:
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            return None
        return int(amount.quantize(_CENTS, rounding=ROUND_HALF_UP) * 100)
    except (InvalidOperation, ValueError, OverflowError):
        return None


@dataclass(frozen=True)
class RefundFact:
    # One element per stored refund row. Equal elements still represent separate rows.
    cents: int | None
    source: str = ""
    brand: str = ""
    last_four: str = ""


def refund_facts(result: dict) -> tuple[RefundFact, ...] | None:
    history = result["order"].get("payment_history")
    if not isinstance(history, list) or any(not isinstance(row, dict) for row in history):
        return None
    methods = result.get("refund_payment_methods") or {}
    facts = []
    for row in history:
        if row.get("transaction_type") != "refund":
            continue
        method_id = row.get("payment_method_id")
        method = methods.get(method_id, {}) if isinstance(method_id, str) and isinstance(methods, dict) else {}
        method = method if isinstance(method, dict) else {}
        source = method.get("source")
        source = source if source in ("credit_card", "gift_card", "paypal") else ""
        brand = method.get("brand")
        last_four = method.get("last_four")
        facts.append(RefundFact(
            _recorded_cents(row.get("amount")), source,
            brand if source == "credit_card" and isinstance(brand, str) and _BRAND.fullmatch(brand) else "",
            last_four if source == "credit_card" and isinstance(last_four, str)
            and re.fullmatch(r"[0-9]{4}", last_four) else "",
        ))
    return tuple(facts)


def _method_label(fact: RefundFact, english: bool) -> str:
    if fact.source == "credit_card":
        label = "credit card" if english else "信用卡"
        if fact.brand:
            label = f"{fact.brand} {label}"
        if fact.last_four:
            label += f" ending in {fact.last_four}" if english else f"尾号 {fact.last_four}"
        return label
    if fact.source == "paypal":
        return "PayPal"
    if fact.source == "gift_card":
        return "gift card" if english else "礼品卡"
    return "unverified" if english else "无法核实"


@dataclass(frozen=True)
class RefundPublication:
    text: str
    order_id: str | None = None
    needs_details: bool = False


def render_refund(
    *, bound: bool, target: str | None, result: dict | None, english: bool, include_order_status: bool = False,
) -> RefundPublication:
    if not bound:
        return RefundPublication(
            "Please provide your own email, or full name and ZIP code, to verify your identity before checking a refund."
            if english else "请提供本人邮箱，或姓名和邮编。核对身份后可以帮您查询退款。",
            needs_details=True,
        )
    if not target:
        return RefundPublication(
            "Which order's refund would you like me to check? Please provide the order ID."
            if english else "请提供需要核实退款的订单号。", needs_details=True,
        )
    if not result:
        return RefundPublication(
            "I could not verify that order under your account. Please check the order ID."
            if english else "目前无法核实该订单。请核对订单号。", needs_details=True,
        )
    facts = refund_facts(result)
    unknown = ("We cannot confirm whether the refund has actually been credited."
               if english else "目前无法确认退款是否已实际入账。")
    if facts is None:
        details = [f"Order {target}: the local refund record could not be verified."
                   if english else f"订单 {target} 的本地退款记录暂无法核实。"]
    elif not facts:
        details = [f"No local refund record was found for order {target}."
                   if english else f"订单 {target} 已核实，未查到本地退款登记记录。"]
    else:
        details = [f"Order {target} has {len(facts)} local refund record(s)."
                   if english else f"订单 {target} 有 {len(facts)} 笔本地退款登记。"]
        for index, fact in enumerate(facts, 1):
            amount = f"{Decimal(fact.cents) / 100:.2f} USD" if fact.cents is not None else (
                "amount unverified" if english else "金额无法核实")
            channel = _method_label(fact, english)
            details.append(f"{index}. {amount}. Refund method: {channel}."
                           if english else f"{index}. {amount}。退款方式：{channel}。")
        details.append("Payment channel processing and settlement are unverified."
                       if english else "支付渠道处理及结算状态尚未核实。")
    status = result["order"].get("status")
    if include_order_status and isinstance(status, str) and status in _ORDER_STATUS_LABELS:
        details.insert(0, f"Order {target} status: {status}." if english
                       else f"订单 {target} 状态：{_ORDER_STATUS_LABELS[status]}。")
    return RefundPublication("\n".join([unknown, *details]), target)
