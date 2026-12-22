"""Agent 共用的工具定义、参数校验和 RAG 工具。"""

from __future__ import annotations

from dataclasses import dataclass
import inspect
from typing import Any, Awaitable, Callable, Dict, List, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from agents.agent_orchestrator import Request


AgentToolHandler = Callable[["Request", Dict[str, Any]], Union[Any, Awaitable[Any]]]


@dataclass(frozen=True)
class AgentToolSpec:
    """Agent 可见工具的定义与处理函数。"""

    name: str
    description: str
    input_schema: Dict[str, Any]
    # 真正执行工具的函数
    handler: AgentToolHandler


def make_tool(
    name: str,
    description: str,
    properties: Dict[str, Any],
    handler: AgentToolHandler,
    required: Optional[List[str]] = None,
) -> AgentToolSpec:
    """按 JSON Schema 创建 Agent 工具。"""
    return AgentToolSpec(
        name=name,
        description=description,
        input_schema={
            "type": "object",
            "properties": properties,
            "required": required or [],
            "additionalProperties": False,
        },
        handler=handler,
    )


def validate_tool_input(
    spec: AgentToolSpec,
    args: Any,
    language: str = "zh",
) -> None:
    """按工具 Schema 严格校验参数；主程序与 MCP 工具端共用同一规则。

    只覆盖本项目的工具 Schema 子集：必填、未知字段、类型、数值范围与数组
    长度／元素类型。bool 不能冒充整数或数值。校验失败抛出 ValueError。
    """
    english = str(language).lower() == "en"

    def fail(zh: str, en: str) -> None:
        raise ValueError(en if english else zh)

    if not isinstance(args, dict):
        fail("工具参数必须是 JSON 对象", "Tool arguments must be a JSON object")
    schema = spec.input_schema
    for field_name in schema.get("required", []):
        if field_name not in args:
            fail(
                f"缺少必需参数: {field_name}",
                f"Missing required argument: {field_name}",
            )
    properties = schema.get("properties", {})
    unknown = set(args) - set(properties)
    if unknown and schema.get("additionalProperties") is False:
        fail(
            f"不允许的工具参数: {', '.join(sorted(unknown))}",
            f"Unsupported tool arguments: {', '.join(sorted(unknown))}",
        )
    type_map = {"string": str, "number": (int, float), "integer": int, "boolean": bool}
    for key, value in args.items():
        prop = properties.get(key, {})
        expected = prop.get("type")
        if expected in type_map:
            # bool 是 int 的子类，因此不能通过数值类型的校验。
            if isinstance(value, bool) and expected in ("integer", "number"):
                fail(
                    f"参数 {key} 类型错误，期望 {expected}",
                    f"Argument {key} has the wrong type; expected {expected}",
                )
            if not isinstance(value, type_map[expected]):
                fail(
                    f"参数 {key} 类型错误，期望 {expected}",
                    f"Argument {key} has the wrong type; expected {expected}",
                )
        if expected in ("integer", "number") and isinstance(value, (int, float)) and not isinstance(value, bool):
            minimum = prop.get("minimum")
            maximum = prop.get("maximum")
            if minimum is not None and value < minimum:
                fail(
                    f"参数 {key} 小于最小值 {minimum}",
                    f"Argument {key} is below the minimum {minimum}",
                )
            if maximum is not None and value > maximum:
                fail(
                    f"参数 {key} 大于最大值 {maximum}",
                    f"Argument {key} is above the maximum {maximum}",
                )
        if expected == "array":
            if not isinstance(value, list):
                fail(
                    f"参数 {key} 类型错误，期望 array",
                    f"Argument {key} has the wrong type; expected array",
                )
            min_items = prop.get("minItems")
            max_items = prop.get("maxItems")
            if min_items is not None and len(value) < int(min_items):
                fail(
                    f"参数 {key} 少于最少项数 {min_items}",
                    f"Argument {key} has fewer than {min_items} items",
                )
            if max_items is not None and len(value) > int(max_items):
                fail(
                    f"参数 {key} 超过最多项数 {max_items}",
                    f"Argument {key} has more than {max_items} items",
                )
            item_type = (prop.get("items") or {}).get("type")
            if item_type in type_map:
                for index, item in enumerate(value):
                    if (
                        isinstance(item, bool)
                        and item_type in ("integer", "number")
                    ) or not isinstance(item, type_map[item_type]):
                        fail(
                            f"参数 {key}[{index}] 类型错误，期望 {item_type}",
                            f"Argument {key}[{index}] has the wrong type; "
                            f"expected {item_type}",
                        )


