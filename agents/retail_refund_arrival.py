"""Conservative deterministic rules for Chinese refund-arrival wording, not a semantic judge."""
from collections.abc import Iterator
from enum import IntEnum
import re


class RefundArrival(IntEnum):
    NONE = 0
    UNVERIFIED = 1
    REVIEW = 2
    ASSERTED = 3


_CONTRAST = r"但是|然而|不过|但"
_CLAUSE = re.compile(rf"{_CONTRAST}|(?:(?!{_CONTRAST})[^。！？!?；;，,\n.])+")
_DESTINATION = (r"(?:(?:您|你)的)?(?:原?(?:支付|付款)?账户|原卡|银行卡|卡|余额|钱包|PayPal)"
                r"(?:里|内|上)?")
_RETURN_TO = rf"(?:退(?:回(?:到|至)?|到|至)|(?:退还|转回|返还|返回)(?:到|至)?)了?{_DESTINATION}"
_ASSERTION = r"(?:已经|已|成功|确实|刚刚|早就|了)"
_NEGATED = r"(?:尚未|还没|没有|未|没)"
_UNCERTAIN = r"(?:似乎|好像|可能|应该|估计|预计|如果|假如|若)"
_MODIFIERS = rf"(?:是否|有没有|实际|都|原路|今天|刚才|目前|现在|{_UNCERTAIN}|{_NEGATED}|{_ASSERTION}){{0,4}}"
_ARRIVAL = re.compile(
    rf"(?:退款(?:款项|金额|资金)?|款项|资金|钱(?:款)?)\s*{_MODIFIERS}\s*"
    rf"(?:到[账帐]|入[账帐]|{_RETURN_TO}|(?:打到|打入|转到|转入|到)了?{_DESTINATION}|退回)(?:了|成功)?"
    rf"|{_MODIFIERS}{_RETURN_TO}(?:了|成功)?"
    rf"|{_DESTINATION}{_MODIFIERS}收到(?:了)?退款"
    r"|^\s*(?:已经|已|尚未|还没|没有|未)(?:到[账帐]|入[账帐])(?:了)?",
    re.I,
)
_UNVERIFIED_BEFORE = re.compile(
    r"\s*(?:(?:我们|我|系统|平台|目前|现在|暂时|当前|仍|还)\s*)*"
    r"(?:无法|不能|尚不能|暂不能|尚未|暂未|还未|仍未|未)(?:核实|确认|查证)\s*[:：]?\s*"
)
_UNVERIFIED_AFTER = re.compile(
    r"(?:(?:[、和与及]|以及)(?:仓库收货|邮件发送))*\s*(?:状态|情况)?\s*[:：]?\s*"
    r"(?:目前|现在|暂时)?\s*(?:(?:尚未|暂未|仍未|还未|未|无法|不能)(?:核实|确认|查证)|未知)\s*"
)
_NONCLAIM_BEFORE = re.compile(r"(?:不代表|不表示|不等于|不能证明|请核对|请查询)\s*$")
_ROUTE_BEFORE = re.compile(r"(?:将(?:会)?|申请|选择|(?:退款)?(?:路径|方式|渠道)\s*[:：为])\s*$")
_ENGLISH_ARRIVAL = re.compile(
    r"\b(?:the )?(?:refund(?:ed funds)?|money|funds)\s+(?:has |have |was |were |is |"
    r"has been |have been )?(?:already )?(?:arrived|been credited|credited|been deposited|deposited)\b",
    re.I,
)
_OPEN = re.compile(r"是否|有没有")
_UNCERTAIN_BEFORE = re.compile(rf"{_UNCERTAIN}\s*$")


def refund_arrival_clauses(text: str) -> Iterator[tuple[int, int, RefundArrival]]:
    """Yield local spans; an unrelated or later qualifier never excuses an assertion."""
    for clause in _CLAUSE.finditer(text):
        wording = re.sub(r"[*`“”]", "", clause.group())
        status = RefundArrival.NONE
        for mention in _ARRIVAL.finditer(wording):
            prefix, suffix = wording[:mention.start()], wording[mention.end():]
            phrase = mention.group()
            open_question = _OPEN.search(phrase)
            qualified_after = _UNVERIFIED_AFTER.fullmatch(suffix)
            uncertain = re.search(rf"{_NEGATED}|{_UNCERTAIN}", phrase)
            plain = not (uncertain or re.search(_ASSERTION, phrase))
            if plain and _ROUTE_BEFORE.search(prefix):
                continue
            if _UNVERIFIED_BEFORE.fullmatch(prefix) or (qualified_after and (open_question or plain)):
                status = max(status, RefundArrival.UNVERIFIED)
            elif _NONCLAIM_BEFORE.search(prefix) or re.fullmatch(r"\s*(?:吗|么)\s*", suffix):
                continue
            elif (open_question or uncertain or _UNCERTAIN_BEFORE.search(prefix)
                  or qualified_after or text[clause.end():clause.end()+1] in ("？", "?")):
                status = max(status, RefundArrival.REVIEW)
            else:
                status = RefundArrival.ASSERTED
        if status:
            yield clause.start(), clause.end(), status


