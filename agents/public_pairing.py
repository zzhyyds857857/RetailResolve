"""Closed public context for the sandbox Wireless Earbuds FAQ (SUP.PAIR01–03)."""
import re
from mcp_tools import retail_market
from mcp_tools.model_knowledge import ROWS, match
from contextvars import ContextVar
from itertools import combinations

delivery = ContextVar("public_pairing_delivery", default=None)
QUESTIONS = {
    "Wireless Earbuds 蓝牙连接失败怎么办？": "蓝牙无法连接",
    "Wireless Earbuds 如何重新配对？": "重新配对",
}
# Only vetted public wording can be shown before the response guard runs.
TIPS = (
    "请先确认耳机已通电，目标设备已开启蓝牙。",
    "如果耳机已连接其他设备，请先断开，再尝试连接目标设备。",
    "如果仍有旧配对记录，请在蓝牙设置中忽略该记录，再重新搜索并配对。",
)


def model_request(context):
    if not retail_market.CN or not context.get("model_support"):
        return None
    message = context["request"].message
    if context["turn"] == 1:
        rows = match(message)
        if rows:
            return rows, "first"
        if re.fullmatch(r"(?:我的)?(?:耳机|智能音箱|路由器)(?:连不上|没反应|总掉线)(?:怎么办)?[？?]?", message):
            return [], "clarify"
        if re.fullmatch(r"(?:AirPods(?: Pro)? \d|HomePod mini|Archer AX\d+)(?:配对失败|电池坏了|无法充电|蓝牙连不上)[？?]?", message):
            return [], "missing"
        return None
    case = (context.get("support_record") or {}).get("model_case") or {}
    if case.get("turn") != context["turn"] - 1:
        return None
    rows = [r for r in ROWS if r["title"] == case["topic"] or f"{r['model']} {r['issue']}" == case["topic"]]
    if not rows or not case.get("suggested"):
        return None
    if re.fullmatch(r"(?:都试过了|都试了|全试过了)[，, ]?(?:还是不行|还是连不上|没用|没解决)[。！!]?", message):
        return rows, "tried"
    if message in ("下一步呢？", "还有别的办法吗？", "然后呢？"):
        return rows, "more"
    if message in ("第一步怎么做？", "第一步是什么意思？"):
        return rows, "explain"


def eligible(context, language):
    if (delivery.get() is None or context["pending_before"] or language != "zh"
            or context.get("support_blocked") or context.get("closed_confirmation")
            or context["request"].retail_citation_guard is not None):
        return False
    return (context["turn"] == 1 and context["request"].message in QUESTIONS
            or model_request(context) is not None)


async def model_answer(client, model, context, rows, kind):
    if kind == "clarify":
        return "请告诉我品牌和完整型号，方便核对适用的排障步骤。"
    if kind == "missing":
        return "目前没有核实到适用于该型号和故障的资料，请核对型号或查阅厂商支持页面。"
    tips = [row["content"] for row in rows]
    if kind == "first":
        topic = f"{rows[0]['model']} {rows[0]['issue']}"
        text = await select(client, model, topic, tips, 0)
    else:
        case = context["support_record"]["model_case"]
        if kind == "explain":
            text = "先只做这一项，完成后再看故障是否还在。\n" + tips[0]
        else:
            text = next((r["content"] for r in rows if r["evidence_id"] not in case["suggested"]),
                        "当前资料没有更多适用步骤。可以说明具体卡在哪一步，或告诉我是否需要咨询退货。")
    context["model_advice"] = (rows, kind, text)
    return text


def published_case(context, text):
    rows, kind, draft = context["model_advice"]
    if draft != text:
        return None
    prior = {} if kind == "first" else context["support_record"]["model_case"]
    suggested = list(prior.get("suggested", []))
    taken = suggested.copy() if kind == "tried" else prior.get("taken", [])
    for row in rows:
        if row["content"] in text.splitlines() and row["evidence_id"] not in suggested:
            suggested.append(row["evidence_id"])
    return dict(turn=context["turn"], topic=f"{rows[0]['model']} {rows[0]['issue']}", product_id=rows[0]["product_id"],
                source="direct_public", suggested=suggested, taken=taken,
                feedback="unresolved" if kind == "tried" else prior.get("feedback", ""))


async def answer(client, model, question):
    topic = QUESTIONS[question]
    return await select(client, model, "Wireless Earbuds：" + topic, TIPS, -1 if topic == "重新配对" else 0)


async def select(client, model, topic, tips, required):
    emit = delivery.get()
    choices = ["\n".join(group) for n in range(1, len(tips) + 1) for group in combinations(tips, n)
               if tips[required] in group]
    prefix = ""

    def preview(delta):
        nonlocal prefix
        prefix += delta
        if delta and any(option.startswith(prefix) for option in choices):
            emit(delta)

    await client.messages.stream_text(
        preview, model=model, max_tokens=320,
        system="从公开步骤中选择适用的步骤，保持顺序和原文，每行一步，不添加标题、编号或解释。" +
               ("必须包含最后一步。\n" if required == -1 else "必须包含第一步。\n") + "\n".join(tips),
        messages=[{"role": "user", "content": topic}],
    )
    return prefix if prefix in choices else choices[-1]