def build_shared_rag_tools(
    tool_manager: Any,
    filter_for_request: Optional[Callable[[Request, Any], bool]] = None,
    expand_filtered_recall: bool = True,
    adaptive_plan=None,
    policy_gate: bool = False,
    original_query_override: Optional[str] = None,
) -> Dict[str, AgentToolSpec]:
    """构造所有 Agent 共用的 RAG 工具。

    filter_for_request 由业务提供，知识处理器在通道召回前过滤并于合并后复核；
    通用模式默认不传入。
    """

    async def search_knowledge_base(req: Request, args: Dict[str, Any]) -> Dict[str, Any]:
        adaptive = policy_gate or getattr(tool_manager, "retrieval_strategy", "") == "adaptive"
        query = str(req.message if adaptive else args.get("query") or req.message or "").strip()
        top_k = int(args.get("top_k", 5) or 5)
        if not query:
            return {"success": False, "error": "query 不能为空", "results": []}
        if tool_manager is None:
            return {"success": False, "error": "RAG 工具未初始化", "results": []}

        extra: Dict[str, Any] = {}
        effective_original = original_query_override or getattr(req, "message", None)
        if getattr(tool_manager, "retrieval_strategy", "relevance") != "relevance":
            extra["original_query"] = effective_original or req.message
            extra["coverage_context"] = getattr(req, "retail_support", None)
        elif (
            effective_original
            and "original_query" in inspect.signature(tool_manager.search_with_rewrite).parameters
        ):
            extra["original_query"] = effective_original
        if filter_for_request is not None:
            extra["item_filter"] = lambda item: filter_for_request(req, item)
            if not expand_filtered_recall:
                extra["expand_filtered_recall"] = False
        if adaptive and adaptive_plan is not None:
            extra["adaptive_plan"] = adaptive_plan
        if policy_gate:
            extra["policy_gate"] = True
        result = await tool_manager.search_with_rewrite(
            "knowledge_search",
            query,
            top_k=top_k,
            **extra,
        )
        degraded = bool(getattr(result, "degraded", False))
        if adaptive:
            import monitor.live_events as live_events
            details = result.diagnostics
            visible = {key: details[key] for key in (
                "strategy", "configured_strategy", "action", "rewrite_calls", "recall_calls", "rerank_calls",
                "rerank_candidates", "rerank_status", "initial_count", "candidate_count", "supplement_queries",
                "supplement_added", "evidence_status", "coverage_is_proxy", "fallback", "selected_missing",
                "recall_ms", "rerank_ms", "total_ms", "final_ids",
                "required_groups", "covered_groups", "required_missing",
            ) if key in details}
            visible["tool_query_differs"] = str(args.get("query") or "").strip() not in ("", query)
            live_events.emit("retrieval", "policy_evidence" if policy_gate else "adaptive_rag", **visible)
            return {"success": result.success, "results": result.data if result.success else [],
                    "reranked": result.reranked, "degraded": degraded, "retrieval": visible,
                    "error": result.error}
        if not getattr(result, "success", False):
            return {
                "success": False,
                "query": query,
                "error": getattr(result, "error", "知识库检索失败"),
                "results": [],
                "reranked": False,
                "degraded": degraded,
            }

        return {
            "success": True,
            "query": query,
            "top_k": top_k,
            "results": result.data,
            "reranked": bool(getattr(result, "reranked", False)),
            "degraded": degraded,
        }

    return {
        "search_knowledge_base": make_tool(
            "search_knowledge_base",
            "检索知识库并返回最相关的文档片段；可用于通用、技术、账单和升级场景。",
            {
                "query": {"type": "string", "description": "用户问题或检索关键词"},
                "top_k": {
                    "type": "integer",
                    "description": "返回结果条数",
                    "minimum": 1,
                    "maximum": 10,
                },
            },
            search_knowledge_base,
            required=["query"],
        )
    }
