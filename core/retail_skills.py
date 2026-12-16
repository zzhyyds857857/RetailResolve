"""零售业务 Skill 的渐进式加载。

固定政策按章节拆分：通用规则（身份、领域说明、通用动作规则）常驻 system prompt，
各业务动作的政策原文章节与项目编写的操作要点组成 Skill，提示词只列出名称与一句话说明，
Agent 需要时调用 load_skill 取回正文。每个 Skill 绑定其写工具；钩子要求先加载对应
Skill 才能调用绑定的写工具，保证执行前读过该动作的政策原文。政策原文逐字保留，只是
分处两处；Skill 不能授权写入，确认仍由服务端判定。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from agents.tools import AgentToolSpec

SKILL_TOOL = "load_skill"
_DEFAULT_DIR = Path(__file__).resolve().parent.parent / "skills"
_MARKER = "retail_on_demand"


@dataclass(frozen=True)
class RetailSkill:
    name: str
    description: str
    tools: Tuple[str, ...]
    policy_sections: Tuple[str, ...]
    playbook: str


def _split_policy(policy: str) -> Tuple[str, Dict[str, str]]:
    """按二级标题切分政策；返回（标题前的序言，{标题: 含子标题的原文}）。"""
    parts = re.split(r"(?m)^(?=## )", policy)
    preamble, sections = parts[0], {}
    for part in parts[1:]:
        title = part.splitlines()[0][3:].strip()
        sections[title] = part
    return preamble, sections


def split_front_matter(raw: str) -> Tuple[Dict[str, Any], str]:
    """解析 Markdown 文件顶部的简单 front matter（不引入 PyYAML 依赖）。"""
    text = raw.lstrip()
    if not text.startswith("---"):
        return {}, raw
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw
    meta: Dict[str, Any] = {}
    end_idx: Optional[int] = None
    for idx, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end_idx = idx
            break
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip().strip("\"'")
    if end_idx is None:
        return {}, raw
    return meta, "\n".join(lines[end_idx + 1:])


class RetailSkillLibrary:
    def __init__(self, policy_text: str, root_dir: Optional[Path] = None, *, language: str = "zh"):
        self.policy_text = policy_text
        self._english = language == "en"
        self.preamble, self.sections = _split_policy(policy_text)
        skills: Dict[str, RetailSkill] = {}
        for path in sorted(Path(root_dir or _DEFAULT_DIR).glob("*/SKILL.md")):
            meta, body = split_front_matter(path.read_text(encoding="utf-8"))
            if meta.get("agents") != _MARKER or str(meta.get("enabled", "true")).lower() == "false":
                continue
            wanted = tuple(s.strip() for s in str(meta.get("policy_sections") or "").split(",") if s.strip())
            missing = [s for s in wanted if s not in self.sections]
            if missing:
                raise ValueError(f"Skill {meta['name']} 引用了政策中不存在的章节: {missing}")
            skills[meta["name"]] = RetailSkill(
                name=meta["name"], description=meta.get("description", ""),
                tools=tuple(t.strip() for t in str(meta.get("tools") or "").split(",") if t.strip()),
                policy_sections=wanted, playbook=body.strip())
        if not skills:
            raise ValueError("未找到零售按需 Skill")
        self.skills = skills
        claimed = {s for skill in skills.values() for s in skill.policy_sections}
        # 未被任何 Skill 认领的章节常驻；认领章节只在加载后出现。
        self.base_sections = [title for title in self.sections if title not in claimed]

    def summary(self) -> Dict[str, Any]:
        return {
            "mode": "on_demand",
            "count": len(self.skills),
            "skills": [
                {"name": skill.name, "description": skill.description, "tools": list(skill.tools)}
                for skill in self.skills.values()
            ],
            "errors": [],
        }

    def bound_skills(self, tool: str) -> List[str]:
        return [s.name for s in self.skills.values() if tool in s.tools]

    def base_policy(self) -> str:
        """常驻部分由政策序言、未认领章节原文和操作目录组成。"""
        body = self.preamble + "".join(self.sections[t] for t in self.base_sections)
        tool_label = "tools" if self._english else "工具"
        catalog = "\n".join(
            f"- {skill.name}: {skill.description} ({tool_label}: {', '.join(skill.tools)})"
            for skill in self.skills.values()
        )
        if self._english:
            heading = "Action skills"
            guidance = (
                f"Before preparing an action, call {SKILL_TOOL} with the corresponding skill name "
                "to read the original English policy and the Chinese playbook. The bound write tool "
                "is unavailable until its skill has been loaded in this conversation. Loading a skill "
                "does not authorize a write. The server still verifies identity, ownership and confirmation."
            )
        else:
            heading = "业务操作 Skill"
            guidance = (
                f"准备操作前，先调用 {SKILL_TOOL} 并传入对应的 Skill 名称，"
                "阅读英文固定政策原文与中文操作指引。当前会话未加载对应 Skill 时，绑定的写工具会被拒绝。"
                "加载 Skill 不授予写权限，身份、归属和确认仍由服务端核验。"
            )
        return f"{body.rstrip()}\n\n## {heading}\n\n{guidance}\n\n{catalog}\n"

    def load(self, name: str) -> Dict[str, Any]:
        skill = self.skills.get(str(name or "").strip())
        if skill is None:
            available = ", ".join(self.skills)
            error = f"Unknown skill. Available: {available}" if self._english else f"未知 Skill。可用项：{available}"
            return {"success": False, "error": error}
        policy = "".join(self.sections[t] for t in skill.policy_sections)
        return {"success": True, "skill": skill.name, "tools": list(skill.tools),
                "policy_text": policy, "playbook": skill.playbook}

    def tool_spec(self) -> AgentToolSpec:
        def handler(req: Any, args: Dict[str, Any]) -> Dict[str, Any]:
            return self.load(args.get("name", ""))

        description = (
            "Load an action skill. Returns the original English policy and the Chinese playbook. "
            "Call it before preparing the action. Loading is read-only and does not authorize writes."
            if self._english else
            "加载业务操作 Skill，返回对应的英文固定政策原文与中文操作指引。"
            "准备操作前先调用。加载只读，不修改数据，也不授予写权限。"
        )
        return AgentToolSpec(
            name=SKILL_TOOL,
            description=description,
            input_schema={"type": "object", "properties": {"name": {"type": "string", "enum": list(self.skills),
                                                                    "description": "Skill name"}},
                          "required": ["name"]},
            handler=handler,
        )
