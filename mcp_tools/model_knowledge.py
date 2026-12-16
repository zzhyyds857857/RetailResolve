"""RR-CN-K1. Original troubleshooting summaries, no manual redistribution."""
import hashlib
import json
import re

MODELS = ("AirPods 4", "AirPods Pro 2", "HomePod mini", "HomePod 2", "Archer AX55", "Archer AX73")
SOURCES = {
    "配对": "https://support.apple.com/en-us/118576",
    "单耳": "https://support.apple.com/zh-cn/100494",
    "充电": "https://support.apple.com/zh-cn/102620",
    "通话降噪": "https://support.apple.com/zh-cn/102670",
    "离线": "https://support.apple.com/zh-cn/105031",
    "无响应": "https://support.apple.com/zh-cn/105031",
    "隔空播放": "https://support.apple.com/zh-cn/102661",
    "语音唤醒": "https://support.apple.com/zh-cn/105031",
    "掉线": "https://www.tp-link.com/us/support/faq/722/",
    "干扰": "https://www.tp-link.com/us/support/faq/722/",
    "管理页": "https://www.tp-link.com/us/support/faq/87/",
    "网速慢": "https://www.tp-link.com/us/support/faq/2170/",
}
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


def build_rows():
    rows = []
    for i, model in enumerate(MODELS):
        steps = (
            {
                "配对": [
                    "请将两只耳机放回充电盒，确认两只都在充电，并打开设备蓝牙。",
                    "请在 iPhone 的控制中心查看音频输出列表，若有这副耳机，选中后播放音频测试。",
                    "仍连不上时，合盖等 15 秒再开盖，" + ("轻点两下充电盒正面，" if i == 0 else "按住充电盒背面的设置按钮，")
                    + "直到指示灯闪白，再靠近设备按提示配对。",
                ],
                "单耳": [
                    "确认充电盒有电，将两只耳机放入盒中充电 30 秒。",
                    "在 iPhone 旁打开盒盖，分别查看两只耳机的电量，再单独试听没有声音的那只。",
                ],
                "充电": [
                    "先确认充电线与电源适配器工作正常，接通电源后观察充电盒指示灯是否亮起。",
                    "检查两只耳机柄部底部与充电盒内部金属触点是否有灰尘或异物，使用干软布轻拭后重新放回。",
                    "合盖充电至少 15 分钟后在 iPhone 旁开盖查看电池组件显示；若仍无电量显示，资料无法判断是否为硬件故障。",
                ],
                "通话降噪": [
                    ("请先核对这副 AirPods 4 是否为主动降噪款（标准款不含主动降噪功能），再在 iPhone 蓝牙设置中查看麦克风切换选项。"
                     if i == 0 else
                     "请在 iPhone 蓝牙设置中检查 AirPods Pro 2 的噪声控制模式（降噪／通透／关闭）及麦克风自动切换设置。"),
                    ("通话收音不清时，在蓝牙设置中临时将麦克风固定为左耳或右耳分别测试，确认是否仅单侧异常。"
                     if i == 0 else
                     "可在蓝牙设置中运行耳塞贴合度测试，并确认耳塞尺寸贴合、听筒与麦克风网罩未被遮挡。"),
                    "先在安静环境下录制一段语音备忘录排除通话网络干扰；若仍异常，公开资料不包含固件或硬件维修结论。",
                ],
            },
            {
                "离线": [
                    "在 iPhone 的“家庭”中打开这台音箱，查看是否有网络提醒。",
                    "查看音箱的无线网络及信号强度，核对是否与 iPhone 连接同一个网络。",
                ],
                "无响应": [
                    "请先在“家庭”中查看这台音箱有没有提醒，按提醒检查。",
                    "仍无响应时，在音箱设置的“还原 HomePod”中选择“重新启动 HomePod”，不要移除配件。",
                    "如果没有重新启动选项，可将音箱断电后重新接通。",
                ],
                "隔空播放": [
                    "确认 iPhone 与这台音箱连接在同一个局域网无线网络，且未开启会隔离局域网的代理或访客网络。",
                    "在“家庭”App 的家庭设置中检查“允许扬声器与电视访问”权限，确认当前设备在允许范围内。",
                    "切换一次控制中心的隔空播放目标或重启播放应用后重试；若组立体声失败，请确认两台音箱为同一型号且位于同一房间。",
                ],
                "语音唤醒": [
                    "在“家庭”App 中打开这台音箱设置，确认“用‘嘿 Siri’唤醒”或“听取语音唤醒”开关处于开启状态。",
                    "长按音箱顶部触控面测试是否能唤出 Siri，以区分语音唤醒异常与网络连接异常。",
                    "检查环境噪声与音箱无线信号强度；若长按顶部同样无任何提示音，请按无响应流程排查且不要擅自判断硬件损坏。",
                ],
            },
            {
                "掉线": [
                    "先核对电脑有线直连调制解调器时是否稳定，若不稳定，请先排查上游网络。",
                    "再用网线连接路由器测试。若有线也掉线，就不能只按无线故障处理。",
                    "若仅无线掉线且信号强，可尝试连接 5 GHz 网络。",
                ],
                "干扰": [
                    "仅无线不稳时，请让路由器远离微波炉和冰箱等干扰源。",
                    "若周围有多个无线网络且仅无线不稳，可以尝试更换无线信道。",
                ],
                "管理页": [
                    "确认当前电脑或手机直接连接在路由器主网络（有线 LAN 口或主 Wi-Fi），而非访客网络或外部代理。",
                    "在浏览器无痕窗口中分别尝试访问默认管理地址 tplinkwifi.net 或路由器网关 IP（常见为 192.168.0.1）。",
                    "若浏览器提示证书或缓存异常，清理缓存或更换浏览器再试；忘记管理员密码时需按官方说明处理，资料不提供绕过密码方法。",
                ],
                "网速慢": [
                    "先用网线直连光猫与路由器 LAN 口分别测速，确认瓶颈在上游宽带还是路由器无线链路。",
                    "无线测试时确认终端连接在 5 GHz 频段且处于近距离无遮挡位置，临时关闭限速或 QoS 规则后对比。",
                    ("Archer AX55 为双频 AX3000 规格，" if i == 4 else "Archer AX73 为双频 AX5400 规格，")
                    + "实际速率仍受终端无线网卡规格、信道干扰与宽带套餐上限影响，资料不保证具体实测峰值。",
                ],
            },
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
                                                   accessed="2026-12-16")]))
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
    # Disambiguate "Siri 没反应 / 嘿 Siri 不响应" from generic speaker "无响应"
    if set(matched_issues) == {"无响应", "语音唤醒"}:
        without_siri = re.sub(r"(?:嘿)?siri(?:没反应|无响应|不响应|没有反应)", "", compact)
        if not any(phrase in without_siri for phrase in SYMPTOMS[idx // 2]["无响应"]):
            matched_issues = ["语音唤醒"]
    if len(matched_issues) != 1:
        return []
    issue = matched_issues[0]
    return [r for r in ROWS if r["model"] == model and r["issue"] == issue]
