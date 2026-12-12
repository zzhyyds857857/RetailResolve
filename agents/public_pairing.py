"""Closed public context for the sandbox Wireless Earbuds FAQ (SUP.PAIR01–03)."""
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


def eligible(context, language):
    return (delivery.get() is not None and context["turn"] == 1
            and not context["pending_before"] and language == "zh"
            and context["request"].message in QUESTIONS
            and context["request"].retail_citation_guard is None)


async def answer(client, model, question):
    topic = QUESTIONS[question]
    emit = delivery.get()
    # The model selects applicable steps, not arbitrary text. Require PAIR03 for re-pairing.
    choices = ["\n".join(group) for n in range(1, len(TIPS) + 1) for group in combinations(TIPS, n)
               if TIPS[-1 if topic == "重新配对" else 0] in group]
    prefix = ""

    def preview(delta):
        nonlocal prefix
        prefix += delta
        if delta and any(option.startswith(prefix) for option in choices):
            emit(delta)

    await client.messages.stream_text(
        preview, model=model, max_tokens=320,
        system="从公开步骤中选择适用的步骤，保持顺序和原文，每行一步，不添加标题、编号或解释。"
               "连接失败必须包含第一步，重新配对必须包含最后一步。\n" + "\n".join(TIPS),
        messages=[{"role": "user", "content": "Wireless Earbuds：" + topic}],
    )
    return prefix if prefix in choices else choices[-1]
