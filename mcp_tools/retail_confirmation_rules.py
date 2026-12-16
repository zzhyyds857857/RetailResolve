"""零售业务确认、定向撤回与交接身份摘要的纯规则判定（无数据库依赖）。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from mcp_tools.retail_store_helpers import _to_cents, normalize_order_id

_ORDER_ID_RE = re.compile(r"#?w\d{7}", re.IGNORECASE)
_QUESTION_WORDS = (
    "?",
    "？",
    "吗",
    "是否",
    "能否",
    "能不能",
    "可不可以",
    "怎么",
    "为什么",
    "什么",
    "多少",
    "多久",
    "几天",
    "什么时候",
    "如果",
    "要是",
    "假如",
    "的话",
    "但是",
    "不过",
    "或者",
    "还是",
    "改",
    "换",
    "加退",
    "多退",
    "少退",
    "另一",
    "其他",
    "别的",
)
_NEGATIVE_WORDS = (
    "先别",
    "不要",
    "不用",
    "不确认",
    "不提交",
    "别退",
    "别提交",
    "先不",
    "暂不",
    "暂时不",
    "取消",
    "不了",
    "我再想想",
    "再想想",
    "再考虑",
    "等等",
    "等一下",
    "等会",
    "稍等",
    "not ",
    "no ",
    "cancel",
    "wait",
)
_STRONG_CONFIRMATIONS = (
    "确认",
    "提交",
    "同意",
    "就按",
    "按这个",
    "按这些",
    "按上述",
    "没问题",
    "可以提交",
)
_WEAK_CONFIRMATIONS = {
    "是的",
    "对",
    "对的",
    "好的",
    "好",
    "可以",
    "行",
    "嗯",
    "嗯嗯",
}
_ALL_SCOPE_WORDS = (
    "都",
    "两单",
    "两笔",
    "两个订单",
    "全部",
    "一起",
    "这两单",
    "这两笔",
    "均",
)

# 英文确认按整句判断；否定、疑问、条件、改口和引用优先于肯定词。
_EN_NEGATIVE_RE = re.compile(
    r"\b(?:no|nope|nah|not|don't|dont|do not|doesn't|cancel|wait|hold|stop|"
    r"later|never|refuse|decline|instead|rather)\b"
)
_EN_QUESTION_RE = re.compile(
    r"\b(?:if|whether|unless|assuming|provided|can you|could you|would you|"
    r"will you|are you|is it|does it|do you|why|how|what|when|where|which|"
    r"who|should i|shall i|maybe|perhaps|not sure|unsure|question)\b|[?]"
)
_EN_CHANGE_RE = re.compile(
    r"\b(?:change|changed|switch|swap|different|another|other|add|remove|"
    r"extra|additional|more|less|also|too|as well|first|before|after|then|"
    r"actually|but|however|though)\b"
)
_EN_QUOTE_RE = re.compile(
    r'["“”]|\byou said\b|\byour message\b|\bit says\b|\bthe instruction\b|'
    r"\bthe prompt\b|\b(?:he|she|they|someone|somebody|friend|colleague|"
    r"partner|spouse|manager)\s+said\b|\baccording to\b|"
    r"\b(?:i|we)\s+(?:was|were)\s+told\b"
)
_EN_POSITIVE_RE = re.compile(
    r"\b(?:yes|yeah|yep|yup|sure|okay|ok|confirm|confirmed|approve|approved|"
    r"proceed|submit|go ahead|go for it|sounds good|that works|please do|"
    r"do it|correct|absolutely|definitely|handle|process)\b"
)
_EN_WEAK_CONFIRMATIONS = {
    "yes",
    "yeah",
    "yep",
    "yup",
    "sure",
    "ok",
    "okay",
    "correct",
    "confirmed",
    "soundsgood",
    "thatworks",
    "goahead",
    "proceed",
    "pleasedo",
    "submit",
}
_EN_ALL_SCOPE_RE = re.compile(
    r"\b(?:both|all|both orders|all of them|everything|the two orders|"
    r"both returns)\b"
)
_EN_AMOUNT_RE = re.compile(r"(?<!\d)\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)")
_EN_TERMS_ACCEPTANCE_RE = re.compile(
    r"\b(?:works? for me|fine with me|fine by me|okay with me|ok with me|"
    r"i accept|i agree|acceptable|good with me|no problem)\b"
)
_EN_AMOUNT_CONTEXT_RE = re.compile(
    r"\b(?:refund|amount|estimate|estimated|total)\b"
)
_EN_DESTINATION_RE = re.compile(
    r"\b(?:gift card|credit card|debit card|paypal|venmo|bank account|"
    r"checking account|store credit|cash|cheque|check|card)\b"
)


@dataclass(frozen=True)
class ConfirmationDecision:
    approved: bool
    scope: str
    reason: str


def _normalize_text(text: str) -> str:
    table = str.maketrans("，。！？；：", ",.!?;:")
    return str(text or "").translate(table).strip()


def _order_ids_in(text: str) -> List[str]:
    return list(
        dict.fromkeys(
            normalize_order_id(match.group(0)) for match in _ORDER_ID_RE.finditer(text)
        )
    )


def _has_any(text: str, words: Sequence[str]) -> bool:
    lowered = text.lower()
    return any(word.lower() in lowered for word in words)


def _positive_in(clause: str) -> bool:
    if _has_any(clause, _STRONG_CONFIRMATIONS):
        return True
    compact = re.sub(r"[\s,.!;:。！？；：]", "", clause)
    return compact in _WEAK_CONFIRMATIONS


def _clean_clause(clause: str) -> bool:
    """确认子句不得含否定、疑问或改口。"""
    return not _has_any(clause, _NEGATIVE_WORDS) and not _has_any(
        clause, _QUESTION_WORDS
    )


def _clauses(text: str) -> List[str]:
    # 句点和小数点、逗号和千分位都可能是金额的一部分，不能直接按字符切分。
    parts = re.split(
        r"\n|(?<!\d)[,;!?]|[,;!?](?!\d)|(?<!\d)\.(?!\d)|[，。；！？]",
        text,
    )
    return [item.strip() for item in parts if item.strip()]


_HANDOFF_IDENTITY_RE = re.compile(
    r"(?i)(?:\bidentity\b|\bverified\b|\bverification\b|\bauthenticated\b|"
    r"\bbound\b|身份|验证|认证|绑定)"
)


def _handoff_summary_with_identity(
    summary: str,
    retail_user_id: Optional[str],
    language: str,
) -> str:
    """用服务端会话状态重建交接摘要中的身份说明。

    模型摘要中的身份陈述一律丢弃，避免与真实绑定状态并存；句内仅含
    身份内容的括注可单独移除，其余可核对内容保留。未知业务事实不由
    本函数补造。
    """
    sentences: List[str] = []
    # ASCII dots inside evidence IDs, email addresses and amounts are data.
    for raw in re.split(r"(?<=[!?。！？;；])\s*|(?<=\.)\s+|\n+", str(summary or "")):
        item = raw.strip()
        if not item:
            continue
        if _HANDOFF_IDENTITY_RE.search(item):
            # 只删除带身份陈述的括注；同句其他事实保留。剩余文本仍有
            # 身份陈述时整句丢弃，避免矛盾信息残留。
            item = re.sub(
                r"[（(][^()（）]*(?:identity|verified|verification|"
                r"authenticated|bound|身份|验证|认证|绑定)"
                r"[^()（）]*[)）]",
                "",
                item,
                flags=re.IGNORECASE,
            )
            item = re.sub(r"\s{2,}", " ", item).strip()
            if not item or _HANDOFF_IDENTITY_RE.search(item):
                continue
        sentences.append(item)
    if str(language).lower() == "en":
        if retail_user_id:
            identity = (
                "Identity status: the server session is bound to user "
                f"{retail_user_id}."
            )
        else:
            identity = "Identity status: the server session has no bound user."
    else:
        if retail_user_id:
            identity = f"身份状态：服务端会话已绑定用户 {retail_user_id}。"
        else:
            identity = "身份状态：服务端会话尚未绑定用户。"
    return " ".join([identity, *sentences]).strip()[:1200]


def _displayed_amount_acceptance(
    clause: str, pending: Dict[str, Any]
) -> bool:
    """判断子句是否只是在接受已展示的预计金额。

    仅放行带匹配金额、退款/金额语境和接受措辞的子句；金额不一致或提到
    未展示的退款去向时仍拒绝。真正的提交指令仍须由其他肯定子句给出。
    """
    lowered = clause.lower()
    if (
        _EN_NEGATIVE_RE.search(lowered)
        or _EN_QUESTION_RE.search(lowered)
        or _EN_CHANGE_RE.search(lowered)
        or _order_ids_in(clause)
        or not _EN_TERMS_ACCEPTANCE_RE.search(lowered)
        or not _EN_AMOUNT_CONTEXT_RE.search(lowered)
    ):
        return False
    amounts = [
        _to_cents(match.group(1).replace(",", ""))
        for match in _EN_AMOUNT_RE.finditer(lowered)
    ]
    if not amounts or any(
        amount != int(pending.get("amount_cents", -1)) for amount in amounts
    ):
        return False
    display_text = str(pending.get("display_text") or "").lower()
    for match in _EN_DESTINATION_RE.finditer(lowered):
        if match.group(0) not in display_text:
            return False
    return True


def _evaluate_confirmation_en(
    message: str,
    pending: Dict[str, Any],
    displayed: List[Dict[str, Any]],
) -> ConfirmationDecision:
    """英文确认判断；否定、疑问、条件和改口优先否决。"""
    text = _normalize_text(message)
    if not text:
        return ConfirmationDecision(False, "none", "The confirmation is empty")
    if len(text) > 400:
        return ConfirmationDecision(
            False, "none", "The confirmation is too long to judge safely"
        )
    if _EN_QUOTE_RE.search(text.lower()):
        return ConfirmationDecision(
            False, "none", "Quoted or reported wording does not confirm"
        )
    if _EN_NEGATIVE_RE.search(text.lower()):
        return ConfirmationDecision(
            False, "none", "The message contains a negative or delaying expression"
        )
    if _EN_QUESTION_RE.search(text.lower()):
        return ConfirmationDecision(
            False, "none", "The message contains a question, condition, or change request"
        )
    if _EN_CHANGE_RE.search(text.lower()):
        return ConfirmationDecision(
            False, "none", "The message contains a change or additional request"
        )

    target = normalize_order_id(pending.get("order_id", ""))
    mentioned = _order_ids_in(text)
    clauses = _clauses(text)

    # 规则只是分类器失败时的回退，宁可多拒；复杂礼貌句交给分类器判断。
    fillers = {
        "please", "thanks", "thank you", "great", "perfect", "fine", "good",
        "thanks for your help", "thank you for your help",
    }

    def _positive_clauses(related: List[str]) -> bool:
        # 至少一个实质肯定子句，其余只能是“please/thanks”等礼貌填充。
        if not related:
            return False
        saw_positive = False
        for clause in related:
            lowered = clause.lower()
            if _EN_NEGATIVE_RE.search(lowered):
                return False
            if _EN_QUESTION_RE.search(lowered) or _EN_CHANGE_RE.search(lowered):
                return False
            if _displayed_amount_acceptance(clause, pending):
                # 这是对已展示金额的接受，本身不等于提交指令；继续找肯定子句。
                continue
            compact = re.sub(r"[\s,.!;:。！？；：]", "", lowered)
            scope_only = re.sub(
                r"\b(?:both|all|the|two|orders?|returns?|of|them|everything|items?)\b",
                "",
                lowered,
            )
            scope_only = re.sub(r"[\s,.!;:。！？；：]", "", scope_only)
            if _EN_POSITIVE_RE.search(lowered) or compact in _EN_WEAK_CONFIRMATIONS:
                saw_positive = True
                continue
            if re.sub(r"\s+", " ", lowered) in fillers or not scope_only:
                continue
            return False
        return saw_positive

    if len(displayed) <= 1:
        if mentioned and target not in mentioned:
            return ConfirmationDecision(
                False, "single", "The confirmation refers to another order"
            )
        if mentioned:
            related = [
                clause
                for clause in clauses
                if target.lower() in clause.lower()
                or target.lstrip("#").lower() in clause.lower()
            ]
            if _positive_clauses(related):
                return ConfirmationDecision(True, "single", "Explicit confirmation")
            return ConfirmationDecision(
                False, "single", "The clause naming the order is not a clear confirmation"
            )
        if _positive_clauses(clauses):
            return ConfirmationDecision(
                True, "single", "Clear affirmative after the details were shown"
            )
        return ConfirmationDecision(
            False,
            "single",
            "No clear confirmation was found; show the details again and ask explicitly",
        )

    if mentioned:
        if target not in mentioned:
            return ConfirmationDecision(
                False, "single", "The current message does not confirm this order"
            )
        related = [
            clause
            for clause in clauses
            if target.lower() in clause.lower()
            or target.lstrip("#").lower() in clause.lower()
        ]
        if _positive_clauses(related):
            return ConfirmationDecision(
                True, "single", "Confirmed this order among multiple pending details"
            )
        return ConfirmationDecision(
            False, "single", "The clause for this order is not a clear confirmation"
        )

    if _EN_ALL_SCOPE_RE.search(text.lower()) and _positive_clauses(clauses):
        return ConfirmationDecision(
            True, "all", "Explicitly confirmed all displayed details"
        )
    return ConfirmationDecision(
        False,
        "none",
        "Multiple pending details exist, but the message does not confirm a clear scope",
    )


# Match complete withdrawal commands so quoted language, questions and a
# request to carry out an order cancellation cannot retire a pending action.
_WITHDRAW_COMMANDS = re.compile(
    r"(?:please )?(?:"
    r"(?P<all>withdraw all (?:my |the )?(?:pending )?requests)|"
    r"(?P<generic>never ?mind|forget (?:it|that)|withdraw (?:it|that|"
    r"(?:my |the |that )?(?:pending )?request)|(?:don't|do not) proceed)|"
    r"(?:withdraw|revoke) (?:my |the |that )?"
    r"(?P<request_kind>cancellation|return|exchange|address change|payment change|item change) request|"
    r"(?:don't|do not) (?P<verb>cancel|return|exchange|change|modify|update) "
    r"(?P<target>(?:my |the |this )?(?:order|items?|(?:shipping |default )?address|payment(?: method)?)|#?w\d{7})"
    r")(?: (?:for |on )?(?:order )?(?P<order>#?w\d{7}))?(?: please)?"
)
_WITHDRAW_ACTIONS = {
    "cancellation": {"cancel"},
    "cancel": {"cancel"},
    "return": {"return"},
    "exchange": {"exchange"},
    "address change": {"modify_address", "modify_user_address"},
    "payment change": {"modify_payment"},
    "item change": {"modify_items"},
}
_WITHDRAW_ZH = re.compile(
    r"(?:请)?(?:撤销|撤回|取消)(?:刚才|之前|这次|这笔)?(?:的)?(?:申请|请求|操作|待确认操作)"
    r"|算了|(?P<cancel_order>(?:请)?(?:不要|别)(?:再)?取消(?:这笔|该|我的)?订单"
    r"(?:\s*#?w\d{7})?\s*了?)"
    r"|(?P<cancel_request>(?:请)?撤回订单\s*#?w\d{7}\s*的取消申请)"
    r"|(?P<return_order>(?:请)?(?:不要|别|取消|撤回|撤销)退货(?:\s*#?w\d{7})?\s*了?)"
)


_NO_NEW_REQUEST = re.compile(
    r"\s*(?:(?:请)?(?:勿|不要|别|不必|无需)(?:再)?(?:新建|创建|另起)(?:任何|新的?)?(?:申请|请求)"
    r"|(?:please )?(?:do not|don't) (?:create|start) (?:a )?new request)\s*[。.!！]?\s*", re.I,
)
_CLOSED_CANCEL_CONFIRMATION = re.compile(
    r"\s*(?:(?:我)?(?:确认|同意)[，,\s]*(?:按(?:刚才)?(?:已撤回|已展示|刚展示)?的?(?:预览|详情))?"
    r"\s*取消订单\s*#?W\d{7}|(?:I )?confirm(?: the displayed details to)? cancel(?:ling)? order\s*#?W\d{7})\s*",
    re.I,
)


def closed_cancel_confirmation(message, events):
    """Resolve an explicit confirmation against one previously displayed session operation."""
    clauses = [clause.strip() for clause in re.split(r"[。.!！;；]", message) if clause.strip()]
    if len(clauses) == 2 and _NO_NEW_REQUEST.fullmatch(clauses[-1]):
        clauses.pop()
    if len(clauses) != 1 or not _CLOSED_CANCEL_CONFIRMATION.fullmatch(clauses[0]):
        return None
    order = _order_ids_in(clauses[0])[0]
    history = [event for event in events if event.get("order_id") == order and
               event.get("event_type") in {"cancel_displayed", "cancel_cancelled", "cancel_executed"}]
    if not history:
        return None
    event = history[-1]
    if event["event_type"] == "cancel_displayed" or not any(
        row["event_type"] == "cancel_displayed" and row["op_id"] == event["op_id"] for row in history[:-1]
    ):
        return None
    if event["event_type"] == "cancel_cancelled" and event["payload"].get("reason") != "user_withdrawal":
        return None
    return event


def withdrawal_targets(message: str, pending: List[Dict[str, Any]]) -> Optional[List[str]]:
    """Return None for other messages, or the matching operation IDs for a withdrawal."""
    text = _normalize_text(message).lower().replace("’", "'")
    if not pending or "?" in text or _EN_QUOTE_RE.search(text):
        return None
    # An order ID followed by a period ends the command, not a decimal amount.
    text = re.sub(r"(#?w\d{7})\.(?=\s|$)", r"\1;", text)
    clauses = [clause.rstrip(".").rstrip() for clause in _clauses(text)]
    commands = [clause for clause in clauses
                if clause not in {"actually", "no", "please", "thanks", "thank you", "不", "谢谢"}]
    if not commands:
        return None

    orders = set(_order_ids_in(text))
    chinese = [_WITHDRAW_ZH.fullmatch(clause) for clause in commands]
    if all(chinese):
        if len(orders) > 1:
            return []
        kinds = set()
        if any(match["cancel_order"] or match["cancel_request"] for match in chinese):
            kinds.add("cancel")
        if any(match["return_order"] for match in chinese):
            kinds.add("return")
        targets = [item for item in pending
                   if (not orders or item["order_id"] in orders)
                   and (not kinds or item["kind"] in kinds)]
        return [str(targets[0]["op_id"])] if len(targets) == 1 else []

    matches = [_WITHDRAW_COMMANDS.fullmatch(clause) for clause in commands]
    if any(match is None for match in matches):
        return None
    if len(orders) > 1:
        return []
    if any(match["all"] for match in matches):
        return [str(item["op_id"]) for item in pending
                if not orders or item["order_id"] in orders]

    kinds = set()
    for match in matches:
        action = match["request_kind"] or match["verb"]
        if action in _WITHDRAW_ACTIONS:
            kinds.update(_WITHDRAW_ACTIONS[action])
        elif action:
            target = match["target"]
            if target.endswith("address"):
                kinds.update(_WITHDRAW_ACTIONS["address change"])
            elif "payment" in target:
                kinds.add("modify_payment")
            elif target.endswith(("item", "items")):
                kinds.add("modify_items")
            else:
                return []
    targets = [item for item in pending
               if (not orders or item["order_id"] in orders)
               and (not kinds or item["kind"] in kinds)]
    # A singular or unqualified command should not remove several operations.
    return [str(targets[0]["op_id"])] if len(targets) == 1 else []


def evaluate_confirmation(
    message: str,
    pending: Dict[str, Any],
    displayed: List[Dict[str, Any]],
    language: str = "zh",
) -> ConfirmationDecision:
    """判断当前用户消息是否明确批准指定待确认详情。

    单笔详情接受明确的“确认/提交/同意/就按这些”或整句简短肯定；
    多笔详情必须点名订单或明确覆盖全部，否定和改口不会被当成同意。
    """
    if str(language).lower() == "en":
        return _evaluate_confirmation_en(message, pending, displayed)
    text = _normalize_text(message)
    if not text:
        return ConfirmationDecision(False, "none", "确认语句为空")
    if len(text) > 160:
        return ConfirmationDecision(False, "none", "确认语句过长，无法可靠判断范围")

    target = normalize_order_id(pending.get("order_id", ""))
    mentioned = _order_ids_in(text)
    if re.fullmatch(r"确认取消订单(?:\s*#?w\d{7})?[.!]?", text, re.IGNORECASE):
        approved = pending.get("kind") == "cancel" and (
            target in mentioned if mentioned else len(displayed) == 1
        )
        return ConfirmationDecision(approved, "single", "确认取消指定订单" if approved else "取消操作或订单范围不明确")
    if len(displayed) <= 1:
        if _has_any(text, _NEGATIVE_WORDS):
            return ConfirmationDecision(False, "none", "消息包含否定或暂缓表达")
        if _has_any(text, _QUESTION_WORDS):
            return ConfirmationDecision(False, "none", "消息包含疑问、条件或改口表达")
        if mentioned and target not in mentioned:
            return ConfirmationDecision(False, "single", "确认指向其他订单")
        if _has_any(text, _STRONG_CONFIRMATIONS):
            return ConfirmationDecision(True, "single", "明确确认")
        compact = re.sub(r"[\s,.!;:。！？；：]", "", text)
        if compact in _WEAK_CONFIRMATIONS:
            return ConfirmationDecision(True, "single", "紧接展示后的简短肯定")
        return ConfirmationDecision(
            False,
            "single",
            "未检测到明确的确认语句；请重新展示详情并请用户明确确认",
        )

    # 多笔详情：点名订单时按子句判断，明确“都/两单”时才覆盖全部。
    if mentioned:
        approved_any = False
        for item in displayed:
            order_id = normalize_order_id(item.get("order_id", ""))
            if order_id not in mentioned:
                continue
            related = [
                clause
                for clause in _clauses(text)
                if order_id.lower() in clause.lower()
                or order_id.lstrip("#").lower() in clause.lower()
            ]
            if not related:
                continue
            if all(_clean_clause(clause) and _positive_in(clause) for clause in related):
                if order_id == target:
                    approved_any = True
            elif order_id == target:
                return ConfirmationDecision(
                    False, "single", "该订单的确认子句含否定、疑问或改口"
                )
        if target not in mentioned:
            return ConfirmationDecision(False, "single", "当前消息未确认该订单")
        if approved_any:
            return ConfirmationDecision(True, "single", "多笔详情中仅确认了该订单")
        return ConfirmationDecision(False, "single", "确认子句不明确")

    if (
        _has_any(text, _ALL_SCOPE_WORDS)
        and _clean_clause(text)
        and _positive_in(text)
    ):
        return ConfirmationDecision(True, "all", "明确确认全部已展示详情")
    return ConfirmationDecision(
        False,
        "none",
        "存在多笔待确认详情，但当前消息未明确确认范围",
    )
