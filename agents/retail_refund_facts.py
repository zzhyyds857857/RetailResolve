"""Project recorded refund facts and render them without using the model draft."""
from __future__ import annotations

from mcp_tools import retail_market as market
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
_REPEAT_CANCEL = re.compile(
    r"(?:刚才的?)?取消(?:申请)?(?:还)?(?:要|需要)再(?:执行|提交)一次吗"
    r"|(?:是否)?(?:还)?需要(?:重新|再次)提交取消(?:申请)?(?:吗)?"
)
_BUSINESS_STATUS = re.compile(
    r"(?:请)?(?:查|查询|核实)?(?:一下)?(?:退货申请状态|申请状态|最终状态)"
    r"(?:如何|怎么样了?)?"
    r"|(?:订单|刚才)(?:现在)?取消(?:成功)?了吗"
)
_RECEIPT_QUERY = re.compile(
    r"(?:请)?(?:查|查询|核实)?(?:一下)?"
    r"(?:(?:钱|退款)(?:已经|已)?(?:到账|入账)了吗|退款(?:情况|进度|状态))"
)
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
_SHORT_REFUND = re.compile(
    rf"(?:(?:订单\s*)?{_ORDER.pattern}\s*)?"
    r"(?:(?:(?:刚才)?[这那]笔)?退款(?:呢|怎么样了|退到哪里了)|钱退回来了吗)[?。.!]*", re.I,
)
_NEW_TARGET = re.compile(r"另(?:一|外)|其他订单|\b(?:another|different|other) order\b", re.I)
_PARTS = re.compile(r"[。！？!?；;，,\n]|\s+\band\b\s+|另外|同时|顺便|并且", re.I)
_CONTACT = re.compile(r"(?:我的邮箱(?:是|为)?|(?:my )?email(?: is)?\s*:?\s*)?[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}[。.!]?", re.I)
_BRAND = re.compile(r"[\w][\w -]{0,31}", re.UNICODE)
_CENTS = Decimal("0.01")
_CLAIM_PARTS = re.compile(r"[。;!\n]|(?<!\d)[,.]|[,.](?!\d)")
_CLAIM_SCOPE = re.compile(
    r"部分|其中|其余|剩余|剩下|余款|首笔|差价|运费|手续费|税费|分笔|分期|每件|另[一笔]|欧元|英镑|人民币|加元|澳元|日元|[$€£¥]"
    r"|\b(?:partial|portion|the rest|remainder|remaining balance|installments?|shipping|fees?|tax|items?|EUR|GBP|CAD|AUD|JPY|CNY|RMB)\b",
    re.I,
)
_AMOUNT_CLAIM = re.compile(
    r"(?:(?:我(?:听说|以为|看到)|据说)?\s*(?:退了|退款(?:金额)?(?:是|为|了)?)"
    r"|(?:I (?:heard|was told|thought|saw)(?: that)?\s+)?"
    r"(?:(?:the )?refund(?: amount)? (?:was|is)|I was refunded))\s*"
    r"(?:(?P<prefix>USD)\s+)?"
    r"(?P<amount>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,12})(?:\.[0-9]{1,2})?)"
    r"(?:\s*(?P<suffix>USD|美元))?"
    r"(?:\s*(?:并(?:已|且已)?(?:实际)?(?:到账|入账)|and (?:has )?(?:already )?(?:been credited|arrived|posted)))?",
    re.I,
)


def order_ids(text: str) -> set[str]:
    return {"#" + match.group().lstrip("#").upper()
            for match in _ORDER.finditer(unicodedata.normalize("NFKC", text))}


@dataclass(frozen=True)
class RefundQuery:
    targets: frozenset[str]
    follow_up: bool
    include_order_status: bool = False
    claimed_cents: int | None = None
    repeat_cancel: bool = False
    status_only: bool = False


def _claimed_refund_cents(text: str, targets: set[str]) -> int | None:
    if len(targets) > 1 or _NEW_TARGET.search(text):
        return None
    text = _ORDER.sub(" ", _CONTACT.sub(" ", text))
    if market.CN:
        if re.search(r"美元|美金|\$|USD|日元|欧元|加元|澳元", text, re.I):
            return None
        # Keep an explicit unit for the one-unit check below. Never infer currency from a bare number.
        unit = r"(?:人民币|CNY|RMB|[¥￥])(?=\s*\d)|(?<=\d)\s*(?:人民币|CNY|RMB|元)"
        if len(re.findall(unit, text, re.I)) != 1:
            return None
        text = re.sub(unit, "", text, flags=re.I)
    if _CLAIM_SCOPE.search(text) or _ESTIMATE.search(text):
        return None
    numeric_parts = [part.strip() for part in _CLAIM_PARTS.split(text) if re.search(r"\d", part)]
    if len(numeric_parts) != 1:
        return None
    match = _AMOUNT_CLAIM.fullmatch(numeric_parts[0])
    if not match or (not market.CN and bool(match["prefix"]) == bool(match["suffix"])):
        return None
    return _recorded_cents(match["amount"].replace(",", ""), exact=True)


