"""RR-CN-K1. Original troubleshooting summaries, no manual redistribution."""
import hashlib
import json
import re

MODELS = ("AirPods 4", "AirPods Pro 2", "HomePod mini", "HomePod 2", "Archer AX55", "Archer AX73")
SOURCES = {
    "配对": "https://support.apple.com/en-us/118576",
    "单耳": "https://support.apple.com/zh-cn/100494",
    "离线": "https://support.apple.com/zh-cn/105031",
    "无响应": "https://support.apple.com/zh-cn/105031",
    "掉线": "https://www.tp-link.com/us/support/faq/722/",
    "干扰": "https://www.tp-link.com/us/support/faq/722/",
}
SYMPTOMS = (
    {"配对": ("连不上", "配对失败", "无法连接", "连接不上", "蓝牙连不上", "连接失败", "怎么配对"),
     "单耳": ("一边没声音", "单耳无声", "左耳没声", "右耳没声", "只有一边响")},
    {"离线": ("离线", "断网了", "连不上无线网", "连不上wifi", "网络异常"),
     "无响应": ("没反应", "无响应", "不响应", "没有反应")},
    {"掉线": ("wifi老断", "无线掉线", "总是掉线", "无线经常断开", "频繁断网"),
     "干扰": ("无线干扰", "wifi干扰", "无线信号弱", "信号太弱")},
)


def build_rows():
    rows = []
    for i, model in enumerate(MODELS):
        steps = (
            {"配对": ["请将两只耳机放回充电盒，确认两只都在充电，并打开设备蓝牙。",
                    "请在 iPhone 的控制中心查看音频输出列表，若有这副耳机，选中后播放音频测试。",
                    "仍连不上时，合盖等 15 秒再开盖，" + ("轻点两下充电盒正面，" if i == 0 else "按住充电盒背面的设置按钮，")
                    + "直到指示灯闪白，再靠近设备按提示配对。"],
             "单耳": ["确认充电盒有电，将两只耳机放入盒中充电 30 秒。",
                    "在 iPhone 旁打开盒盖，分别查看两只耳机的电量，再单独试听没有声音的那只。"]},
            {"离线": ["在 iPhone 的“家庭”中打开这台音箱，查看是否有网络提醒。",
                    "查看音箱的无线网络及信号强度，核对是否与 iPhone 连接同一个网络。"],
             "无响应": ["请先在“家庭”中查看这台音箱有没有提醒，按提醒检查。",
                       "仍无响应时，在音箱设置的“还原 HomePod”中选择“重新启动 HomePod”，不要移除配件。",
                       "如果没有重新启动选项，可将音箱断电后重新接通。"]},
            {"掉线": ["先核对电脑有线直连调制解调器时是否稳定，若不稳定，请先排查上游网络。",
                     "再用网线连接路由器测试。若有线也掉线，就不能只按无线故障处理。",
                     "若仅无线掉线且信号强，可尝试连接 5 GHz 网络。"],
             "干扰": ["仅无线不稳时，请让路由器远离微波炉和冰箱等干扰源。",
                     "若周围有多个无线网络且仅无线不稳，可以尝试更换无线信道。"]},
        )[i // 2]
        for j, (issue, tips) in enumerate(steps.items()):
            for k, content in enumerate(tips):
                key = f"RRCN.K1.M{i}F{j}S{k}"
                rows.append(dict(evidence_id=key, doc_id=f"RRCN.K1.M{i}", product_id=str(9800000100 + i),
                                 category=("无线耳机", "智能音箱", "家用路由器")[i // 2],
                                 brand="Apple" if i < 4 else "TP-Link", model=model,
                                 title=f"{model} {issue}", issue=issue, content=content, language="zh",
                                 scope="model_support", source_kind="official_summary", policy_release="RR-CN-K1",
                                 source_refs=[dict(source_id=key, path=SOURCES[issue], locator=model + " " + issue,
                                                   accessed="2026-12-12")]))
    return rows


ROWS = build_rows()


def corpus(original):
    rows = [r for r in original if r["scope"] == "earbuds_pairing"] + ROWS
    return rows, hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def match(message):
    # Only a complete public question. Never guess from a partial SKU or a rewritten query.
    text = re.sub(r"[ ，,？?。！!]", "", message.lower()).replace("homepod第二代", "homepod2")
    for i, model in enumerate(MODELS):
        for issue, phrases in SYMPTOMS[i // 2].items():
            if re.fullmatch(r"(?:你好)?(?:请问)?(?:我的)?" + model.lower().replace(" ", "")
                            + "(?:" + "|".join(phrases) + r")(?:了)?(?:怎么办|怎么解决|怎么处理)?", text):
                return [r for r in ROWS if r["model"] == model and r["issue"] == issue]
    return []


def applicable_rows(message):
    """Identify unambiguous RR-CN-K1 rows for search_knowledge_base applicability filtering."""
    exact = match(message)
    if exact:
        return exact
    lowered = message.lower().replace("homepod 第二代", "homepod 2").replace("homepod第二代", "homepod 2")
    matched_models = []
    for i, model in enumerate(MODELS):
        pattern = r"(?<![a-z0-9])" + r"\s*".join(re.escape(part) for part in model.lower().split()) + r"(?![a-z0-9])"
        if re.search(pattern, lowered):
            matched_models.append((i, model))
    if len(matched_models) != 1:
        return []
    idx, model = matched_models[0]
    compact = re.sub(r"[ ，,？?。！!]", "", lowered)
    matched_issues = [
        issue for issue, phrases in SYMPTOMS[idx // 2].items()
        if any(phrase in compact for phrase in phrases)
    ]
    if len(matched_issues) != 1:
        return []
    issue = matched_issues[0]
    return [r for r in ROWS if r["model"] == model and r["issue"] == issue]
