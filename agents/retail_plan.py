"""会话请求清单：记录用户要求办理的写操作，并由业务记录推出每项进度。

多动作会话的主要失败是漏做：Agent 专注于一项时遗忘其余请求，或在仍有可办事项时转人工。
模型每轮从用户最新消息提出清单增量（新增、放弃、关联订单），确定性代码只校验不变量：
引用必须逐字出现在本轮用户消息中、类型限于七类写操作、关联的订单号必须出现在本轮对话原文里。
每项状态（未准备、待确认、已完成）只由真实业务事件与待确认记录推出，模型不能标记完成。
清单只用于提醒与编排，不构成身份或交易授权。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from typing import Any, Dict, List, Optional

from mcp_tools.retail_domain import WRITE_KINDS
from mcp_tools.retail_store import normalize_order_id


def _norm_quote(text: str) -> str:
    text = str(text or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = text.replace("‑", "-").replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", text).strip().lower()


def quoted(quote: str, message: str) -> bool:
    """引用逐字校验：只规范空白、大小写与引号／连字符的排版差异。"""
    q = _norm_quote(quote)
    return len(q) >= 2 and q in _norm_quote(message)

logger = logging.getLogger(__name__)

KINDS = tuple(WRITE_KINDS.values())
ACTIVE = ("open", "awaiting_confirmation")
MAX_OPS = 10
MAX_ACTIVE = 12

_LABELS = {
    "return": ("Return", "退货"), "exchange": ("Exchange", "换货"), "cancel": ("Order cancellation", "取消订单"),
    "modify_items": ("Order item change", "修改订单商品"), "modify_address": ("Order address change", "修改订单地址"),
    "modify_payment": ("Order payment change", "修改订单支付方式"),
    "modify_user_address": ("Account address change", "修改账户地址"),
}

_SYSTEM = """You keep the checklist of changes a customer has asked for in a retail support conversation.
Given the current checklist, the agent's previous message and the customer's latest message, propose changes caused by the latest message only.

- add: a change the customer asks for: return, exchange, cancel (a pending order), modify_items (a pending order), modify_address (a pending order's shipping address), modify_payment (a pending order), modify_user_address (the account's default address). Keep one entry per order and change type. For expressly separate orders, keep separate entries even before their order numbers are known. For example, "return both of my delivered orders" supports two entries using the same verbatim quote. A repetition or first identification of an existing request is not a new entry.
- drop: the customer no longer wants a specific earlier entry. If they switch to a different change, drop the earlier entry and add the new one. Quote their identifying words when multiple entries have the same change type.
- link: the customer has identified the order for a specific unlinked entry. Give the entry id and the order id exactly as written in the messages. The checklist position can ground a reference such as "the second return"; a bare order number may answer a previous question about one specific entry. Leave an existing link intact.
- clarify: if you cannot tell whether a request is additional ("scope") or which entry an order or withdrawal refers to ("target"), return a reason and an exact quote instead of guessing the operation.
Each add, drop and clarify needs "quote": an exact, verbatim substring of the latest customer message that supports it. Questions, requests for information, and confirmations of details already shown add nothing. If nothing changes, return empty lists.