def refund_query(message: str, *, previous: dict, has_pending: bool = False) -> RefundQuery | None:
    """Recognize supported lookup requests from customer text and server context only."""
    text = unicodedata.normalize("NFKC", message).strip()
    if re.fullmatch(r"退款金额(?:应该|应当|应)是\s*\d+(?:\.\d+)?\s*(?:美元|元|USD)?[。!]*", text, re.I):
        return None
    # Only inherit an implicit target when every clause is a read-only question.
    # The service still resolves ownership, competing goals and pending actions.
    clauses = [part.strip() for part in re.split(r"[,。?!;和]+", text) if part.strip()]
    if clauses and all(_REPEAT_CANCEL.fullmatch(part) or _BUSINESS_STATUS.fullmatch(part)
                       or _RECEIPT_QUERY.fullmatch(part) for part in clauses):
        repeat = any(_REPEAT_CANCEL.fullmatch(part) for part in clauses)
        status = repeat or any(_BUSINESS_STATUS.fullmatch(part) for part in clauses)
        receipt = any(_RECEIPT_QUERY.fullmatch(part) for part in clauses)
        return RefundQuery(frozenset(), follow_up=True, include_order_status=status,
                           repeat_cancel=repeat, status_only=not receipt)
    if _SHORT_REFUND.fullmatch(text):
        ids = order_ids(text)
        return RefundQuery(frozenset(ids), follow_up=not ids)
    if _COLLOQUIAL_REFUND_RECEIPT.fullmatch(text):
        return RefundQuery(frozenset(), follow_up=True)
    # Free-form clauses can include unrelated work. A focus can establish that
    # this is an inquiry, but only an explicit reference or a prior refund
    # exchange can carry it across those clauses.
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
        if previous.get("refund_query_pending") and (ids or _CONTACT.search(text)) and all(
            _CONTACT.fullmatch(part.strip()) or re.fullmatch(
                rf"(?:(?:订单(?:号)?|order(?:\s+id)?)\s*[:：是为]?\s*)?{_ORDER.pattern}[.!。]?",
                part.strip(), re.I,
            ) for part in parts if part.strip()
        ):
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
    return RefundQuery(
        frozenset(targets), follows, bool(_ORDER_STATUS_LOOKUP.search(text)), _claimed_refund_cents(text, ids),
    )


def _recorded_cents(value: object, *, exact: bool = False) -> int | None:
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            return None
        rounded = amount.quantize(_CENTS, rounding=ROUND_HALF_UP)
        return None if exact and rounded != amount else int(rounded * 100)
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
    if market.CN and (result["order"].get("currency") != "CNY" or not isinstance(history, list)
                      or any(not isinstance(row, dict) or row.get("currency") != "CNY" for row in history)):
        return None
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


def _full_refund_cents(order: dict, fact: RefundFact) -> int | None:
    # The order and both payment entries must use the same market. A single matching charge and cancellation refund
    # establishes the full-order scope without aggregating separate transactions.
    history = order["payment_history"]
    if order.get("status") != "cancelled" or order.get("currency", "USD") != market.CURRENCY or len(history) != 2:
        return None
    payment, refund = history
    if (payment.get("transaction_type"), refund.get("transaction_type")) != ("payment", "refund"):
        return None
    method = payment.get("payment_method_id")
    if not isinstance(method, str) or not method or method != refund.get("payment_method_id"):
        return None
    if any(row.get("currency", "USD") != market.CURRENCY for row in history):
        return None
    if fact.cents and all(_recorded_cents(row.get("amount"), exact=True) == fact.cents for row in history):
        return fact.cents
    return None


def render_refund(
    *, bound: bool, target: str | None, result: dict | None, english: bool, include_order_status: bool = False,
    claimed_cents: int | None = None, repeat_cancel: bool = False, status_only: bool = False,
) -> RefundPublication:
    if not bound or not target:
        details = []
        if not bound:
            details.append(
                "Please provide your own email, or full name and ZIP code, to verify your identity before checking a refund."
                if english else "请提供本人邮箱，或姓名和邮编。核对身份后可以帮您查询退款。"
            )
        if not target:
            details.append("Which order's refund would you like me to check? Please provide the order ID."
                           if english else "请提供需要核实退款的订单号。")
        return RefundPublication(" ".join(details) if english else "".join(details), needs_details=True)
    if not result:
        return RefundPublication(
            "I could not verify that order under your account. Please check the order ID."
            if english else "目前无法核实该订单。请核对订单号。", needs_details=True,
        )
    status = result["order"].get("status")
    label = _ORDER_STATUS_LABELS.get(status)
    summary = ""
    if include_order_status and label:
        summary = f"Order {target} status: {status}." if english else f"订单 {target} 状态：{label}。"
        if repeat_cancel and status == "cancelled":
            summary += " No need to cancel again." if english else "无需再次提交取消申请。"
    if status_only:
        return RefundPublication(summary or "暂时无法核实订单状态。", target)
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
        full_cents = (_full_refund_cents(result["order"], facts[0])
                      if claimed_cents is not None and len(facts) == 1 else None)
        for index, fact in enumerate(facts, 1):
            amount = f"{Decimal(fact.cents) / 100:.2f} {market.CURRENCY}" if fact.cents is not None else (
                "amount unverified" if english else "金额无法核实")
            if full_cents is not None and claimed_cents is not None and full_cents != claimed_cents:
                claimed = f"{Decimal(claimed_cents) / 100:.2f}"
                amount = (f"Local refund amount: {amount}, which differs from the {claimed} {market.CURRENCY} you reported"
                          if english else f"本地退款登记金额为 {amount}，并非 {claimed} {market.CURRENCY if market.CN else '美元'}")
            channel = _method_label(fact, english)
            details.append(f"{index}. {amount}. Refund method: {channel}."
                           if english else f"{index}. {amount}。退款方式：{channel}。")
        details.append("Payment channel processing and settlement are unverified."
                       if english else "支付渠道处理及结算状态尚未核实。")
    if summary:
        details.insert(0, summary)
    return RefundPublication("\n".join([unknown, *details]), target)
