"""零售业务存储的纯辅助函数、异常定义与操作预览渲染。"""
from __future__ import annotations

import ast
import hashlib
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp_tools import retail_market as market


class RetailStoreError(RuntimeError):
    """种子、会话或数据库状态不允许继续。"""


class SupportStateError(RetailStoreError):
    """独立支持记录读写失败；不得因此回放已完成的业务写入。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _to_cents(value: Any) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as ex:
        raise RetailStoreError(f"无法解析金额: {value!r}") from ex
    if not amount.is_finite():
        raise RetailStoreError(f"金额不是有限数: {value!r}")
    return int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _fmt_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(int(cents))
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def _fmt_usd(cents: int, *, english: bool = True) -> str:
    """Render the original settlement unit, never convert currencies."""
    if market.CN:
        return f"{_fmt_cents(cents)} 元"
    sign = "-" if cents < 0 else ""
    cents = abs(int(cents))
    return f"{sign}${cents // 100:,}.{cents % 100:02d}" if english else f"{sign}{cents // 100}.{cents % 100:02d} 美元"


_LEGACY_PREVIEW_CURRENCY = re.compile(r"(?:价格 |余额 |差价：|预计申请金额：|退款金额：)[¥￥]\s*\d")


def normalize_order_id(raw: Any) -> str:
    value = str(raw or "").strip().replace("＃", "#")
    if not value:
        return ""
    if value.startswith("#"):
        return "#" + value[1:].strip().upper()
    if value.upper().startswith("W"):
        return "#" + value.upper()
    return value.upper()


def _payment_label(
    payment: Optional[Dict[str, Any]],
    payment_id: str,
    language: str = "zh",
) -> str:
    payment = payment or {}
    source = str(payment.get("source") or "").strip()
    english = str(language).lower() == "en"
    if source == "credit_card":
        brand = str(payment.get("brand") or ("credit card" if english else "信用卡"))
        last_four = str(payment.get("last_four") or "")
        if english:
            suffix = f" ending in {last_four}" if last_four else ""
            return f"credit card {brand}{suffix} ({payment_id})"
        suffix = f" 尾号 {last_four}" if last_four else ""
        return f"信用卡 {brand}{suffix}（{payment_id}）"
    if source == "paypal":
        return f"PayPal ({payment_id})" if english else f"PayPal（{payment_id}）"
    if source == "gift_card":
        balance = payment.get("balance")
        if english:
            suffix = f", balance {_fmt_usd(_to_cents(balance))}" if balance is not None else ""
            return f"gift card ({payment_id}{suffix})"
        suffix = f"，余额 {_fmt_usd(_to_cents(balance), english=False)}" if balance is not None else ""
        return f"礼品卡（{payment_id}{suffix}）"
    label = source or ("payment method" if english else "支付方式")
    return f"{label} ({payment_id})" if english else f"{label}（{payment_id}）"


def _options_text(options: Any, language: str = "zh") -> str:
    english = str(language).lower() == "en"
    if not isinstance(options, dict) or not options:
        return "no additional options" if english else "无额外选项"
    separator = ", " if english else "，"
    return separator.join(f"{key}: {value}" for key, value in options.items())


def render_action_display(
    language: str,
    kind: str,
    args: Dict[str, Any],
    order: Optional[Dict[str, Any]],
    user: Dict[str, Any],
    preview: Dict[str, Any],
    op_id: str,
) -> str:
    """服务端生成的完整待确认详情；模型必须原样展示，用户据此确认。"""
    english = str(language).lower() == "en"
    methods = user.get("payment_methods") or {}

    def method(payment_id: str) -> str:
        return _payment_label(methods.get(payment_id), payment_id, language)

    def item_line(item: Dict[str, Any]) -> str:
        return (
            f"- {item.get('name')} (item_id: {item.get('item_id')}, {_options_text(item.get('options'), 'en')}),"
            f" price {_fmt_usd(_to_cents(item.get('price')))}"
            if english
            else f"- {item.get('name')}（item_id: {item.get('item_id')}，{_options_text(item.get('options'))}），"
            f"价格 {_fmt_usd(_to_cents(item.get('price')), english=False)}"
        )

    def by_id(item_id: str) -> Dict[str, Any]:
        return next((i for i in (order or {}).get("items", []) if i.get("item_id") == item_id), {"item_id": item_id})

    def address(a: Dict[str, Any]) -> str:
        return ", ".join(str(a[f]) for f in ("address1", "address2", "city", "state", "zip", "country") if a.get(f))

    lines: List[str] = []
    if kind in {"return", "exchange", "modify_items"}:
        lines.append("Items:" if english else "商品：")
        lines += [item_line(by_id(i)) for i in args["item_ids"]]
    if kind in {"exchange", "modify_items"}:
        products = preview.get("new_items") or []
        lines.append("New items:" if english else "新商品：")
        lines += [item_line(i) for i in products]
        diff = preview.get("price_difference", 0)
        lines.append(
            (
                f"Price difference: {_fmt_usd(_to_cents(abs(diff)))} "
                + ("to pay" if diff > 0 else "to refund" if diff < 0 else "")
            )
            if english
            else f"差价：{_fmt_usd(_to_cents(abs(diff)), english=False)}"
            + ("（需补付）" if diff > 0 else "（将退还）" if diff < 0 else "")
        )
        lines.append(
            ("Payment method for the difference: " if english else "差价支付／退还方式：")
            + method(args["payment_method_id"])
        )
    if kind == "return":
        lines.append(
            (
                f"Estimated refund amount: {_fmt_usd(_to_cents(preview['refund_amount']))} "
                "(based on the order price; this is not a completed refund)"
            )
            if english
            else f"预计申请金额：{_fmt_usd(_to_cents(preview['refund_amount']), english=False)}（按订单成交价计算，不代表已到账）"
        )
        lines.append(("Refund destination: " if english else "退款去向：") + method(args["payment_method_id"]))
    if kind == "cancel":
        lines.append(("Reason: " if english else "取消原因：") + args["reason"])
        lines.append(
            (
                f"Refund amount: {_fmt_usd(_to_cents(preview['refund_amount']))} to the original payment methods"
                if english
                else f"退款金额：{_fmt_usd(_to_cents(preview['refund_amount']), english=False)}，退回原支付方式"
            )
        )
    if kind in {"modify_address", "modify_user_address"}:
        old = (order or {}).get("address") if kind == "modify_address" else user.get("address")
        lines.append(("Current address: " if english else "当前地址：") + address(old or {}))
        lines.append(("New address: " if english else "新地址：") + address(args))
    if kind == "modify_payment":
        current = (order or {}).get("payment_history", [{}])[0].get("payment_method_id", "")
        lines.append(("Current payment method: " if english else "当前支付方式：") + method(current))
        lines.append(("New payment method: " if english else "新支付方式：") + method(args["payment_method_id"]))
    titles = {
        "return": ("RETURN REQUEST DETAILS", "退货申请详情"),
        "exchange": ("EXCHANGE REQUEST DETAILS", "换货申请详情"),
        "cancel": ("ORDER CANCELLATION DETAILS", "取消订单详情"),
        "modify_items": ("ORDER ITEM CHANGE DETAILS", "修改订单商品详情"),
        "modify_address": ("ORDER ADDRESS CHANGE DETAILS", "修改订单地址详情"),
        "modify_payment": ("ORDER PAYMENT CHANGE DETAILS", "修改订单支付方式详情"),
        "modify_user_address": ("ACCOUNT ADDRESS CHANGE DETAILS", "修改账户默认地址详情"),
    }
    title = titles[kind][0 if english else 1]
    head = (
        [f"{title} (PENDING CONFIRMATION)", f"Operation ID: {op_id}"]
        if english
        else [f"【{title}（待确认）】", f"操作编号：{op_id}"]
    )
    if order is not None:
        head.append(
            (f"Order: {order['order_id']} (status: {order['status']})")
            if english
            else f"订单号：{order['order_id']}（状态：{order['status']}）"
        )
    tail = (
        'Nothing has been changed yet. Reply with an explicit confirmation, such as "Yes, please proceed", '
        "to carry out exactly these details."
        if english
        else "目前尚未做任何修改。请明确回复“确认，按这些办理”以按上述详情执行。"
    )
    return "\n".join(head + lines + [tail])


def safe_calculate(expression: str, language: str = "zh") -> Dict[str, Any]:
    """只计算金额所需的四则运算，不执行名称、属性或函数调用。"""
    english = str(language).lower() == "en"
    text = str(expression or "").strip()
    if not text:
        return {
            "success": False,
            "error": "expression cannot be empty" if english else "expression 不能为空",
        }
    if len(text) > 200:
        return {
            "success": False,
            "error": "expression is too long" if english else "expression 过长",
        }
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as ex:
        return {
            "success": False,
            "error": (
                f"Could not parse the expression: {ex.msg}"
                if english
                else f"表达式无法解析: {ex.msg}"
            ),
        }

    def evaluate(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
        ):
            left = evaluate(node.left)
            right = evaluate(node.right)
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            else:
                if right == 0:
                    raise ValueError(
                        "Cannot divide by 0" if english else "不能除以 0"
                    )
                result = left / right
            if abs(result) > Decimal("1000000000000"):
                raise ValueError(
                    "The result is outside the allowed range"
                    if english
                    else "结果超出允许范围"
                )
            return result
        raise ValueError(
            f"Unsupported expression node: {type(node).__name__}"
            if english
            else f"不允许的表达式节点: {type(node).__name__}"
        )

    try:
        value = evaluate(tree)
    except (ValueError, InvalidOperation) as ex:
        return {"success": False, "error": str(ex)}
    quantized = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "success": True,
        "expression": text,
        "result": f"{quantized:.2f}",
        "note": (
            "For arithmetic only; order amounts still come from "
            "get_order_details."
            if english
            else "仅用于金额计算；订单金额仍以 get_order_details 为准。"
        ),
    }
