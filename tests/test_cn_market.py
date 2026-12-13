"""Check offline contracts without switching an active server's currency."""
import pytest
from mcp_tools import retail_market as market
from mcp_tools.retail_domain import DomainError, _money_tree, apply_write
from agents.retail_response_guard import _repair_currency


def test_precision_and_currency(monkeypatch):
    monkeypatch.setattr(market, "CN", True)
    assert _money_tree({"balance": 3.01}) == {"balance": 301}
    with pytest.raises(DomainError):
        _money_tree({"price": 0.001})
    with pytest.raises(DomainError):
        apply_write("cancel", {}, {"currency": "USD"}, {}, {})
    for amount in ("USD 18", "123.45 元", "¥1000", "9.99 CNY"):
        findings = []
        assert amount not in _repair_currency(amount, {}, False, findings)
        assert findings


def test_wrong_environment(tmp_path):
    seed = tmp_path / "seed"
    seed.write_bytes(b"{}")
    with pytest.raises(ValueError):
        market.verify({"currency": "EUR"}, seed)


def test_closed_public_turn(monkeypatch):
    from types import SimpleNamespace
    from agents import public_pairing as public

    monkeypatch.setattr(market, "CN", True)
    token = public.delivery.set(lambda text: None)
    try:
        req = SimpleNamespace(message="", retail_citation_guard=None)
        ctx = dict(turn=1, model_support=True, request=req, pending_before=[])
        for text in ("AirPods Pro 2连接失败，退款呢", "AirPods Pro 2 连接失败 #W9800001",
                     "AirPods 4 配对失败 电话13800000000", "确认AirPods 4连不上",
                     "Archer AX550 无线掉线", "AirPods 4和AirPods Pro 2连不上"):
            req.message = text
            assert not public.eligible(ctx, "zh")
        req.message = "我的AirPods Pro 2 配对失败，怎么办？"
        assert public.eligible(ctx, "zh")
        assert not public.eligible(dict(ctx, pending_before=[{}]), "zh")
        rows, kind = public.model_request(ctx)
        text = rows[0]["content"]
        ctx["model_advice"] = (rows, kind, text)
        assert public.published_case(ctx, "changed") is None
        case = public.published_case(ctx, text)
        assert not case["taken"] and len(case["suggested"]) == 1
        req.message = "下一步呢？"
        assert not public.eligible(dict(ctx, turn=2), "zh")
        ctx.update(turn=2, support_record={"model_case": case})
        assert public.eligible(ctx, "zh")
        assert not public.eligible(dict(ctx, turn=3), "zh")
    finally:
        public.delivery.reset(token)


def test_cn_language_is_server_bound(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    pytest.importorskip("psycopg")
    pytest.importorskip("langgraph.checkpoint.postgres")
    from api.postgres_web import PostgresSessionManager

    monkeypatch.setattr(market, "CN", True)
    with pytest.raises(HTTPException) as error:
        asyncio.run(PostgresSessionManager.create(None, "multi", "en", profile="lite", principal=None, registry=None))
    assert error.value.status_code == 422


@pytest.mark.parametrize("quote", [
    "商品价格是 999 欧元。", "商品价格是 999 港元。", "商品价格是 GBP 999。", "商品价格是九百元。",
    "售价 888", "单价为三千五百块钱", "￥1,299.00", "商品价格是 123 CNY", "€99", "HKD 500",
])
def test_unsupported_quote(monkeypatch, quote):
    from agents.retail_response_guard import constrain_response

    monkeypatch.setattr(market, "CN", True)
    result = constrain_response(quote, traces=[], events=[], pending_before=[], pending_after=[],
                                turn=1, bound_user_id=None)
    assert result.record["candidate_text"] == quote
    assert result.record["findings"] and result.text != quote


def test_price_scope(monkeypatch):
    monkeypatch.setattr(market, "CN", True)
    item = {"item_id": "67890", "price": 1299}
    order = {"currency": "CNY", "items": [item]}
    orders = {"#W123": order, "#W456": {"currency": "CNY", "items": [dict(item, item_id="78901")]}}
    valid = "订单 #W123 商品 67890 单价为 1,299.00 元。"
    for line in (valid, "订单 #W123 商品 67890 价格：￥1299",
                 "AirPods 4、AirPods Pro 2、HomePod 2、Archer AX55，5GHz、Wi-Fi 6、30W、30 秒、5000mAh、3 个排障步骤"):
        assert _repair_currency(line, orders, False, []) == line
    for old, new in (("1,299", "1,298"), ("1,299", "12,99"), ("#W123", "#W1234"),
                     ("67890", "678901"), ("67890", "167890"), ("67890", "78901"),
                     ("#W123", "#W456 #W123"), ("67890", "67890 和 78901"), ("元", "欧元")):
        line = valid.replace(old, new)
        assert _repair_currency(line, orders, False, []) != line
    for invalid in (dict(order, items=[item, item]), dict(order, currency="USD"), {}):
        assert _repair_currency(valid, {"#W123": invalid}, False, []) != valid
