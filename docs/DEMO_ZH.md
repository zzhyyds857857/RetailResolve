# RetailResolve 固定中文演示

打开 Web 工作台的「回放」，选择「取消待处理订单（中文离线演示）」。首次使用简体中文界面时会自动选择这份录制。录制来自通过断言的三轮脚本模型会话，实际经过 LangGraph、多角色路由、stdio MCP、SQLite 和 Response Guard。 [中文主页](../README.md) · [英文说明](../README.en.md) · [原始事件回放](../web/replays/00-cancel-order-zh.jsonl)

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

验证环境为 Windows Node.js 22 和浏览器、WSL2 Ubuntu CPython 3.12。Web 构建和运行入口见[本地运行](../README.md#本地运行)。内置回放可以直接观看。重新执行演示时，先用 `evaluation.prepare_assets` 准备或校验项目固定资产，再从仓库根目录在 WSL 执行：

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

导出只在身份、预览、确认、SQLite、事件、Guard 与最终 SSE 的断言全部通过后发生。操作 ID、会话 ID 与时间戳由新运行生成。轻量演示无需 Redis、ChromaDB、本地检索模型或模型供应商凭证。历史 DeepSeek 试验见[验收与评测](../README.md#验收与评测)。实时模型交互需要单独的付费授权。
