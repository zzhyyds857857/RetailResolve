"""Web 控制台内置回放的元数据校验、路径约束与索引加载。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Collection, Dict, List, Literal, Optional

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, Field


class ReplayUsage(BaseModel):
    input_tokens: int = Field(ge=0)
    cache_read_input_tokens: int = Field(ge=0)
    cache_creation_input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class ReplayMetadata(BaseModel):
    provider: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$")
    model: str = Field(min_length=1, max_length=128)
    recorded_at: AwareDatetime
    git_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    mode: Literal["single", "multi"]
    status: Literal["success", "failure"]
    model_calls: int = Field(gt=0)
    cost_cny: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    capture: Optional[Literal["evaluation_trace"]] = None
    scenario: Optional[Literal["S12", "H09", "R1", "K4", "C16", "C18"]] = None
    usage: Optional[ReplayUsage] = None
    evidence_index_sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")


PUBLIC_REPLAYS = frozenset({
    "00-cancel-order-zh", "01-cancel-order", "02-return-item", "03-exchange-item",
    "04-update-address", "05-cancel-order-single-agent", "06-real-cancel-order-zh",
    "07-p5c-s12-multi", "08-p5c-h09-policy",
    "09-v120-r1-airpods-return", "10-v120-k4-hybrid-rag",
    "11-v180-c16-homepod-return", "12-v180-c18-ax55-hybrid-rag",
})


def replay_item(path: Path, source: str) -> Optional[Dict[str, Any]]:
    model_calls = set()
    provider_calls = set()
    response_models = set()
    requested_models = set()
    session = {}
    turns = set()
    outcomes = {}
    evaluated_turns = {}
    cost = None
    metadata = None
    manifest = path.with_suffix(".meta.json")
    if manifest.is_file():
        try:
            metadata = ReplayMetadata.model_validate_json(manifest.read_bytes())
        except (OSError, ValueError):
            pass

    digest = hashlib.sha256() if metadata else None
    try:
        with path.open("rb") as handle:
            for line in handle:
                if digest is not None:
                    digest.update(line)
                if not line.strip():
                    continue
                event = json.loads(line)
                if not isinstance(event, dict):
                    return None
                event_type = event.get("type")
                if event_type == "session":
                    session = event
                elif event_type == "turn_start":
                    turns.add(event.get("turn"))
                elif event_type in {"turn_end", "turn_error"}:
                    outcomes[event.get("turn")] = event_type == "turn_end" and event.get("success") is True
                    if "session_cost_cny" in event:
                        cost = event["session_cost_cny"]
                    if event.get("evaluation") is not None:
                        evaluated_turns[event.get("turn")] = event["evaluation"]
                elif event.get("kind") == "model":
                    data = event.get("data") or {}
                    if event_type == "start":
                        model_calls.add(event["id"])
                        if data.get("model"):
                            requested_models.add(data["model"])
                    if event_type == "end" and event.get("status") == "ok" and data.get("response_model"):
                        provider_calls.add(event["id"])
                        response_models.add(data["response_model"])
        modified = path.stat().st_mtime
    except (OSError, ValueError, TypeError, KeyError):
        return None

    if not session or not turns:
        return None
    item = {
        "source": source, "name": path.stem if source == "builtin" else path.parent.name,
        "turns": len(turns), "modified": modified, "mode": session.get("mode"),
    }
    if metadata and metadata.capture == "evaluation_trace":
        if (source != "builtin" or digest.hexdigest() != metadata.sha256
                or session.get("capture") != metadata.capture
                or metadata.scenario is None or metadata.usage is None
                or metadata.evidence_index_sha256 is None or metadata.mode != item["mode"]
                or cost != metadata.cost_cny or turns != outcomes.keys()
                or turns != evaluated_turns.keys() or model_calls
                or (metadata.status == "success" and not all(outcomes.values()))):
            return None
        totals = {key: 0 for key in ReplayUsage.model_fields}
        requests = 0
        try:
            for recorded in evaluated_turns.values():
                count = recorded["model_requests"]
                if type(count) is not int or count < 0:
                    return None
                requests += count
                for key, number in ReplayUsage.model_validate(recorded["usage"], strict=True).model_dump().items():
                    totals[key] += number
        except (TypeError, KeyError, ValueError):
            return None
        if requests != metadata.model_calls or totals != metadata.usage.model_dump():
            return None
        item.update(origin="real", metadata=metadata.model_dump(mode="json", exclude_none=True))
    elif requested_models == {"scripted-zh-demo"}:
        item["origin"] = "scripted"
    elif (metadata and digest.hexdigest() == metadata.sha256
          and metadata.mode == item["mode"] and provider_calls and provider_calls <= model_calls
          and response_models == {metadata.model} and metadata.model_calls == len(model_calls)
          and metadata.cost_cny == cost and turns == outcomes.keys()
          and (metadata.status != "success" or all(outcomes.values()))):
        item.update(origin="real", metadata=metadata.model_dump(mode="json", exclude_none=True))
    return item


def builtin_replay_path(name: str, *, builtin_dir: Path, public_replays: Collection[str] = PUBLIC_REPLAYS) -> Path:
    if name not in public_replays:
        raise HTTPException(404, "replay not found")
    path = builtin_dir / f"{name}.jsonl"
    if path.resolve().parent != builtin_dir.resolve() or path.is_symlink() or not path.is_file():
        raise HTTPException(404, "replay not found")
    return path


def builtin_replays(*, builtin_dir: Path, public_replays: Collection[str] = PUBLIC_REPLAYS) -> List[Dict[str, Any]]:
    items = []
    for name in sorted(public_replays):
        try:
            path = builtin_replay_path(name, builtin_dir=builtin_dir, public_replays=public_replays)
        except HTTPException:
            continue
        if item := replay_item(path, "builtin"):
            items.append(item)
    return items
