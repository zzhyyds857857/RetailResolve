<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[English](README.en.md) · [运行](docs/GETTING_STARTED.md) · [架构](docs/ARCHITECTURE.md) · [评测](evaluation/RESULTS.md)

RetailResolve 是从 [OrderWeave](https://github.com/zaughterCoding/OrderWeave) 演进的电商售后多 Agent 智能客服系统。无线耳机排障、用户反馈、Technical 向 Billing 交接、退货预览、确认和事务执行组成代表案例。系统也支持其他商品和变体查询、账户和订单查询、取消与修改订单、退换货、退款登记查询及模拟人工交接。业务在本地合成数据和 SQLite 沙箱运行，外部电商、支付、仓库和人工坐席均未接入。

API、CLI 和 Web 实时会话统一运行零售业务，默认采用 Multi Agent、LangGraph、compiled 上下文、按需 Skill、Request Plan、Response Guard 和 Publish Revision。Retail Single Agent 保留完整零售执行能力，可用于轻量运行、消融和历史复现。公开启动默认 Lite。中文 Full 在 Web、API 和 CLI 启用公开 Knowledge V2、Hybrid 检索、Qwen 重排、Memory 与有限耳机排障。Web 的 Full 会话可复用应用内公共索引和推理 Worker。 [配置参考](docs/GETTING_STARTED.md#配置参考)

P2 支持对最终 SDK 请求做本地分词影子观测，并提供显式的上下文选择对照。Lite 和 Full 默认沿用已验证的 Compiled Context。公开结果包含历史 Usage 估算误差和独立的合成上下文对照。 [P2 评测结果](evaluation/RESULTS.md#p2-token-估算与上下文专项)

![中文取消订单回放](assets/real-model-demo-zh.gif)

示例为独立的真实模型录制。回放不需要模型密钥。 [回放说明](docs/GETTING_STARTED.md#回放与零费用复现) · [录制元数据](web/replays/06-real-cancel-order-zh.meta.json)

## 相对 OrderWeave 的二次开发

上游已具备 LangGraph、单／多 Agent、stdio MCP、两阶段确认、Web 工作台和 τ² harness。RetailResolve 的主要改动如下。

| 方向 | 交付内容 |
| --- | --- |
| 多目标售后 | Request Plan 关联订单、确认对象和实际业务事件。定向撤回使旧确认失效，未知写入走持久证据核对。 |
| 工具与回复约束 | Technical 使用受限上下文。工具按角色和业务状态裁决。Response Guard 以可见预览和业务事实校验草稿，退款发布使用可信订单的本地登记。 |
| 上下文与记忆 | compiled 模式按当前请求预算确定性精简旧快照。可选 Redis、Chroma、Profile 与 Task Facts 按运行入口区分。 |
| 中文排障与验证 | 可复建 Knowledge V2、Hybrid/RRF 与 Qwen 重排，覆盖固定耳机排障、交接、重复确认、撤回和退货申请。 |

## 系统架构

```mermaid
flowchart LR
  UI["Web / API / CLI"] --> Graph["RetailService / LangGraph"]
  Graph --> Agent["Agent Loop / Request Plan / Skill"]
  Agent --> MCP["stdio MCP"]
  MCP --> DB["SQLite / 事务事件"]
  Agent -.-> Retrieval["可选 Hybrid RAG / Qwen"]
  Agent -.-> Memory["可选 Redis / Chroma"]
  DB --> Guard["Response Guard / Publish Revision"]
  Graph --> Guard --> Reply["回复 / SSE 轨迹"]
```

**技术栈**　Python 3.12、uv、FastAPI、LangGraph、Anthropic SDK、MCP、SQLite、React、TypeScript、Vite。可选检索和记忆使用 Redis、Chroma、BM25、MiniLM、Qwen Embedding 与 Reranker。

## 本地运行

先在 Windows PowerShell 构建前端，再从 WSL2 Ubuntu 进入同一仓库启动工作台。在 Linux 可直接用 npm 替换 npm.cmd。

```powershell
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

```bash
uv sync --locked
uv run --locked python -m api.web_console
```

打开 `http://127.0.0.1:8010` 并选择「录制回放」。实时会话与普通 API、CLI 需要固定合成资产和本地模型配置，见[安装与运行](docs/GETTING_STARTED.md)。

## V4 Final 验收

| 指标 | 结果 |
| --- | --- |
| 自建中文售后严格通过 | **33/36（91.67%）**，S09 三次原始 FAIL |
| 执行完整性 | **36/36 会话、105/105 轮、11/12 类三次均通过** |
| 本地事务与 MCP | **132 次实际转发**，9 笔合法取消、3 笔合法退货申请。有效槽未观察到未授权或重复写入 |
| 请求压力 | **24 次确定性上下文精简**匹配实际 SDK 发送 |
| 既有完整离线回归 | **616 passed、27 skipped、0 failed** |

V4 冻结版本在两段中取得 36 个有效槽，包含一个新的 S01.R1 替代会话。原中断尝试独立留证，两段共 37 次尝试。该自建评测与官方 τ-retail 计分独立。当前整理仅有离线验证，正式成绩仍对应 [V4 被测提交](https://github.com/zzhyyds857857/RetailResolve/commit/90bd4bf59a34fa9a9e3f38c4ea4e066050ecc983)。

项目使用合成数据和沙箱业务状态。退款可核验本地登记，外部到账仍需另行核实。v1.0.1 候选在身份和订单号均缺失时会同时追问，并在单笔取消退款可与原付款精确匹配时，明确纠正不符的美元金额。该历史候选的验证覆盖离线定向回归、封存草稿重放和完整 pytest。[V4 历史结果和补丁证据](evaluation/RESULTS.md#v4-final-合并结果)。生产部署、高并发、外部支付和履约未经实测。

## P5 真实评测

P5B 完成 26 个冻结槽位和 613 次真实请求。官方英文 τ² 子集 0/8 成功、pass² 0/4。中文版 v2.0 目前完成离线兼容审计，正式接入仍需工具、任务和评分适配。 [P5B 原结果](evaluation/P5_RESULTS.md#p5b-真实批次结果)

P5C 完成 9 个已知问题定向槽位，全部通过独立复核。H09 闭合四组公开政策证据，两种运行模式的耳机退货均在 226.49 美元预览和后续确认后各提交一次。Full 沿用 B0 默认配置，业务使用美元合成零售沙箱。 [P5C 实测与限制](evaluation/P5_RESULTS.md#p5c-真实定向结果)

## 文档

[安装与演示](docs/GETTING_STARTED.md) · [架构和业务流程](docs/ARCHITECTURE.md) · [Agent 设计](docs/AGENT_DESIGN.md) · [工具安全](docs/TOOL_SECURITY.md) · [RAG 设计](docs/RAG_DESIGN.md) · [测试和证据](docs/TESTING.md) · [评测入口](evaluation/README.md) · [评测结果](evaluation/RESULTS.md)

[MIT 许可证](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)

## Adaptive RAG

Full 默认使用 `relevance`。通过 `RETAIL_RETRIEVAL_STRATEGY=adaptive` 显式启用原话优先检索、有限补检、条件本地重排和引用校验。设置 `RETAIL_ADAPTIVE_RERANK=false` 可独立停用重排。Lite 保持轻量。 [检索设计](docs/RAG_DESIGN.md) · [离线评测](evaluation/README.md#p3-adaptive-rag)

Adaptive 的 P3.1 专项使用必要证据组处理排障转退货咨询，并约束高风险政策解释。 [设计与边界](docs/RAG_DESIGN.md#p31-必要证据与高风险解释)

P4 提供显式的按需 Memory 与事件驱动 Task Facts，用于比较情景检索、模型视图和抽取调用。Full 继续使用既有 Memory，Task Facts、Profile 和 Semantic Routing 默认关闭。 [P4 配置与实测](evaluation/P4_RESULTS.md)