Return only JSON: {"add": [{"kind": "...", "order_id": "#W... or null", "summary": "short description", "quote": "..."}],
"drop": [{"id": "...", "quote": "..."}], "link": [{"id": "...", "order_id": "#W..."}],
"clarify": {"reason": "scope or target", "quote": "..."} or null}"""


# Order-level scope must be present in the customer's own words. Item counts
# and model-generated summaries do not identify separate orders.
_CARDINALS = dict(zip(("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), range(2, 11)))
_CARDINALS.update({"both": 2, **dict(zip("两二三四五六七八九十", (2, 2, 3, 4, 5, 6, 7, 8, 9, 10)))})
_PLURAL_ORDERS = re.compile(
    r"\b(both|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})"
    r"(?:\s+(?:of|my|the|these|those|our|delivered|pending|separate|different|recent|last))*\s+orders\b"
    r"|([两二三四五六七八九十]|\d{1,2})\s*(?:单|(?:笔|个|张)[^，。！？；,.;!?\d]{0,12}?订单)",
    re.I,
)
_EXTRA_ORDER = re.compile(r"\b(?:another|one more|a (?:different|separate))\s+order\b|另(?:外(?:的)?)?一?(?:笔|单|个|张)(?:订单)?", re.I)
_NEGATED_SCOPE = re.compile(
    r"\b(?:not|never|(?:is|are|was|were|do|does|did|should|would|ca|could)n['’]t)\b"
    r"|并非|不(?:退|换|改|取消|是|用|想|要|需要)|别(?:退|换|改|取消)",
    re.I,
)
_SAME_ORDER = re.compile(r"\b(?:the|that|this) same (?:order|request)\b|同一(?:笔|单|个|张)|同一个请求|还是那(?:笔|单)", re.I)
_ORDINALS = dict(zip(("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"), range(1, 11)))
_ORDINALS.update(dict(zip("一二三四五六七八九十", range(1, 11))))
_POSITION = re.compile(
    r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d{1,2}(?=st|nd|rd|th))"
    r"(?:st|nd|rd|th)?\s+(?:return|exchange|cancellation|order|request|one)\b"
    r"|第([一二三四五六七八九十]|\d{1,2})\s*(?:单|笔|项|个|张)",
    re.I,
)
_CLAUSE = re.compile(r"[.!?;，。！？；,\n]|\b(?:and|but)\b|以及", re.I)
_DROP_INTENT = re.compile(
    r"\b(?:drop|withdraw|skip|never mind|(?:don['’]t|do not|no longer)\s+(?:want to\s+)?(?:return|exchange|cancel|change)"
    r"|instead of\s+(?:returning|exchanging|cancell?ing|changing)"
    r"|cancel\s+(?:\w+\s+){0,3}(?:return|exchange|request))\b"
    r"|撤回|撤销|作废|取消[^，。！？；,.;!?\d]{0,8}(?:退货|换货|请求|申请)|(?:不(?:是|想|要|用|再)?|别)(?:退|换|取消|改)",
    re.I,
)
_KEEP_INTENT = re.compile(
    r"\b(?:keep|retain|(?:don['’]t|do not|never)\s+(?:drop|withdraw|skip"
    r"|cancel\s+(?:\w+\s+){0,3}(?:return|exchange|request)))\b"
    r"|保留|(?:不(?:要|用)?|别)(?:撤回|撤销|作废|取消[^，。！？；,.;!?\d]{0,8}(?:退货|换货|请求|申请))", re.I,
)
_ORDER_TOKEN = re.compile(r"(?<![A-Z0-9])[#＃]?W\d+(?![A-Z0-9])", re.I)
_COMPARISON = re.compile(
    r"\b(?:same\b.{0,32}\bas|(?:different|similar)\b.{0,32}\b(?:from|to|than)|compared (?:to|with)|unlike)\b"
    r"|(?:和|与|跟).{0,32}(?:同一天|同日|相同|类似|相比)|(?:相比|比照|作为参照)",
    re.I,
)
_ORDER_HISTORY = re.compile(
    r"\b(?:previously|already|earlier|last time|(?:returned|exchanged|cancelled|canceled) (?:the |my )?order)\b"
    r"|此前|之前|先前|上次|曾经|已经",
    re.I,
)
_TARGET_CLARIFIER = re.compile(
    r"\b(?:actually|to be clear|i mean|the order i (?:want|need) to)\b|实际|确切|我指的是|我要处理的是", re.I,
)
_REQUEST_ACTIONS = {
    "return": re.compile(r"\breturn\b|退货|退掉|退(?!款)", re.I),
    "exchange": re.compile(r"\bexchange\b|换货|换成", re.I),
    "cancel": re.compile(r"\bcancel\b|取消", re.I),
    "modify_items": re.compile(r"\b(?:items?|swap|replace)\b|商品|物品|换成", re.I),
    "modify_address": re.compile(r"\baddress\b|地址", re.I),
    "modify_payment": re.compile(r"\bpayment\b|支付", re.I),
}
_CN_ORDER_MOD = r"(?:(?:我的|这笔|该|这单|待处理|已送达|已发货|未发货)的?){0,3}"

_POSSIBLE_WRITE_OR_DROP_RE = re.compile(
    r"退(?:货|掉|回|了|吧|一|这|那|给|单)|换(?:货|成|一|这|那|个|单)|取消|撤回|撤销|作废"
    r"|改(?:成|为|一|下|动|地址|收货|支付|付款|商品|订单|默认)|修(?:改|正)|更改|变更|替换|搬家"
    r"|地址|邮编|支付方式|付款方式|礼品卡|银行卡|信用卡|paypal|下错|误下|不想要|不打算要|不要了|重拍|重新下单"
    r"|\b(?:return|returns|returning|exchange|exchanging|cancel|cancelling|canceling|modify|change"
    r"|update|edit|swap|replace|withdraw|drop|skip|address|zip|payment|paypal|gift\s*card|credit\s*card|moved|mistake)\b",
    re.I,
)
_CONFIRM_COMPOUND_RE = re.compile(
    r"顺便|另外|还有|同时|再帮|以及|此外|撤回|撤销|作废|不要|不想要|别|如果|否则|但是|不过|前提|[?？]|吗|呢|会不会|多久|能不能"
    r"|\b(?:also|another|plus|instead|withdraw|drop|unless|if|but|otherwise)\b",
    re.I,
)
_CONFIRM_KIND_MARKERS: dict[str, re.Pattern] = {
    "return": re.compile(r"退货|退掉|退回", re.I),
    "exchange": re.compile(r"换货|换成", re.I),
    "cancel": re.compile(r"取消", re.I),
    "modify_address": re.compile(r"收货地址|修改.{0,6}地址", re.I),
    "modify_payment": re.compile(r"支付方式|付款方式", re.I),
    "modify_user_address": re.compile(r"默认地址|账户.{0,4}地址", re.I),
    "modify_items": re.compile(r"修改.{0,6}商品", re.I),
}


def can_skip_extraction(
    plan: Optional[Dict[str, Any]],
    pending_before: Optional[List[Dict[str, Any]]],
    message: str,
    *,
    language: str = "zh",
    allow_pure_confirmation: bool = False,
) -> Optional[str]:
    """Return a deterministic short-circuit reason if Request Plan LLM extraction is provably unnecessary.

    Conservative fail-open to LLM extraction: any potential write/drop/compound signal returns None.
    """
    text = str(message or "").strip()
    if not text:
        return None
    pending = list(pending_before or ())
    active = [g for g in ((plan or {}).get("goals") or ()) if g.get("status") in ACTIVE]

    # 1) No active goals and no pending confirmation, and message has zero write/drop hints.
    if not active and not pending and not _POSSIBLE_WRITE_OR_DROP_RE.search(text):
        return "no_write_intent"

    # 2) Explicit pure confirmation reply when an independent confirmation classifier is active.
    if allow_pure_confirmation and len(pending) == 1 and not _CONFIRM_COMPOUND_RE.search(text) and not _DROP_INTENT.search(text):
        if _EXTRA_ORDER.search(text) or _PLURAL_ORDERS.search(text):
            return None
        item = pending[0]
        p_kind = str(item.get("kind") or "")
        pending_orders = {
            normalize_order_id(item.get("order_id"))
        } - {None, ""}
        # Ensure message does not introduce a different write action kind.
        for k, pat in _CONFIRM_KIND_MARKERS.items():
            if k != p_kind and pat.search(text):
                return None
        # Only skip when every open goal already corresponds to this active pending preview.
        for g in active:
            g_order = normalize_order_id(g.get("order_id"))
            if g.get("status") != "awaiting_confirmation":
                if g.get("kind") == "modify_user_address":
                    if p_kind != "modify_user_address":
                        return None
                elif not g_order or g_order not in pending_orders:
                    return None
        mentioned_orders = {
            normalize_order_id(m.group(0))
            for m in _ORDER_TOKEN.finditer(text)
            if normalize_order_id(m.group(0))
        }
        if mentioned_orders and not mentioned_orders.issubset(pending_orders):
            return None
        from mcp_tools.retail_store import evaluate_confirmation

        approved = evaluate_confirmation(text, item, pending, language=language).approved
        if not approved and p_kind == "cancel" and re.search(r"确认.{0,8}取消", text) and not re.search(r"不确认|不取消|未确认|暂不", text):
            approved = True
        if approved:
            return "pure_confirmation"
    return None

_TARGET_PREFIX = re.compile(
    r"(?:\b(?:return|exchange|cancel|change|modify|update)(?:\s+is)?\s+(?:(?:the|my|this|that)\s+)?(?:order\s+)?"
    r"|\b(?:for|on|in|from|of)\s+(?:(?:the|my|this|that)\s+)?order\s+"
    r"|(?:退货|退掉|退回|退|换货|取消|修改|更改)(?:的是)?\s*" + _CN_ORDER_MOD + r"(?:订单号?|这笔订单|这单)?)\s*$",
    re.I,
)


def _numbers(pattern: re.Pattern, words: Dict[str, int], text: str) -> set[int]:
    return {int(token) if token.isdecimal() else words[token.lower()]
            for match in pattern.finditer(text) for token in match.groups() if token}


def _goal_positions(goals: List[Dict[str, Any]]) -> Dict[str, int]:
    # Reserve clear ordinals within each creation batch. Later turns and ended
    # goals cannot renumber slots that the customer has already referred to.
    batches = {}
    for goal in goals:
        batches.setdefault((goal["kind"], goal.get("turn")), []).append(goal)
    counts = Counter()
    positions = {}
    for (kind, _), batch in batches.items():
        slots = range(counts[kind] + 1, counts[kind] + len(batch) + 1)
        explicit = {g["id"]: _numbers(_POSITION, _ORDINALS, g.get("quote") or "") for g in batch}
        references = Counter(n for numbers in explicit.values() for n in numbers)
        reserved = {goal_id: n for goal_id, numbers in explicit.items() for n in numbers
                    if len(numbers) == 1 and n in slots and references[n] == 1}
        remaining = iter(n for n in slots if n not in reserved.values())
        for goal in batch:
            goal_id = goal["id"]
            positions[goal_id] = reserved[goal_id] if goal_id in reserved else next(remaining)
        counts[kind] += len(batch)
    return positions


def _order_ids(text: str) -> set[str]:
    return {normalize_order_id(match.group()) for match in _ORDER_TOKEN.finditer(text)}


def _reference_scope(clause: str) -> bool:
    return bool(_NEGATED_SCOPE.search(clause) or _COMPARISON.search(clause) or _ORDER_HISTORY.search(clause))


def _target_orders(text: str) -> set[str]:
    return {order for clause in _CLAUSE.split(text) if not _reference_scope(clause)
            for order in _order_ids(clause)}


_ORDER_FIRST_CANCEL = re.compile(
    r"(?:^|[，。；,.;])\s*订单\s*[#＃]?W\d+\s*(?:也)?不需要了\s*[，,]\s*请(?:也)?准备取消"
    r"(?=\s*(?:[。，,]|$))", re.I,
)


_ORDER_FIRST_CANCEL_ACTION = re.compile(
    r"(?:^|[，。；,.;])\s*(?:(?:请|麻烦|烦请|帮我|我想|我要|只|先){0,2}(?:给|为|把|对|将)?" + _CN_ORDER_MOD + r"(?:订单)?\s*)?"
    r"[#＃]?W\d+[^，。；！？,.;!?\n]{0,20}(?:申请取消|办理取消|直接取消|取消掉|取消(?=\s*(?:[。，,]|$)))",
    re.I,
)


_CANCEL_PREVIEW_SCOPE = re.compile(
    r"(?:^|[。.!！;；])\s*(?P<order_clause>"
    r"(?:订单\s*[#＃]?W\d+\s*(?:也?不再需要(?:了)?|下错单(?:了)?|(?:是)?(?:我)?(?:误买|买错)(?:的|了)?)"
    r"|(?:我)?(?:误买|买错|下错)(?:了)?\s*(?:订单)?\s*[#＃]?W\d+))"
    r"\s*[。.,，]\s*(?:也)?(?:请|麻烦)(?:也)?(?:先|只|仅)?(?:展示|显示|提供)"
    r"(?:这笔的?|该订单的?)?\s*取消(?:详情|明细|预览|的内容)(?=\s*(?:[。.!！;；]|$))",
    re.I,
)


_ORDER_FIRST_RETURN = re.compile(
    r"(?:^|[，。；,.;])\s*(?:(?:请|麻烦|烦请|帮我|我想|我要|只|先){0,2}(?:给|为|把|对|将)?" + _CN_ORDER_MOD + r"(?:订单|商品|耳机|音箱|路由器)?\s*)?"
    r"[#＃]?W\d+[^，。；！？,.;!?\n]{0,48}(?:(?:只退|退掉|退回|要退|想退)(?!款)|申请退货|办理退货|退货)",
    re.I,
)


_ORDER_FIRST_EXCHANGE = re.compile(
    r"(?:^|[，。；,.;])\s*(?:(?:请|麻烦|烦请|帮我|我想|我要|只|先){0,2}(?:给|为|把|对|将)?" + _CN_ORDER_MOD + r"(?:订单)?\s*)?"
    r"[#＃]?W\d+[^，。；！？,.;!?\n]{0,48}(?:办理换货|申请换货|换货|换成)",
    re.I,
)


_ORDER_FIRST_MODIFY_ITEMS = re.compile(
    r"(?:^|[，。；,.;])\s*(?:(?:请|麻烦|烦请|帮我|我想|我要|只|先){0,2}(?:给|为|把|对|将)?" + _CN_ORDER_MOD + r"(?:订单)?\s*)?"
    r"[#＃]?W\d+[^，。；！？,.;!?\n]{0,48}(?:(?:修改|更改|变更)(?:一下)?(?:商品|物品|规格|款式)|(?:商品|物品|耳机|音箱|路由器)[^，。；！？,.;!?\n]{0,16}(?:换成|改为|改成|换为))",
    re.I,
)


_ORDER_FIRST_MODIFY_ADDRESS = re.compile(
    r"(?:^|[，。；,.;])\s*(?:(?:请|麻烦|烦请|帮我|我想|我要|只|先){0,2}(?:给|为|把|对|将)?" + _CN_ORDER_MOD + r"(?:订单)?\s*)?"
    r"[#＃]?W\d+[^，。；！？,.;!?\n]{0,36}(?:(?:修改|更改|变更)(?:一下)?(?:收货|配送)?地址|(?:收货|配送)?地址(?:改成|改为|换到|换为|换成|改到))",
    re.I,
)


_ORDER_FIRST_MODIFY_PAYMENT = re.compile(
    r"(?:^|[，。；,.;])\s*(?:(?:请|麻烦|烦请|帮我|我想|我要|只|先){0,2}(?:给|为|把|对|将)?" + _CN_ORDER_MOD + r"(?:订单)?\s*)?"
    r"[#＃]?W\d+[^，。；！？,.;!?\n]{0,36}(?:(?:修改|更改|变更|更换)(?:一下)?(?:支付|付款)方式|(?:支付|付款)方式(?:改成|改为|换成|换为))",
    re.I,
)


def _quoted_order(quote: str, kind: str) -> str:
    action = _REQUEST_ACTIONS.get(kind)
    orders = _order_ids(quote)
    order_first = (kind == "cancel" and (
        _ORDER_FIRST_CANCEL.search(quote)
        or _CANCEL_PREVIEW_SCOPE.search(quote)
        or (_ORDER_FIRST_CANCEL_ACTION.search(quote) and not _NEGATED_SCOPE.search(quote))
    )) or (
        kind == "return" and _ORDER_FIRST_RETURN.search(quote) and not _NEGATED_SCOPE.search(quote)
    ) or (
        kind == "exchange" and _ORDER_FIRST_EXCHANGE.search(quote) and not _NEGATED_SCOPE.search(quote)
    ) or (
        kind == "modify_items" and _ORDER_FIRST_MODIFY_ITEMS.search(quote) and not _NEGATED_SCOPE.search(quote)
    ) or (
        kind == "modify_address" and _ORDER_FIRST_MODIFY_ADDRESS.search(quote) and not _NEGATED_SCOPE.search(quote)
    ) or (
        kind == "modify_payment" and _ORDER_FIRST_MODIFY_PAYMENT.search(quote) and not _NEGATED_SCOPE.search(quote)
    )
    if (order_first and len(orders) == 1
            and not (_COMPARISON.search(quote) or _ORDER_HISTORY.search(quote)
                     or _PLURAL_ORDERS.search(quote) or re.search(r"[?？]|[吗么呢]\s*(?:[。.!！]|$)", quote))):
        return next(iter(orders))
    if len(orders) == 1 and action and action.search(quote) and not (
        _reference_scope(quote) or _PLURAL_ORDERS.search(quote)
    ) and any(_TARGET_PREFIX.search(quote[:match.start()]) for match in _ORDER_TOKEN.finditer(quote)):
        return next(iter(orders))
    return ""


def _quote_scope(quote: str, message: str) -> str:
    fragment = quote.strip(" .!?;，。！？；,")
    # Keep a verified order clause and its immediately following preview request together.
    for preview in _CANCEL_PREVIEW_SCOPE.finditer(message):
        if _order_ids(fragment) == _order_ids(preview["order_clause"]) and quoted(fragment, preview.group()):
            return preview.group()
    parts = re.split(f"({_CLAUSE.pattern})", message, flags=_CLAUSE.flags)
    clauses = [text + (delimiter if delimiter in ("?", "？") else "")
               for text, delimiter in zip(parts[::2], parts[1::2] + [""])]
    return " ".join(clause for clause in clauses if quoted(fragment, clause)) or quote


def _add_conflict(peers: List[Dict[str, Any]], op: Dict[str, Any], order_id: str, scope: str, turn: int) -> str:
    if not peers:
        return ""
    if order_id and any(g.get("order_id") == order_id for g in peers):
        return "duplicate"
    if order_id and all(g.get("order_id") for g in peers):
        return ""
    if op["kind"] == "modify_user_address":
        return "duplicate"

    quote = str(op["quote"])
    same_turn = all(g.get("turn") == turn for g in peers)
    plural = _numbers(_PLURAL_ORDERS, _CARDINALS, scope)
    negated = _NEGATED_SCOPE.search(scope)
    if same_turn and not negated and len(peers) < max(plural, default=1):
        return ""
    repeated = any(quoted(quote, g.get("quote", "")) and quoted(g.get("quote", ""), quote) for g in peers)
    if repeated or _SAME_ORDER.search(scope):
        return "duplicate"
    if negated:
        return "ambiguous_add"
    same_clause = any(g.get("turn") == turn and quoted(str(g.get("quote") or "").strip(" .!?;，。！？；,"), scope)
                      for g in peers)
    separate_comparison = _COMPARISON.search(scope) and _order_ids(scope) and re.search(r"一[笔单份]", scope)
    if not same_clause and (_EXTRA_ORDER.search(scope) or separate_comparison):
        return ""
    positions = _numbers(_POSITION, _ORDINALS, scope)
    earlier = set().union(*(_numbers(_POSITION, _ORDINALS, g.get("quote") or "") for g in peers))
    if same_turn and len(positions) == 1 and earlier and positions.isdisjoint(earlier):
        return ""
    return "ambiguous_add"


def _target_matches(goal: Dict[str, Any], peers: List[Dict[str, Any]], position: int, message: str,
                    previous_reply: str, order_id: str = "", drop_quote: str = "") -> bool:
    if drop_quote:
        clauses = [clause for clause in _CLAUSE.split(message)
                   if quoted(drop_quote.strip(" .!?;，。！？；,"), clause)]
        if not clauses or any(not _DROP_INTENT.search(clause) or _KEEP_INTENT.search(clause) for clause in clauses):
            return False
        scope = " ".join(clauses)
        orders = _order_ids(scope)
        references = _numbers(_POSITION, _ORDINALS, scope)
        if references and references != {position}:
            return False
        if orders:
            return bool(goal.get("order_id")) and orders == {goal["order_id"]}
        return references == {position}

    orders = _target_orders(message)
    if order_id in orders:
        references = set()
        target_orders = set()
        for clause in _CLAUSE.split(message):
            clause_orders = _order_ids(clause)
            positions = _numbers(_POSITION, _ORDINALS, clause)
            if _reference_scope(clause):
                if order_id in clause_orders and _NEGATED_SCOPE.search(clause):
                    return False
                continue
            if order_id in clause_orders:
                references.update(positions)
            if position in positions:
                target_orders.update(clause_orders)
        if len(orders) > 1 or _numbers(_POSITION, _ORDINALS, message):
            return references == {position} and target_orders == {order_id}
        other_order = re.search(r"\bthe other (?:order|one)\b|另一(?:单|笔|个)", message, re.I)
        if (len(peers) == 2 and sum(not g.get("order_id") for g in peers) == 1
                and other_order and not _NEGATED_SCOPE.search(message)):
            return True
    elif orders or not re.fullmatch(r"\s*(?:yes|correct|that's right|对|是的|没错)[.!。！\s]*", message, re.I):
        return False

    # A bare order ID can answer a question about a specific goal, but an order
    # mentioned elsewhere in the previous reply is not a customer selection.
    questions = re.findall(r"[^.!?。！？\n]+[?？]", previous_reply)
    scoped_questions = " ".join(question for question in questions if not _NEGATED_SCOPE.search(question)
                                and re.search(r"\borders?\b|订单|单号", question, re.I))
    if not orders and _order_ids(scoped_questions) != {order_id}:
        return False
    return _numbers(_POSITION, _ORDINALS, scoped_questions) == {position}


def clarification_question(reason: Optional[str], english: bool, kind: Optional[str] = None) -> str:
    if reason == "scope":
        return ("Is this about a request already on your list, or is it for another order?" if english
                else "你是在继续办理已有的请求，还是还有另一笔订单需要处理？")
    if reason == "target":
        label = _LABELS.get(kind or "")
        if english:
            action = f" for the {label[0].lower()}" if label else ""
            return f"Which request do you mean{action}? Please include the order number if you know it."
        action = f"的{label[1]}" if label else ""
        return f"你指的是哪项{action}请求？如果知道订单号，请一并提供。"
    return ""


def _goal_id(turn: int, index: int, kind: str) -> str:
    return "R" + hashlib.sha256(f"{turn}:{index}:{kind}".encode("utf-8")).hexdigest()[:8]


def _order_in(order_id: str, texts: List[str]) -> bool:
    """订单号必须逐字出现在本轮对话原文中，防止模型编造或串用订单。"""
    bare = order_id.lstrip("#").upper()
    return bool(bare) and any(re.search(rf"(?<![A-Z0-9]){re.escape(bare)}(?![A-Z0-9])", str(t or "").upper())
                              for t in texts)


def empty_plan() -> Dict[str, Any]:
    return {"goals": [], "nudged": []}


def apply_ops(plan: Dict[str, Any], ops: Dict[str, Any], message: str, previous_reply: str,
              turn: int, after_event_id: int) -> Dict[str, Any]:
    """在副本上应用提议，只接受可从对话区分的任务和关联。"""
    goals = [dict(g) for g in plan.get("goals") or []]
    by_id = {g["id"]: g for g in goals}
    accepted, rejected = [], []
    texts = [message, previous_reply]
    mentioned_now = _order_ids(message)
    targets_now = _target_orders(message)
    targets_before = _target_orders(previous_reply)
    items = [(action, op) for action in ("add", "drop", "link") for op in ops.get(action) or []]
    clarify = ops.get("clarify")
    clarification = ""
    if (isinstance(clarify, dict) and clarify.get("reason") in ("scope", "target")
            and quoted(clarify.get("quote", ""), message) and any(g["status"] in ACTIVE for g in goals)):
        clarification = clarify["reason"]
    for index, (action, op) in enumerate(items[:MAX_OPS]):
        reason = ""
        if not isinstance(op, dict):
            rejected.append({"action": action, "op": op, "reason": "malformed"})
            continue
        order_id = normalize_order_id(op.get("order_id"))
        quote = str(op.get("quote") or "")
        if action in {"add", "drop"} and not quoted(quote, message):
            reason = "quote_not_in_message"
        elif action == "add" and op.get("kind") not in KINDS:
            reason = "bad_kind"
        else:
            goal = by_id.get(str(op.get("id")))
            if action != "add" and (goal is None or goal["status"] not in ACTIVE):
                reason = "unknown_or_inactive_goal"
            elif order_id and not _order_in(order_id, texts):
                reason = "order_not_in_dialogue"
            elif action == "link" and not order_id:
                reason = "missing_order"
            else:
                kind = op["kind"] if action == "add" else goal["kind"]
                peers = [g for g in goals if g["kind"] == kind and g["status"] in ACTIVE]
                reference_only = order_id and order_id not in (
                    targets_now if order_id in mentioned_now else targets_before
                )
                if action == "add":
                    scope = _quote_scope(quote, message)
                    cited_orders = _order_ids(scope)
                    quoted_order = _quoted_order(scope, kind) if order_id or _order_ids(quote) else ""
                    comparative = bool(_COMPARISON.search(scope) and cited_orders)
                    if quoted_order and _TARGET_CLARIFIER.search(scope):
                        action_words = _REQUEST_ACTIONS[kind]
                        scope = " ".join([scope, *(clause for clause in _CLAUSE.split(message)
                                                  if _COMPARISON.search(clause) and _order_ids(clause)
                                                  and action_words.search(clause))])
                    if comparative:
                        # Only an explicit clarification of the same action can
                        # select a target outside the cited comparison clause.
                        clarified = {_quoted_order(clause, kind) for clause in _CLAUSE.split(message)
                                     if _TARGET_CLARIFIER.search(clause)} - {""}
                        order_id = next(iter(clarified)) if len(clarified) == 1 else ""
                        quoted_order = order_id
                    elif kind != "modify_user_address" and len(cited_orders) > 1 and not quoted_order:
                        reason = "ambiguous_target"
                    elif reference_only or (cited_orders == {order_id} and not quoted_order):
                        order_id = quoted_order
                    elif quoted_order and order_id and quoted_order != order_id:
                        reason = "order_conflicts_with_quote"
                    order_id = order_id or quoted_order
                    goal_id = _goal_id(turn, index, kind)
                    reason = reason or ("duplicate" if goal_id in by_id else
                                        _add_conflict(peers, op, order_id, scope, turn))
                    if not reason and order_id and not quoted_order:
                        multiple = peers or sum(a == "add" and isinstance(o, dict) and o.get("kind") == kind
                                                for a, o in items[:MAX_OPS]) > 1
                        if multiple and (not _order_in(order_id, [message]) or len(_order_ids(message)) > 1):
                            reason = "ambiguous_target"
                    if not reason and comparative and not order_id:
                        clarification = "target"
                elif action == "link" and goal.get("order_id"):
                    if goal["order_id"] != order_id:
                        reason = "order_already_linked"
                elif action == "link" and any(_claim_owner(goal, g, order_id) for g in goals):
                    reason = "order_claimed_by_goal"
                elif action == "link" and reference_only:
                    reason = "ambiguous_target"
                elif action == "link" and _quoted_order(goal.get("quote") or "", kind) not in ("", order_id):
                    reason = "order_conflicts_with_quote"
                elif sum(g["kind"] == kind for g in goals) > 1 and not _target_matches(
                        goal, peers, _goal_positions(goals)[goal["id"]], message, previous_reply,
                        order_id, quote if action == "drop" else ""):
                    reason = "ambiguous_target"
        if reason:
            rejection = {"action": action, "op": op, "reason": reason}
            if action == "link":
                rejection.update(goal_id=op.get("id"), kind=goal["kind"] if goal else None,
                                 order_id=order_id or None)
            rejected.append(rejection)
            if reason in ("ambiguous_target", "order_already_linked", "order_claimed_by_goal", "order_conflicts_with_quote"):
                clarification = "target"
            elif reason == "ambiguous_add" and not clarification:
                clarification = "scope"
            continue
        if action == "add":
            goal = {"id": goal_id, "turn": turn, "kind": kind, "order_id": order_id or None,
                    "summary": str(op.get("summary") or "")[:160], "quote": quote[:240],
                    "status": "open", "after_event_id": int(after_event_id)}
            goals.append(goal)
            by_id[goal_id] = goal
            op = {**op, "order_id": goal["order_id"]}
        elif action == "drop":
            goal.update(status="dropped", ended_turn=turn, ended_after_event_id=after_event_id, end_quote=quote[:240])
        else:
            goal["order_id"] = order_id
        accepted.append({"action": action, "op": op})
    active = [g for g in goals if g["status"] in ACTIVE]
    for goal in active[:max(0, len(active) - MAX_ACTIVE)]:
        goal.update(status="expired", ended_turn=turn, ended_after_event_id=after_event_id)
    return {"plan": {**plan, "goals": goals}, "accepted": accepted, "rejected": rejected,
            "clarification": clarification}


def _event_kind(event: Dict[str, Any]) -> str:
    event_type = str(event.get("event_type") or "")
    if event_type == "return_requested":
        return "return"
    if event_type.endswith("_executed"):
        return str((event.get("payload") or {}).get("kind") or event_type[:-len("_executed")])
    return ""


def _claim_owner(goal: Dict[str, Any], peer: Dict[str, Any], order_id: str) -> bool:
    if peer is goal or peer.get("order_id") != order_id or peer["kind"] != goal["kind"]:
        return False
    if peer["status"] in ACTIVE:
        return True
    if peer["status"] == "done":
        event_id = peer.get("done_event_id")
        if event_id is not None:
            return event_id > (goal.get("after_event_id") or 0)
        return (peer.get("turn") or 0) >= (goal.get("turn") or 0)
    return False


def _record_candidates(goals: List[Dict[str, Any]], kind: Optional[str], order_id: str, *,
                       event_id: Optional[int] = None, prepared_turn: Optional[int] = None) -> List[Dict[str, Any]]:
    peers = [g for g in goals if g["kind"] == kind]
    # Older plans may still have a verified order in the quote but no order_id.
    orders = {g["id"]: g.get("order_id") or (_quoted_order(g.get("quote") or "", g["kind"]) if order_id else "")
              for g in peers}
    owners = [g for g in peers if order_id and orders[g["id"]] == order_id]
    if owners:
        peers = [g for g in owners if g["status"] in ACTIVE]
    else:
        peers = [g for g in peers if not orders[g["id"]] and g["status"] != "done"]

    plausible = []
    for goal in peers:
        quote = goal.get("quote") or ""
        if not owners and order_id in _order_ids(quote) and _reference_scope(quote):
            continue
        if event_id is not None:
            if event_id <= (goal.get("after_event_id") or 0):
                continue
            ended = goal.get("ended_after_event_id")
            if ended is not None and event_id > ended:
                continue
        if prepared_turn is not None:
            if prepared_turn < (goal.get("turn") or 0):
                continue
            if goal.get("ended_turn") is not None and prepared_turn > goal["ended_turn"]:
                continue
        plausible.append(goal)
    return plausible


def reconcile_withdrawals(plan: Dict[str, Any], pending: List[Dict[str, Any]],
                          events: List[Dict[str, Any]], turn: int) -> Dict[str, Any]:
    """Close only the goal unambiguously associated with a verified user withdrawal."""
    withdrawals = {
        event["op_id"]: event for event in events
        if event["event_type"].endswith("_cancelled")
        and (event.get("payload") or {}).get("reason") == "user_withdrawal"
    }
    if not withdrawals:
        return plan
    goals = [dict(goal) for goal in plan.get("goals") or []]
    for row in pending:
        event = withdrawals.get(row["op_id"])
        if event is None:
            continue
        order = normalize_order_id(row.get("order_id"))
        candidates = _record_candidates(goals, row["kind"], order, event_id=event["event_id"],
                                        prepared_turn=row["prepared_turn"])
        if len(candidates) == 1 and candidates[0]["status"] in ACTIVE:
            candidates[0].update(status="dropped", ended_turn=turn, ended_after_event_id=event["event_id"])
    return {**plan, "goals": goals}


def refresh(plan: Dict[str, Any], events: List[Dict[str, Any]], pending: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按订单和可唯一归属的业务记录更新状态，每条执行记录只认领一项。"""
    goals = [dict(g) for g in plan.get("goals") or []]
    claimed_ops = {g["done_op_id"] for g in goals if g.get("done_op_id")}
    claimed_events = {g["done_event_id"] for g in goals if g.get("done_event_id") is not None}
    displayed_turns = {(e.get("op_id"), e.get("order_id"), e["event_type"]): e["payload"].get("turn")
                       for e in events if e.get("op_id") and e["event_type"].endswith("_displayed")}
    operations = []
    for event in events:
        kind = _event_kind(event)
        op_id = event.get("op_id")
        event_id = int(event["event_id"])
        if not kind or event_id in claimed_events or op_id in claimed_ops:
            continue
        displayed_turn = displayed_turns.get((op_id, event.get("order_id"), f"{kind}_displayed"))
        operations.append((kind, event.get("order_id"), op_id, "executed", event_id, displayed_turn))
        claimed_events.add(event_id)
        if op_id:
            claimed_ops.add(op_id)
    operations.extend((p.get("kind"), p.get("order_id"), p.get("op_id"), p["status"], None, p.get("prepared_turn"))
                      for p in pending if p.get("status") in ("prepared", "displayed"))

    # Evaluate candidates against the same plan before assigning any record. A first
    # arrival cannot break a tie between different orders or same-kind requests.
    matches = []
    targets = {}
    for kind, order, op_id, state, event_id, operation_turn in operations:
        order = normalize_order_id(order)
        candidates = _record_candidates(goals, kind, order, event_id=event_id, prepared_turn=operation_turn)
        matches.append((candidates, kind, order, op_id, state, event_id))
        # Older records might belong to a since-withdrawn goal. They cannot claim
        # a live goal or make a separately identifiable later operation ambiguous.
        if all(g["status"] in ACTIVE for g in candidates):
            for goal in candidates:
                targets.setdefault(goal["id"], set()).add(order)

    waiting = set()
    for candidates, kind, order, op_id, state, event_id in matches:
        if len(candidates) == 1 and len(targets.get(candidates[0]["id"], ())) == 1:
            goal = candidates[0]
            if goal["status"] in ACTIVE:
                if event_id is None:
                    waiting.add(goal["id"])
                else:
                    goal.update(status="done", done_op_id=op_id, done_event_id=event_id, order_id=order or None)

    unmatched = []
    for candidates, kind, order, op_id, state, event_id in matches:
        if order and (len(candidates) > 1 or any(len(targets.get(g["id"], ())) > 1 for g in candidates)):
            candidate_ids = sorted(g["id"] for g in candidates if g["status"] in ACTIVE)
            if candidate_ids:
                unmatched.append({"kind": kind, "order_id": order, "op_id": op_id, "state": state,
                                  "event_id": event_id, "candidate_ids": candidate_ids})
    for goal in goals:
        if goal["status"] in ACTIVE:
            goal["status"] = "awaiting_confirmation" if goal["id"] in waiting else "open"
    updated = {**plan, "goals": goals}
    if unmatched:
        updated["unmatched_operations"] = unmatched
    else:
        updated.pop("unmatched_operations", None)
    return updated


