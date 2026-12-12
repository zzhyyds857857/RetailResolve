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
    for amount in ("USD 18", "123.45 元", "¥1000"):
        findings = []
        assert amount not in _repair_currency(amount, {}, False, findings)
        assert findings


def test_wrong_environment(tmp_path):
    seed = tmp_path / "seed"
    seed.write_bytes(b"{}")
    with pytest.raises(ValueError):
        market.verify({"currency": "EUR"}, seed)
