"""Validate recorded refunds in customer replies with owner-scoped order evidence."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
import unicodedata

from agents.retail_refund_arrival import RefundArrival, publication_arrival_clauses


_REFUND = re.compile(r"退款|退了|退回.{0,10}(?:美元|元)|\brefund(?:s|ed)?\b", re.I)
_RECEIPT_QUERY = re.compile(
    r"到账|入账|收到(?:退款|款项)|退到|结算|渠道.{0,8}处理|退款进度|"
    r"\b(?:credited|posted|received|arrived|arrive|reach|settlement|processed|processing|refund status)\b", re.I,
)
_INQUIRY = re.compile(
    r"查|核实|核对|确认|多少|哪里|哪张|哪种|状态|[?？]|"
    r"\b(?:check|verify|confirm|look up|status|how much|where|which)\b", re.I,
)
_CURRENCY = (
    r"USD|US\s+dollars?|美元|美金|US\$|\$|(?:[CA]|HK|NZ|SG)\$|"
    r"(?:Canadian|Australian|Hong Kong|New Zealand|Singapore)\s+dollars?|dollars?|"
    r"人民币|日元|欧元|英镑|港元|元|¥|€|£|(?-i:[A-Z]{3})(?![a-zA-Z])"
)
_USD = re.compile(r"USD|US\s+dollars?|dollars?|美元|美金|US\$|\$", re.I)
_AMOUNT = re.compile(
    rf"(?:退款(?:交易)?(?:[的之]?(?:记录|金额|登记)){{0,2}}|已退款|退了(?:款)?|"
    rf"\brefund(?:ed)?(?:\s+(?:amount|record(?:ed)?|of|was|is|for|you)){{0,4}})"
    rf"\s*(?:(?:金额|为|是|计|了|已按)\s*){{0,2}}[:：]?\s*"
    rf"(?P<prefix>{_CURRENCY})?\s*(?P<amount>[+-]?\d[\d,]*(?:\.\d+)?)"
    rf"\s*(?P<suffix>{_CURRENCY})?", re.I,
)
_BARE_AMOUNT = re.compile(
    rf"^(?:(?:it\s+(?:was|is)|金额(?:为|是)?)\s*)?(?P<prefix>{_CURRENCY})?\s*"
    rf"(?P<amount>[+-]?\d[\d,]*(?:\.\d+)?)\s*(?P<suffix>{_CURRENCY})?$", re.I,
)
_ROUTE = re.compile(
    r"(?:退款(?:记录)?(?:支付)?(?:方式|渠道|去向|路径)|\brefund (?:payment )?(?:method|destination|channel)|"
    r"(?:退款|款项)(?:已|已原路)?退(?:回|到|至)|退回(?:到|至)?(?=原|信用卡|礼品卡|PayPal|Visa|Mastercard|银行卡)|"
    r"\brefund(?:ed)?\s+(?:back\s+)?to\b)\s*(?:为|是|[:：])?\s*(?P<value>.+)", re.I,
)
_METHOD_ID = re.compile(r"\b(?:credit_card|gift_card|paypal)_\d+\b", re.I)
_TAIL = re.compile(r"(?:尾号|末(?:四|4)位|ending(?:\s+in)?|last four|[•●*]{2,})\s*(\d+)", re.I)
_ORIGINAL = re.compile(r"原(?:路|支付|付款|账户|信用卡|银行卡|卡)|\boriginal\b", re.I)
_CHANNELS = {
    "credit_card": re.compile(r"信用卡|银行卡|\b(?:credit|bank) card\b", re.I),
    "paypal": re.compile(r"\bpaypal\b", re.I),
    "gift_card": re.compile(r"礼品卡|\bgift card\b", re.I),
}
_CARD_BRAND = re.compile(r"\b(?:visa|mastercard|amex|american express|discover|unionpay)\b|银联", re.I)
_UNKNOWN_ROUTE = re.compile(r"^(?:尚未|无法|未能|未知|unknown\b|unverified\b|not verified\b)", re.I)
_REPORTED_QUOTE = re.compile(
    r"(?:(?:您|你|用户)(?:说|提到|听说|报告|反馈|声称)(?:的)?|据您(?:转述|所说)|"
    r"\byou (?:said|reported|mentioned|heard))\s*[:：]?\s*(?:“[^”]*”|\"[^\"]*\")", re.I,
)
_REPORTED_PREFIX = re.compile(
    r"^(?:(?:您|你|用户)(?:说|提到|听说|报告|反馈|声称)|据您(?:转述|所说)|"
    r"\byou (?:said|reported|mentioned|heard))", re.I,
)
_CONTRAST = re.compile(r"但(?:是)?|不过|然而|\b(?:but|however)\b", re.I)
_CLAUSE = re.compile(r"\n|[。!?！？；;]|\.(?=\s|$)|，|,(?!\d{3}(?:\D|$))")
_EXTERNAL_STAGE = re.compile(
    r"(?:发卡行|银行|支付渠道|支付处理方|退款).{0,24}"
    r"(?:已处理|已经处理|处理完[成毕]|处理成功|正在处理|处理中|结算|清算|已提交退款|已发起退款)"
    r"|(?:已(?:经)?|成功)(?:提交|发起|处理|结算)(?:了)?退款"
    r"|(?:已(?:经)?|成功)完成(?:了)?(?:退款处理|退款结算|结算)"
    r"|(?:退款(?:申请)?)(?:已(?:经)?|成功)(?:提交|发起|处理|完成|进入结算)"
    r"|退款(?:已(?:经)?)?成功"
    r"|退款状态\s*[:：为]\s*(?:已完成|成功|已提交|已发起)"
    r"|\b(?:refund|issuer|bank|processor|payment provider)\b.{0,45}"
    r"\b(?:processed|processing|settled|settlement|cleared|issued|submitted|initiated|completed|paid)\b", re.I,
)
_NON_ASSERTION = re.compile(
    r"^(?:如(?:果)?|若|请|建议|政策|目前无法|无法|不能|尚未核实|"
    r"\b(?:if|please|policy|cannot|we cannot|I cannot|unable|typically)\b)"
    r"|不(?:代表|等于|意味着|能证明)|\bdoes not mean\b", re.I,
)
_UNKNOWN_STAGE = re.compile(
    r"(?:处理|结算)(?:状态|情况|进度)(?:目前|我这里)?(?:无法核实|无法确认|尚未核实|未知)"
    r"|(?:processing|processor|settlement) status (?:is )?(?:unknown|unverified|not verified)", re.I,
)
_DEFINITE_STAGE = re.compile(r"已经|已处理|处理成功|完成结算|\b(?:has|have|was|were|completed)\b", re.I)
_ESTIMATE = re.compile(r"预计|预估|估算|\bestimated\b|\bexpected\b", re.I)


def refund_inquiry(message: str) -> bool:
    return bool(_REFUND.search(message) and (_INQUIRY.search(message) or _RECEIPT_QUERY.search(message)))


def _cents(value, *, recorded: bool = False) -> int | None:
    try:
        amount = Decimal(str(value).replace(",", ""))
        rounded = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return int(rounded * 100) if recorded or amount == rounded else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _clauses(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text)
    text = _REPORTED_QUOTE.sub("", text)
    text = re.sub(r"\*{3,}(?=\s*\d{4}\b)", "••", text)
    text = re.sub(r"[*\x60]", "", text)
    return [part.strip(" -:：") for part in _CLAUSE.split(text) if part.strip()]


def _assertions(clause: str) -> str:
    # An attribution only owns its clause, and a contrast starts a new assertion.
    if _REPORTED_PREFIX.match(clause):
        parts = _CONTRAST.split(clause, maxsplit=1)
        return parts[1] if len(parts) == 2 else ""
    return clause


def _route_matches(value: str, method_id: str, method: dict, original_id: str) -> bool:
    if _UNKNOWN_ROUTE.match(value):
        return True
    ids = {match.lower() for match in _METHOD_ID.findall(value)}
    tails = set(_TAIL.findall(value))
    matched_channels = {name for name, pattern in _CHANNELS.items() if pattern.search(value)}
    brands = {brand.lower() for brand in _CARD_BRAND.findall(value)}
    original = bool(_ORIGINAL.search(value))
    brand = str(method.get("brand", "")).lower()
    if brand and re.search(rf"(?<!\w){re.escape(brand)}(?!\w)", value, re.I):
        brands.add(brand)
    return (
        bool(ids or tails or matched_channels or brands or original)
        and (not ids or ids == {method_id.lower()})
        and (not tails or tails == {str(method.get("last_four", ""))})
        and (not matched_channels or matched_channels == {method.get("source")})
        and (not brands or brands == {brand})
        and (not original or method_id == original_id)
    )


def _method_label(method: dict, english: bool) -> str:
    source = method.get("source")
    if source == "credit_card":
        label = method.get("brand") or ("credit card" if english else "信用卡")
        if method.get("brand"):
            label = f"{label} credit card" if english else f"{label} 信用卡"
        tail = str(method.get("last_four") or "")
        if re.fullmatch(r"\d{4}", tail):
            label += f" ending in {tail}" if english else f"尾号 {tail}"
        return label
    if source == "paypal":
        return "PayPal"
    if source == "gift_card":
        return "gift card" if english else "礼品卡"
    return ""


def check_refund_reply(
    text: str, *, message: str, results: dict, user_targets: set[str], reply_targets: set[str],
    english: bool, findings: list[str],
) -> str:
    """Check actual refund facts separately from estimates and return publishable text."""
    targets = user_targets or reply_targets or set(results)
    target = next(iter(targets)) if len(targets) == 1 else None
    result = results.get(target, {})
    history = result.get("order", {}).get("payment_history") or ()
    refunds = [(cents, row.get("payment_method_id") or "") for row in history
               if row.get("transaction_type") == "refund"
               if (cents := _cents(row.get("amount"), recorded=True)) is not None and cents >= 0]
    asks_about_receipt = bool(_RECEIPT_QUERY.search(message))
    inquiry = refund_inquiry(message) or (asks_about_receipt and bool(refunds or _REFUND.search(text)))
    receipt_query = inquiry and asks_about_receipt
    clauses = [_assertions(clause) for clause in _clauses(text)]
    declared = [((index, match.start()), match) for index, clause in enumerate(clauses)
                for match in _AMOUNT.finditer(clause)
                if not _ESTIMATE.search(clause[max(0, match.start() - 12):match.start()])]
    routes = [((index, match.start()), match["value"].strip()) for index, clause in enumerate(clauses)
              for match in _ROUTE.finditer(clause) if not _ESTIMATE.search(clause)
              and not _UNKNOWN_ROUTE.match(match["value"].strip())]
    if inquiry:
        declared.extend(((index, 0), match) for index, clause in enumerate(clauses)
                        if (match := _BARE_AMOUNT.fullmatch(clause)))
        routes.extend(((index, 0), clause) for index, clause in enumerate(clauses)
                      if any(pattern.fullmatch(clause) for pattern in _CHANNELS.values())
                      or _CARD_BRAND.fullmatch(clause) or _METHOD_ID.fullmatch(clause))
    methods = result.get("refund_payment_methods") or {}
    original_id = next((row.get("payment_method_id") for row in history
                        if row.get("transaction_type") == "payment"), None)
    stage_clauses = [part.strip() for clause in clauses for part in _CONTRAST.split(clause)]
    status_claim = any(_EXTERNAL_STAGE.search(clause) and not _NON_ASSERTION.search(clause)
                       and (not _UNKNOWN_STAGE.search(clause) or _DEFINITE_STAGE.search(clause))
                       for clause in stage_clauses)
    if not (inquiry or declared or (routes and refunds)
            or (status_claim and (_REFUND.search(text) or refunds))):
        return text

    issues = []
    if declared:
        amounts = {_cents(match["amount"]) for _, match in declared}
        currency_ok = all(not code or _USD.fullmatch(code) for _, match in declared
                          for code in (match["prefix"], match["suffix"]))
        if not currency_ok or not amounts <= {cents for cents, _ in refunds}:
            issues.append("unverified_refund_amount")

    # Multiple claims must associate an amount with its following method before
    # the next amount. A pair cannot borrow evidence from a different refund.
    groups = []
    if len(declared) > 1:
        declared.sort(key=lambda pair: pair[0])
        routes.sort()
        positions = sorted((pos, kind) for kind, entries in (("amount", declared), ("method", routes))
                           for pos, _ in entries)
        if [kind for _, kind in positions] == ["amount", "method"] * len(declared):
            groups = [(_cents(match["amount"]), [value]) for (_, match), (_, value) in zip(declared, routes)]
        elif len(amounts) == 1:
            groups = [(next(iter(amounts)), [value for _, value in routes])]
        else:
            issues.append("ambiguous_refund_record")
    elif declared or routes:
        amount = _cents(declared[0][1]["amount"]) if declared else None
        groups = [(amount, [value for _, value in routes])]
    for amount, labels in groups:
        allowed = [row for row in refunds if (amount is None or row[0] == amount) and all(
            _route_matches(value, row[1], methods.get(row[1], {}), original_id) for value in labels
        )]
        if not allowed and labels:
            issues.append("unverified_refund_method")
        elif len(allowed) > 1:
            issues.append("ambiguous_refund_record")
    if status_claim:
        issues.append("unverified_refund_status")
    spans = list(publication_arrival_clauses(text, refund_context=inquiry))
    if receipt_query and not any(status == RefundArrival.UNVERIFIED for _, _, status in spans):
        if declared or routes or result:
            issues.append("refund_arrival_not_explicit")
        elif not issues:
            # Keep identity and order clarification when there is no scoped order read.
            findings.append("refund_arrival_not_explicit")
            unknown = ("We cannot confirm whether the refund has actually been credited." if english
                       else "目前无法确认退款是否已实际入账。")
            return f"{text}\n\n{unknown}" if text else unknown
    if inquiry and reply_targets - targets and (declared or routes):
        issues.append("ambiguous_refund_record")
    if not issues:
        return text

    findings.extend(issues)
    lines = []
    if receipt_query or any(issue in issues for issue in ("unverified_refund_status", "refund_arrival_not_explicit")):
        lines.append("We cannot confirm whether the refund has actually been credited." if english
                     else "目前无法确认退款是否已实际入账。")
    if "unverified_refund_status" in issues:
        lines.append("The processor and settlement status are unverified." if english
                     else "目前无法核实支付渠道处理和结算状态。")
    if target and refunds:
        for cents, method_id in refunds:
            amount = f"{Decimal(cents) / 100:.2f}"
            label = _method_label(methods.get(method_id, {}), english)
            lines.append(f"Order {target}: recorded refund of {amount} USD." if english
                         else f"订单 {target}：已登记退款 {amount} 美元。")
            if label:
                lines.append(f"Refund method: {label}." if english else f"退款方式：{label}。")
    else:
        lines.append("I could not verify a refund record for the requested order." if english
                     else "目前无法核实所询问订单的退款记录。")
    return "\n".join(lines)
