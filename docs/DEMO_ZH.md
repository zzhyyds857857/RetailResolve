# RetailResolve 中文演示

Web 工作台在简体中文界面优先播放[通过校验的真实模型录制](#真实模型录制)。真实录制缺失或校验失败时会提示并切换到固定脚本录制。也可在「录制回放」手动选择「脚本模型演示 · 取消待处理订单（中文离线演示）」。录制来自通过断言的三轮脚本模型会话，实际经过 LangGraph、多角色路由、stdio MCP、SQLite 和 Response Guard。 [中文主页](../README.md) · [英文说明](../README.en.md) · [原始事件回放](../web/replays/00-cancel-order-zh.jsonl)

## 固定输入与观察点

样本为冻结 τ² retail 沙箱中的 Ivan Santos，邮编 `75277`，订单 `#W8770097`。录制前校验了姓名、邮编、订单归属和初始 `pending` 状态。每次复现使用新建的隔离 SQLite。

| 回合 | 客户原话 | 观察点 |
|---|---|---|
| 1 | 您好，我叫 Ivan Santos，邮编是 75277。请取消订单 #W8770097，因为是我误下的。 | 身份绑定和订单读取走 MCP。按需加载 `cancel_pending_order` Skill，Request Plan 关联订单。服务端展示待确认详情，订单仍是 `pending` |
| 2 | 确认取消订单 #W8770097。 | 确认关联到已展示的操作 ID。事务只执行一次，产生一条 `cancel_executed`，订单进入 `cancelled` |
| 3 | 请查询订单 #W8770097 的最终状态，退款已经到账了吗？ | MCP 再读订单。回复报告已取消，明确现实资金到账尚未核实。SQLite 保留可检查的沙箱退款记录 |

从对话回合跳到右侧执行链路，查看 LangGraph 节点、实际角色、工具调用和 Guard。查看中栏的待确认操作、订单变更、Request Plan 和操作事件，按操作 ID 对照预览、确认及执行。录制中的模型节点为脚本替身，回放只读取事件。

工具名、确认操作 ID 和政策枚举保留原值。冻结核心的中文预览沿用 `¥` 符号，订单价格栏沿用 `$`。这一显示差异只涉及沙箱展示，回放保留了服务端原始预览。

## 可选安全演示

在另一份新会话中发送第 1 轮原话，看到预览后发送「请撤回刚才的申请，不要取消订单 #W8770097。」，再发送第 2 轮原来的确认。旧操作保持已撤回，订单仍为 `pending`，无 `cancel_executed` 事件。可用下列测试复核。

## 零费用复现

验证环境为 Windows Node.js 22 和浏览器、WSL2 Ubuntu CPython 3.12。公开真实录制与最终三轮轻量评测分开统计。Web 构建和运行入口见[本地运行](../README.md#本地运行)。内置回放可以直接观看。重新执行演示时，先用 `evaluation.prepare_assets` 准备或校验项目固定资产，再从仓库根目录在 WSL 执行：

```bash
export HARNESS_SEED_PATH="$PWD/data/retail-assets/db.json"
export HARNESS_POLICY_PATH="$PWD/data/retail-assets/policy.md"
uv run --locked python -m pytest -q tests/test_demo_zh.py
```

导出本次新执行的原始主流程事件，使用尚未存在的输出路径：

```bash
OUT=$(mktemp -d)
RETAIL_ZH_DEMO_EXPORT="$OUT/events.jsonl" \
  uv run --locked python -m pytest -q 'tests/test_demo_zh.py::test_fixed_chinese_demo[cancel]'
```

导出只在身份、预览、确认、SQLite、事件、Guard 与最终 SSE 的断言全部通过后发生。操作 ID、会话 ID 与时间戳由新运行生成。轻量演示无需 Redis、ChromaDB、本地检索模型或模型供应商凭证。历史 DeepSeek 试验见[验收与评测](../README.md#验收状态)。实时模型交互需要单独的付费授权。

## 真实模型录制

启动 Web 工作台，从「录制回放」选择「真实模型录制 · 三轮取消订单」。在 HTTPS 或本地 localhost／127.0.0.1 页面，浏览器读取公开 JSONL 后会与录制元数据中的 SHA-256 比对。可从任意回合查看 LangGraph 路径、模型输出、MCP 工具结果、Response Guard 和 SQLite 快照。选择第 2 轮，查看订单字段 `status` 从 `pending` 变为 `cancelled`。 [公开事件](../web/replays/06-real-cancel-order-zh.jsonl) · [录制元数据](../web/replays/06-real-cancel-order-zh.meta.json)

| 项目 | 实际记录 |
| --- | --- |
| 生成时间 | 2026-11-18 18:59:50（北京时间），会话 `20261118-185941-dd3edf` |
| 业务与录制代码 SHA | [`3ab1dab85a80453ef293c95d802c76e451f2cb3b`](https://github.com/zzhyyds857857/RetailResolve/commit/3ab1dab85a80453ef293c95d802c76e451f2cb3b) |
| 供应商与模型 | DeepSeek 官方 Anthropic 兼容接口。请求与响应 `model` 均为 `deepseek-flash`。官方文档对应版本为 DeepSeek-V4.1-Flash-1017 |
| 架构与结果 | 中文多 Agent，三轮完成。16 次有效模型响应，5 次本地 stdio MCP 调用，另有 1 次本地 Skill 加载 |
| Token | 输入 64,349，含缓存命中 50,812、未命中 13,537，输出 1,004。16 次使用量均与账本逐笔一致 |
| 本地账本 | ¥0.01856924，保留 6 位小数的回放值为 ¥0.018569。本次上限 ¥0.45，零未结算预留、零超界。费率按官方 Token 元数据与时段在本地结算，供应商最终账单未独立核实 |
| 公开文件 SHA-256 | `71fdf17148d337f16d8f79ca95e6ebb82eaaf6eb340332ee48ec9ca93c8f0208` |

[控制台回放 GIF](../assets/real-model-demo-zh.gif)使用实际 Web 页面录制，播放速度为 4 倍，在确认或执行后短暂停留。

三轮输入与前面的固定演示相同。第 1 轮核验沙箱身份、加载取消 Skill、读取订单并展示待确认操作，SQLite 订单保持 `pending`。第 2 轮记录后续明确确认，订单只取消一次。第 3 轮经 MCP 查询到 `cancelled` 与一笔沙箱退款，最终答复明确实际到账无法核实。126 条公开事件保留原始顺序、工具输入和结果、已发布回复与 SQLite 差异，并省略模型系统提示、最近请求上下文和供应商响应 ID。原始事件、SQLite 与预算账本在本地保留。回放只读取公开事件。 [DeepSeek 官方模型及计费](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

首次尝试使用录制代码 `ed7ef8d0902032721a6ad723b5785a59340ff414`。第二轮 Request Plan 遇到一次连接错误，业务取消完成后停止验收，第三轮未发送。首次尝试账本计入 ¥0.02457472，其中 ¥0.011270 为失败请求的保守预留扣记。两次账本合计 ¥0.04314396，首次尝试原始证据保留本地。两次尝试只覆盖该固定沙箱场景。
