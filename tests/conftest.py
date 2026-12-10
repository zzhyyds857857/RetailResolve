"""离线测试不读取项目根目录的 .env，必要配置由测试显式注入。"""
from __future__ import annotations

import dotenv
import pytest

# 阻止测试导入 api.main 等模块时自动加载本地密钥或运行配置。
dotenv.load_dotenv = lambda *args, **kwargs: False


@pytest.fixture(autouse=True)
def isolate_semantic_encoder(monkeypatch):
    """普通Fake回归不加载真实Qwen；语义用例自行开启或清除覆盖。"""
    monkeypatch.setenv("RETAIL_SEMANTIC_ROUTING", "false")


@pytest.fixture(autouse=True)
def isolate_auth_config(tmp_path, monkeypatch):
    monkeypatch.setenv("RETAIL_AUTH_DB", str(tmp_path / "auth.sqlite"))
    monkeypatch.delenv("RETAIL_AUTH_ORIGIN", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)


@pytest.fixture
def authorize_http():
    """Authenticate old business regressions without tying them to cookie mechanics."""
    from secrets import token_urlsafe

    def authorize(client, app, *customers, role="admin"):
        auth = app.state.auth
        name, password = token_urlsafe(12), token_urlsafe(24)
        auth.create_account(name, password, role, list(customers))
        token = auth.login(name, password, "regression", "bearer")
        client.headers["Authorization"] = "Bearer " + token

    return authorize
