"""按需 Skill 的不变量：政策原文完整拆分、写工具须先加载绑定 Skill。"""
from types import SimpleNamespace

import pytest

from agents.agent_loop import LoopContext
from agents.retail_hooks import SkillGateHook
from agents.retail_tools import RETAIL_WRITE_TOOLS
from core.retail_skills import RetailSkillLibrary
from evaluation.harness import config as cfg

pytestmark = pytest.mark.skipif(not cfg.POLICY_PATH.exists(), reason="缺少 τ² retail 政策原文")


@pytest.fixture()
def library():
    return RetailSkillLibrary(cfg.POLICY_PATH.read_text(encoding="utf-8"))


EXPECTED_BINDINGS = {
    "cancel_pending_order": (("cancel_pending_order",), ("Cancel pending order",)),
    "exchange_delivered_order": (("exchange_delivered_order_items",), ("Exchange delivered order",)),
    "modify_pending_order": (
        ("modify_pending_order_items", "modify_pending_order_address", "modify_pending_order_payment"),
        ("Modify pending order",),
    ),
    # The default address is covered in the policy preamble and generic rules.
    "modify_user_address": (("modify_user_address",), ()),
    "return_delivered_order": (("return_delivered_order_items",), ("Return delivered order",)),
}


def test_catalog_loads_all_skills_with_their_exact_tool_and_policy_bindings(library):
    load_skill = library.tool_spec()
    assert set(load_skill.input_schema["properties"]["name"]["enum"]) == set(EXPECTED_BINDINGS)
    assert set(library.skills) == set(EXPECTED_BINDINGS)
    assert {tool for tools, _ in EXPECTED_BINDINGS.values() for tool in tools} == set(RETAIL_WRITE_TOOLS)
    for name, (tools, sections) in EXPECTED_BINDINGS.items():
        entry = library.skills[name]
        assert entry.tools == tools
        assert entry.policy_sections == sections
        result = load_skill.handler(None, {"name": name})
        assert result["success"] and result["skill"] == name
        assert result["tools"] == list(tools)
        assert result["policy_text"] == "".join(library.sections[title] for title in sections)
        assert result["playbook"] == entry.playbook and result["playbook"]
        for tool in tools:
            assert library.bound_skills(tool) == [name]


@pytest.mark.parametrize("language", ["zh", "en"])
def test_skill_loader_localizes_guidance_without_changing_the_payload(library, language):
    localized = RetailSkillLibrary(library.policy_text, language=language)
    spec = localized.tool_spec()
    assert spec.name == "load_skill"
    assert spec.input_schema == library.tool_spec().input_schema
    guidance = localized.base_policy()
    error = spec.handler(None, {"name": "missing"})
    assert set(error) == {"success", "error"} and error["success"] is False
    if language == "zh":
        assert "## 业务操作 Skill" in guidance
        assert "加载 Skill 不授予写权限" in guidance and "英文固定政策原文" in guidance
        assert spec.description.startswith("加载业务操作 Skill") and "也不授予写权限" in spec.description
        assert error["error"].startswith("未知 Skill。可用项：")
    else:
        assert "## Action skills" in guidance
        assert "does not authorize a write" in guidance and "original English policy" in guidance
        assert spec.description.startswith("Load an action skill")
        assert error["error"].startswith("Unknown skill. Available:")
    assert all(name in error["error"] for name in EXPECTED_BINDINGS)

    for name, skill in localized.skills.items():
        assert skill.description in guidance and any("\u4e00" <= char <= "\u9fff" for char in skill.description)
        result = spec.handler(None, {"name": name})
        assert set(result) == {"success", "skill", "tools", "policy_text", "playbook"}
        assert result == library.load(name)
        assert result["playbook"].startswith("# 操作指引\n")
        section = EXPECTED_BINDINGS[name][1]
        if section:
            start = library.policy_text.index(f"## {section[0]}\n")
            next_heading = library.policy_text.find("\n## ", start)
            end = next_heading + 1 if next_heading != -1 else len(library.policy_text)
            assert result["policy_text"] == library.policy_text[start:end]
        else:
            assert result["policy_text"] == ""


def test_policy_split_is_lossless(library):
    policy = cfg.POLICY_PATH.read_text(encoding="utf-8")
    base = library.base_policy()
    loaded = [library.load(name)["policy_text"] for name in library.skills]
    # 每个政策章节要么常驻，要么恰好属于一个 Skill；拼回去与原文一致。
    assert library.preamble + "".join(library.sections.values()) == policy
    for title, text in library.sections.items():
        hits = int(text.strip() in base) + sum(text.strip() in body for body in loaded)
        assert hits == 1, title


def test_write_tool_requires_loaded_skill(library):
    hook = SkillGateHook()
    req = SimpleNamespace(retail_skills=library, loaded_skills=[])
    ctx = LoopContext(req=req, agent=SimpleNamespace(language="en"), state={})
    for tool in RETAIL_WRITE_TOOLS:
        assert hook.pre_tool(ctx, tool, {}) is not None
    assert hook.pre_tool(ctx, "get_order_details", {}) is None
    hook.post_tool(ctx, "load_skill", {"name": "cancel_pending_order"}, library.load("cancel_pending_order"))
    assert hook.pre_tool(ctx, "cancel_pending_order", {}) is None
    assert hook.pre_tool(ctx, "return_delivered_order_items", {}) is not None
    # 之前轮次已加载（来自消息日志）同样有效。
    later = LoopContext(req=SimpleNamespace(retail_skills=library, loaded_skills=["return_delivered_order"]),
                        agent=SimpleNamespace(language="en"), state={})
    assert hook.pre_tool(later, "return_delivered_order_items", {}) is None
