"""Source-grounded requirements for a small set of public retail policy questions."""
from __future__ import annotations

from dataclasses import dataclass
import re

_RULE = re.compile(r"政策|规则|资格|限制|条件|什么情况|怎么退|怎样退|怎么办理|能否|能不能|可不可以|(?:可以|能)退货吗")
_PROCEED = re.compile(r"(?:请|帮我|现在|直接|就|马上).{0,4}(?:提交|办理退货|申请退货|取消订单|发起退货)|按.{0,6}(?:预览|详情).{0,5}(?:执行|办理)")
_EXPLICIT_WRITE = re.compile(
    r"(?:请|帮我|给我|替我|我要|我想|现在|直接|马上).{0,28}"
    r"(?:(?:准备|生成|展示|看(?:一下)?|给.{0,4}看).{0,8}(?:退货|换货|取消|修改|改单)(?:预览|详情|申请)?"
    r"|申请退货|办理退货|发起退货|提交退货|退掉|办理换货|申请换货|换成|取消订单|取消.{0,12}订单"
    r"|修改.{0,14}(?:地址|支付方式|付款方式|商品))"
    r"|按.{0,10}(?:预览|详情).{0,8}(?:执行|办理|提交|取消|退货|换货|修改)"
    r"|(?:确认|同意).{0,10}(?:取消|退货|换货|修改|提交|按上面|按上述|办理)"
    r"|\b(?:please|i want to|i'd like to|help me)\b[^.!?]{0,40}\b(?:return|exchange|cancel|modify)\b"
    r"|\bconfirm\b[^.!?]{0,20}\b(?:return|exchange|cancel|modify|submission)\b",
    re.I,
)
_CONTINUE = re.compile(r"(?:先|还要|继续).{0,4}(?:排查|试一下|尝试)")
_METHOD = re.compile(r"(?:退款|退回|收款)(?:去向|方式|到哪|去哪|退哪)|(?:原路|原支付|礼品卡|银行卡).{0,12}(?:退|退款)")
_EXT = re.compile(r"(?:到账|到银行卡|银行.{0,6}(?:收到|入账)|实际结算|结算时间)")
_AMOUNT = re.compile(r"(?:退款|退货).{0,8}(?:金额|多少钱|退多少)|预计.{0,4}(?:金额|退款)")
_LIVE = re.compile(r"本单|这笔|这单|我的订单|订单\s*#?W\d{7}|实际状态", re.I)
_CONFIRMATION = re.compile(r"确认|同意|预览|提交前")
_SPECIFIC_ASSERTION = re.compile(
    r"(?:这[笔单]|本单|该订单|这笔订单).{0,16}(?:符合.{0,5}(?:退货|退款|取消)|已获批|可以退货|可以取消)"
    r"|(?:已(?:经)?证实|已(?:经)?核实|已经|一定|肯定|保证|必定|承诺).{0,24}(?:已到账|到账|到银行卡|银行收到)"
    r"|(?:退款|款项|钱).{0,16}(?:今天|明天|今晚|\d+[个天日小时工作]+).{0,10}(?:到账|到银行卡)"
    r"|(?:已处理|processed|任何订单|所有订单).{0,10}(?:都能|均可|可直接|可以|也能)(?:退货|取消)", re.I,
)
_NEGATED = re.compile(r"尚未|未核实|未确认|无法|不能|并不|不代表|不保证|不可|不可以")


@dataclass(frozen=True)
class EvidenceGroup:
    key: str
    ids: frozenset[str]
    query: str = ""
    statement: str = ""


def _group(key, ids, query, statement):
    return EvidenceGroup(key, frozenset("RRV2." + eid for eid in ids.split()), query, statement)


RETURN = _group("return_conditions", "POL.RETURN", "已送达订单 退货条件 本人订单 待退商品",
                "只有已送达的订单可按退货流程办理，需核实本人订单和拟退商品。")
DESTINATION = _group("return_destination", "POL.RETURN_DEST FAQ.PAYMENT_SCOPE", "退货退款去向 原支付方式 本人已有礼品卡",
                     "退款去向可选原付款方式或本人已有礼品卡。")
CONFIRM = _group("confirmation", "POL.CONFIRM FAQ.PREVIEW_CHANGE", "退货取消 展示新预览 后续明确同意 交易确认",
                 "需要先展示待确认详情，再由你在后续消息中明确确认。")
