"""Offline Full check. Only query rewriting is scripted."""
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from redis import Redis
from agents.runtime_resources import PublicRetailResources
from agents.retail_runtime import MCPToolManager, _register_knowledge_tool
from agents.retail_tools import retail_v2_knowledge_tool
from api.web_console import web_runtime_config
from mcp_tools import retail_market

DEV = [("AirPods 4 连不上", 0, 0), ("AirPods Pro 2 单耳无声", 1, 1),
       ("HomePod mini 离线", 2, 0), ("HomePod 2 没反应", 3, 1),
       ("Archer AX55 无线掉线", 4, 0), ("Archer AX73 无线干扰", 5, 1)]
HELD = [("我的AirPods4只有一边响怎么办？", 0, 1), ("AirPods Pro 2蓝牙连不上", 1, 0),
        ("请问HomePod mini没有反应怎么办", 2, 1), ("HomePod 第二代断网了", 3, 0),
        ("Archer AX55 信号太弱", 4, 1), ("Archer AX73 WiFi老断", 5, 0)]


async def run():
    assert retail_market.CN and Redis.from_url(os.environ["REDIS_URL"]).ping()
    resources = PublicRetailResources()
    try:
        config = web_runtime_config(Path.cwd(), "multi", "zh", profile="full")
        public = await resources.acquire(config)
        from memory.conversation_memory import _MemoryEmbeddingFunction
        assert len(_MemoryEmbeddingFunction()(["耳机"])[0]) == 384
        scripted = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(
            content=[SimpleNamespace(type="text", text="[]")]))))
        manager = MCPToolManager(api_key="offline", model="scripted", client=scripted,
                                 reranker=public.reranker, retrieval_strategy="relevance")
        _register_knowledge_tool(manager, public.index)
        search = retail_v2_knowledge_tool(manager, True).public_product_handler
        for message, model, fault in DEV + HELD:
            expected = {f"RRCN.K1.M{model}F{fault}S{i}" for i in range((3, 2, 2, 3, 3, 2)[model]
                        if model % 2 == fault else (2, 3, 3, 2, 2, 3)[model])}
            result = await search(SimpleNamespace(message=message), {"query": message, "top_k": 5})
            ids = [r["evidence_id"] for r in result["results"]]
            print(message, ids, result["reranked"], result["degraded"])
            assert set(ids) == expected and not result["degraded"] and result["reranked"], result
            assert all(r["source_refs"] for r in result["results"])
        for message in ["AirPods Pro 3 配对失败", "HomePod mini 电池坏了", "耳机连不上"]:
            assert not (await search(SimpleNamespace(message=message), {"query": message}))["results"]
    finally:
        await resources.close()


if __name__ == "__main__":
    asyncio.run(run())