def open_goals(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    nudged = set(plan.get("nudged") or [])
    return [{**g, "nudged": g["id"] in nudged} for g in plan.get("goals") or [] if g["status"] in ACTIVE]


def plan_view(plan: Dict[str, Any]) -> Dict[str, Any]:
    """为 Agent 提供任务及稳定的同类任务顺序。"""
    goals = plan.get("goals") or []
    positions = _goal_positions(goals)
    counts = Counter(g["kind"] for g in goals)
    rows = []
    for goal in goals:
        if goal["status"] in ACTIVE + ("done",):
            row = {key: goal.get(key) for key in ("id", "kind", "order_id", "summary", "status")}
            if counts[goal["kind"]] > 1:
                row["position"] = positions[goal["id"]]
            rows.append(row)
    return {"note": "Changes the customer asked for in this conversation. Status comes from the business records "
                    "(done = carried out, awaiting_confirmation = awaiting approval, open = no matched operation). "
                    "Unmatched operations are verified per order; do not guess their request IDs, claim they were "
                    "not prepared, or ask the customer to perform them again. Work "
                    "through open items one at a time and do not end or transfer while items you can handle remain "
                    "open. Ask for the order and request position when their relationship is unclear. "
                    "This is not authorization.",
            "items": rows, "unmatched_operations": plan.get("unmatched_operations") or []}


def _label(goal: Dict[str, Any], english: bool) -> str:
    label = _LABELS.get(goal["kind"], (goal["kind"], goal["kind"]))[0 if english else 1]
    if goal.get("order_id"):
        label += f" for order {goal['order_id']}" if english else f"（订单 {goal['order_id']}）"
    return label


def reminder(plan: Dict[str, Any], english: bool, turn: int, pending: List[Dict[str, Any]]) -> str:
    """执行结果被固定话术替换时，用确定性文字列出仍未完成的请求；不使用模型文本。"""
    shown_now = {(p.get("kind"), normalize_order_id(p.get("order_id"))) for p in pending
                 if int(p.get("prepared_turn") or 0) == turn}
    unresolved = {goal_id for row in plan.get("unmatched_operations", []) for goal_id in row["candidate_ids"]}
    lines = []
    for goal in plan.get("goals") or []:
        if goal["id"] in unresolved:
            continue
        if goal["status"] == "open":
            if goal.get("order_id") or goal["kind"] == "modify_user_address":
                state = "not prepared yet" if english else "尚未准备"
            else:
                state = "order not identified in the checklist" if english else "清单中尚未确定对应订单"
        elif goal["status"] == "awaiting_confirmation" and (goal["kind"], goal.get("order_id") or "") not in shown_now:
            state = "details shown earlier, awaiting your confirmation" if english else "此前已展示详情，仍待确认"
        else:
            continue
        lines.append(f"- {_label(goal, english)}: {state}")
    if not lines:
        return ""
    head = ("Still open from your earlier requests:" if english else "您此前提出、尚未完成的请求：")
    tail = ("Let me know if you would like to continue with them." if english else "如需继续办理，请告诉我。")
    return "\n".join([head, *lines, tail])


def unmatched_note(plan: Dict[str, Any], english: bool) -> str:
    states = {"executed": ("recorded as carried out", "已记录执行"),
              "prepared": ("details prepared", "详情已准备"),
              "displayed": ("details shown, awaiting confirmation", "已展示详情，等待确认")}
    lines = []
    for row in plan.get("unmatched_operations", []):
        label = _label(row, english)
        state = states[row["state"]][0 if english else 1]
        line = f"- {label}: {state}"
        if line not in lines:
            lines.append(line)
    if not lines:
        return ""
    head = ("I can verify these operations by order. Their links to the numbered requests are unverified:"
            if english else "以下操作可按订单核实，和清单中各编号请求的对应关系尚未核实：")
    return "\n".join([head, *lines])


def handoff_feedback(goals: List[Dict[str, Any]], english: bool) -> str:
    rows = "\n".join(f"- {g['id']} {g['kind']} {g.get('order_id') or ''} ({g['status']}): {g.get('summary', '')}"
                     for g in goals)
    if english:
        return ("[Checklist check by the system, not the customer] The transfer was not made. These requested "
                f"changes are still open:\n{rows}\nTransfer only when a request cannot be handled with your tools "
                "and policy. Tell the customer what you can still do for each open item (or why it cannot be "
                "done) and ask how they want to proceed. If they still want a human after that, you may transfer.")
    return ("[系统清单检查，不是用户消息] 本次未转人工。以下请求仍未完成：\n" + rows +
            "\n只有在工具与政策确实无法处理时才转人工。请向用户说明每项仍可如何办理（或为何不能办理）并询问如何继续；"
            "说明后用户仍要求人工，可以再转接。")


def valid_operations(ops: Any) -> bool:
    """Validate the model envelope before applying any proposed operation."""
    if not isinstance(ops, dict) or ops.keys() - {"add", "drop", "link", "clarify"}:
        return False
    fields = {"add": ("kind", "quote"), "drop": ("id", "quote"), "link": ("id", "order_id")}
    total = 0
    for action, required in fields.items():
        rows = ops.get(action, [])
        if not isinstance(rows, list):
            return False
        total += len(rows)
        if total > MAX_OPS:
            return False
        for row in rows:
            if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k].strip()
                                                for k in required):
                return False
            if "order_id" in row and row["order_id"] is not None and not isinstance(row["order_id"], str):
                return False
    clarify = ops.get("clarify")
    return clarify is None or (isinstance(clarify, dict) and clarify.get("reason") in ("scope", "target")
                               and isinstance(clarify.get("quote"), str) and bool(clarify["quote"].strip()))


