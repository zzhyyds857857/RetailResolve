"""RR-CN-K2. Original structured troubleshooting corpus (192 rows) and model-scope coarse filter."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Optional

from mcp_tools.model_knowledge_data import CORPUS_ID, MODELS, SOURCES, build_rows

# Retained strictly for exact-template direct_public matching (public_pairing.py);
# RAG retrieval (applicable_rows) no longer prunes candidates by fault-keyword regexes.
SYMPTOMS = (
    {
        "配对": ("连不上", "配对失败", "无法连接", "连接不上", "蓝牙连不上", "连接失败", "怎么配对"),
        "单耳": ("一边没声音", "单耳无声", "左耳没声", "右耳没声", "只有一边响"),
        "充电": ("充不进电", "无法充电", "充电异常", "充不上电", "不充电", "充电盒没反应"),
        "通话降噪": ("降噪没效果", "降噪异常", "麦克风没声", "通话对方听不见", "收音不清", "通透模式异常"),
    },
    {
        "离线": ("离线", "断网了", "连不上无线网", "连不上wifi", "网络异常"),
        "无响应": ("没反应", "无响应", "不响应", "没有反应"),
        "隔空播放": ("隔空播放失败", "airplay连不上", "投屏没声音", "立体声配对失败", "搜不到隔空播放", "放不出声音"),
        "语音唤醒": ("siri没反应", "唤醒不了siri", "嘿siri不响应", "语音唤醒失败", "叫不醒siri", "siri听不见"),
    },
    {
        "掉线": ("wifi老断", "无线掉线", "总是掉线", "无线经常断开", "频繁断网"),
        "干扰": ("无线干扰", "wifi干扰", "无线信号弱", "信号太弱"),
        "管理页": ("打不开管理页", "进不去后台", "登录不了路由器", "管理界面打不开", "后台进不去", "进不去管理页面"),
        "网速慢": ("网速很慢", "无线测速慢", "wifi速度慢", "下载太慢", "跑不满宽带", "网速不达标"),
    },
)

# Detect unlisted sibling models so mixed known+unknown queries never leak known-model passages.
_UNLISTED_MODELS = (
    re.compile(r"(?<![a-z0-9])airpods\s*pro\s*(?!2(?![a-z0-9]))[a-z0-9]+", re.I),
    re.compile(r"(?<![a-z0-9])airpods\s*(?:max|(?!pro(?![a-z0-9])|4(?![a-z0-9]))[0-9]+)", re.I),
    re.compile(r"(?<![a-z0-9])homepod\s*(?!mini(?![a-z0-9])|2(?![a-z0-9]))[0-9]+", re.I),
    re.compile(r"(?<![a-z0-9])archer\s*(?:ax(?!55(?![a-z0-9])|73(?![a-z0-9]))[a-z0-9]+|(?:axe|be|c|a)[0-9]+)", re.I),
)

ROWS = build_rows()
_ROWS_BY_MODEL: dict[str, list[dict]] = {
    model: [r for r in ROWS if r["model"] == model] for model in MODELS
}


def corpus(original):
    rows = [r for r in original if r["scope"] == "earbuds_pairing"] + ROWS
    return rows, hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def _normalize_model_text(message: str) -> str:
    text = message.lower()
    for src, dst in (
        ("airpods pro 第二代", "airpods pro 2"),
        ("airpods pro第二代", "airpods pro 2"),
        ("airpods pro 2代", "airpods pro 2"),
        ("airpods pro2代", "airpods pro 2"),
        ("airpods 第4代", "airpods 4"),
        ("airpods第四代", "airpods 4"),
        ("airpods 4代", "airpods 4"),
        ("airpods4代", "airpods 4"),
        ("homepod 第二代", "homepod 2"),
        ("homepod第二代", "homepod 2"),
        ("homepod 2代", "homepod 2"),
        ("homepod2代", "homepod 2"),
        ("homepod 第一代", "homepod 1"),
        ("homepod第一代", "homepod 1"),
        ("homepod 第三代", "homepod 3"),
        ("homepod第三代", "homepod 3"),
    ):
        text = text.replace(src, dst)
    return text


def detect_single_model(message: str) -> Optional[str]:
    """Return the sole supported model mentioned in message, or None on missing/ambiguous/unlisted."""
    lowered = _normalize_model_text(message)
    if any(pattern.search(lowered) for pattern in _UNLISTED_MODELS):
        return None
    matched_models = []
    for model in MODELS:
        pattern = (
            r"(?<![a-z0-9])"
            + r"\s*".join(re.escape(part) for part in model.lower().split())
            + r"(?![a-z0-9])"
        )
        if re.search(pattern, lowered):
            matched_models.append(model)
    if len(matched_models) != 1:
        return None
    return matched_models[0]


def match(message: str):
    # Only a complete short public template question. Never guess from a partial SKU or RAG query.
    text = re.sub(r"[ ，,？?。！!]", "", _normalize_model_text(message))
    for i, model in enumerate(MODELS):
        for issue, phrases in SYMPTOMS[i // 2].items():
            if re.fullmatch(
                r"(?:你好)?(?:请问)?(?:我的)?"
                + model.lower().replace(" ", "")
                + "(?:"
                + "|".join(phrases)
                + r")(?:了)?(?:怎么办|怎么解决|怎么处理)?",
                text,
            ):
                return [r for r in _ROWS_BY_MODEL[model] if r["issue"] == issue]
    return []


def applicable_rows(message: str):
    """Coarse model-only scope filter for RR-CN-K2 (32 candidates per single supported model).

    Removes fault-keyword regex pruning so BM25 + Dense + RRF + Qwen3-Reranker perform
    genuine semantic/lexical discrimination across all sub-topics of the matched model,
    while preserving deterministic zero-leakage rejection for unlisted or ambiguous models.
    """
    model = detect_single_model(message)
    if model is None:
        return []
    return list(_ROWS_BY_MODEL[model])