def refund_arrival_status(text: str) -> RefundArrival:
    status = max((status for _, _, status in refund_arrival_clauses(text)), default=RefundArrival.NONE)
    return max(status, RefundArrival.REVIEW) if _ENGLISH_ARRIVAL.search(text) else status


_EN_RECEIPT = re.compile(
    r"\b(?:refund(?:ed funds)?|money|funds|payment|it)\s+(?:status\s*:\s*)?"
    r"(?:(?:has|have|was|were|is|had)(?:n['’]t)?\s+)?"
    r"(?:(?:not|never|already|actually|successfully|yet|been)\s+)*"
    r"(?:arrived|credited|deposited|posted|received|returned to (?:your|the|an?)|"
    r"reached (?:your|the) (?:\w+ )?account)\b"
    r"|\b(?:you|your account)\s+(?:ha(?:ve|s)\s+)?(?:not\s+)?received (?:the|your) refund\b", re.I,
)
_EN_UNKNOWN = re.compile(
    r"\b(?:cannot|can't|can’t|unable to|could not|couldn't) (?:confirm|verify|determine) (?:if|whether)"
    r"\s+(?:(?:the|your)\s+)?$",
    re.I,
)
_EN_UNKNOWN_STATUS = re.compile(
    r"\b(?:refund arrival|(?:account )?posting status|(?:account )?receipt of the refund)"
    r"\s+(?:(?:has|is)\s+)?(?:not (?:been )?verified|unverified|unknown)\b", re.I,
)
_ZH_OPEN_RECEIPT = re.compile(
    r"^(?:(?:我|我们|目前|暂时|仍)\s*)*(?:无法|不能|尚不能|暂不能)(?:确认|核实|查证)"
    r"(?:是否|有没有)(?:已经|已)?(?:实际)?(?:到账|入账)$"
    r"|^(?:退款)?(?:实际)?(?:到账|入账)(?:状态|情况)\s*[:：]?\s*(?:目前)?"
    r"(?:无法确认|无法核实|尚未核实|未知)$"
)
_ZH_LABELED_RECEIPT = re.compile(
    r"(?:退款(?:到账|入账)?状态|到账状态|入账状态)\s*[:：为]\s*"
    r"(?:已(?:经)?|尚未|未|还没|没有)?(?:实际)?(?:到账|入账)"
)


def publication_arrival_clauses(text: str, *, refund_context: bool = False) -> Iterator[tuple[int, int, RefundArrival]]:
    """Production uses bilingual clause checks. Historical evaluation keeps its original classifier."""
    yield from refund_arrival_clauses(text)
    for clause in _CLAUSE.finditer(text):
        wording = re.sub(r"[*\x60]", "", clause.group()).strip()
        if _ZH_LABELED_RECEIPT.search(wording):
            yield clause.start(), clause.end(), RefundArrival.ASSERTED
        if refund_context or "退款" in wording:
            if _ZH_OPEN_RECEIPT.fullmatch(wording):
                yield clause.start(), clause.end(), RefundArrival.UNVERIFIED
    if not refund_context and not re.search(r"\brefund(?:s|ed)?\b", text, re.I):
        return
    for clause in _CLAUSE.finditer(text):
        wording = re.sub(r"[*`“”]", "", clause.group())
        status = RefundArrival.UNVERIFIED if _EN_UNKNOWN_STATUS.search(wording) else RefundArrival.NONE
        for mention in _EN_RECEIPT.finditer(wording):
            prefix = wording[:mention.start()]
            if _EN_UNKNOWN.search(prefix):
                status = max(status, RefundArrival.UNVERIFIED)
            elif not re.search(r"\b(?:if|does not mean|you (?:said|reported))\b", prefix, re.I):
                status = RefundArrival.ASSERTED
        if status:
            yield clause.start(), clause.end(), status