def authorizes_write(plan: Dict[str, Any], kind: str, order_id: str) -> bool:
    goals = plan.get("goals") or []
    if kind == "modify_user_address":
        return sum(g["kind"] == kind and g["status"] in ACTIVE for g in goals) == 1
    if not order_id:
        return False
    # Reuse the target resolution used when matching verified business events.
    candidates = _record_candidates(goals, kind, order_id)
    if len(candidates) != 1 or candidates[0]["status"] not in ACTIVE:
        return False
    goal = candidates[0]
    return goal.get("order_id") == order_id


async def extract(client: Any, model: str, plan: Dict[str, Any], previous_reply: str, message: str,
                  max_tokens: int = 500) -> Optional[Dict[str, Any]]:
    """调用模型提出清单增量；失败返回 None（本轮不更新清单，不阻断对话）。"""
    from core.llm_utils import extract_text_content

    quotes = {g["id"]: g.get("quote", "") for g in plan.get("goals") or []}
    checklist = [{**row, "quote": quotes[row["id"]]} for row in plan_view(plan)["items"] if row["status"] in ACTIVE]
    payload = {"checklist": checklist, "previous_agent_message": str(previous_reply or "")[-1500:],
               "latest_customer_message": str(message or "")[:3000]}
    try:
        response = await client.messages.create(
            model=model, max_tokens=max_tokens, temperature=0.0, system=_SYSTEM,
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}])
        if getattr(response, "stop_reason", "end_turn") != "end_turn":
            return None
        text = extract_text_content(response.content)
        match = re.search(r"\{.*\}", text, re.S)
        ops = json.loads(match.group(0) if match else text)
        return ops if valid_operations(ops) else None
    except Exception as ex:
        from agents.agent_orchestrator import _stop_exception

        if _stop_exception(ex):
            raise
        logger.warning("请求清单抽取失败: %s", type(ex).__name__)
        return None


__all__ = ["KINDS", "empty_plan", "apply_ops", "refresh", "open_goals", "plan_view", "reminder",
           "handoff_feedback", "clarification_question", "extract"]
