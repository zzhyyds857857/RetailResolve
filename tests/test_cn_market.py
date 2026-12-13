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