SUPPORT = _group("support_boundary", "SUP.LIMITS", "无线耳机蓝牙排障失败 不授予退货资格 支持范围",
                 "排障失败本身无法证明这笔订单有退货资格。")
CANCEL = _group("cancel_conditions", "POL.CANCEL", "待处理 pending 订单取消 条件 原因",
                "只有待处理（pending）订单可取消，需核对订单及取消原因。")
AMOUNT = _group("refund_estimate", "FAQ.AMOUNT", "退货预估退款 所选订单条目 成交价 核实",
                "预估退款根据所选订单条目的成交价和数量核算，具体金额需经订单工具核实。")
ORDER = EvidenceGroup("order_facts", frozenset())
PRODUCT_FACTS = EvidenceGroup("product_facts", frozenset())


def has_explicit_write_intent(text):
    """Detect whether the message explicitly requests or confirms a transactional write."""
    return bool(_PROCEED.search(text) or _EXPLICIT_WRITE.search(text))


def policy_topic(text):
    """Classify bounded policy explanations without deriving permission from phrasing."""
    if _EXT.search(text) and re.search(r"退款|退货|预览|款|钱", text):
        return "external_refund"
    if _PROCEED.search(text):
        return ""
    if _METHOD.search(text):
        return "return_method"
    if _AMOUNT.search(text):
        return "actual_amount" if _LIVE.search(text) else "refund_estimate"
    if "取消" in text and (_RULE.search(text) or _CONFIRMATION.search(text)):
        return "cancel"
    if re.search(r"退货|退换|退款",text) and (_RULE.search(text) or _CONFIRMATION.search(text)):
        if _CONTINUE.search(text) and not re.search(r"规则|条件|资格", text):
            return ""
        return "return"
    return ""


def public_policy_topic(text):
    """Recognize an explanation, preserving explicit mixed or transactional requests."""
    if re.search(r"(?:请|帮我|给我|替我|我要|我想|现在|直接)\s*(?:准备|生成|展示|提交|办理|申请|取消|退掉|撤回|换货)", text):
        return ""
    if not re.search(r"[?？]|条件|规则|政策|资格|是什么|有哪些|怎么|如何|能否|是否|可以吗|可不可以", text):
        return ""
    topic = policy_topic(text)
    return topic if topic in {"return", "return_method", "refund_estimate", "cancel"} else ""


def needs_order_facts(text, topic):
    return topic in {"return", "cancel"} and bool(_LIVE.search(text))


def requirements(topic, *, pairing=False, products=(), catalog=False, live=False, product_live=False):
    policy = {
        "return": (RETURN, DESTINATION, CONFIRM),
        "return_method": (DESTINATION,),
        "cancel": (CANCEL, CONFIRM),
        "refund_estimate": (AMOUNT,),
        "external_refund": (ORDER,),
        "actual_amount": (ORDER,),
    }.get(topic, ())
    if pairing and topic in {"return", "return_method"}:
        policy += (SUPPORT,)
    if catalog:
        policy += tuple(EvidenceGroup("product_" + pid, frozenset({"RRV2.CAT." + pid}), pid)
                        for pid in sorted(products))
    if live and ORDER not in policy:
        policy += (ORDER,)
    if product_live:
        policy += (PRODUCT_FACTS,)
    return policy


def unmet(groups, ids):
    return tuple(group for group in groups if not group.ids.intersection(ids))


def risky_unverified_claim(text):
    return any(_SPECIFIC_ASSERTION.search(clause) and not _NEGATED.search(clause)
               for clause in re.split(r"[。；！？,\n，.!?;]", text))


def ground_policy(topic, allowed, *, pairing=False):
    if topic in {"external_refund", "actual_amount"}:
        return None
    groups = requirements(topic, pairing=pairing)
    if not groups:
        return None
    statements = []
    for group in groups:
        available = sorted(group.ids.intersection(allowed))
        if available:
            statements.append(f"{group.statement} [{available[0]}]")
    if not statements:
        return "现有可用资料不足以解释该流程或核实这笔订单的资格。"
    if len(statements) < len(groups):
        statements.append("其他条件缺少可核实资料。")
    if topic in {"return", "return_method", "cancel"}:
        statements.append("具体订单是否适用，仍需通过授权业务工具核实。")
    return "\n".join(statements)
