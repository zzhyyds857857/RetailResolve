# P5 最终评测与费用预检

P5A 在 P4 实际合入提交 `5a99317f202f87cecf483e77eef2af2a4bae7d74` 上建立独立分支，基线 Tree 为 `8e64e0ff796ff2845217bb4f9a959c79450127b0`。P5B 需要项目所有者明确批准。P5A 的测试传输使用固定脚本或 SDK MockTransport，付费生成请求为 **0**。 [P4 PR](https://github.com/zzhyyds857857/RetailResolve/pull/69)

## 已核对的历史口径

| 证据 | 归属 |
| --- | --- |
| V4 Final 33/36、三个 S09 严格 FAIL | 产品 SHA `90bd4bf59a34fa9a9e3f38c4ea4e066050ecc983`、Tree `b56ff2e95aac360694863d49ef658ecece46b6f2`。DeepSeek Flash。退款记录和到账解释保留原评分。 |
| PR #59 退款冒烟 | 实际合入 SHA `8f364f130771493f45f1e86dc4c3e6d6d46738c1`。定向冒烟与 V4 三个正式槽位分别归档。 |
| 历史 τ-retail | 13 道原题各三次，联合成功 36/39，10/13 三次均成功。历史 `tau-core` 当前代码名单为 14 题。 |
| P2 | 固定 DeepSeek 词表与校准口径保留。独立样本实际输入上至 12,473 Token，未覆盖 32,000 软阈值。 |
| P3 与 P3.1 | 真实本地检索、脚本生成。H09 原失败及 P3.1 修复分别保留。 |
| P4 | M0–M2 与 F0–F2 衡量可见性、调用和账本。Single/Multi 复杂流程对照使用真实本地资源与模拟生成。 |

[V2、V3、V4、τ² 与 P2](RESULTS.md) · [P3](P3_RESULTS.md) · [P3.1](P31_RESULTS.md) · [P4](P4_RESULTS.md)

## 冻结输入和评分

S09、S06、S12 从 V4 冻结场景构造器提取，H09 复用 P3.1 两轮只读回归。S09 使用原 V4 评分器，启动前另用独立会话在同一沙箱数据库建立已登记退款初态。COMMON 与 LONG 是开发对照。ISOLATION 与 POLICY 为未用于策略选择的新增保留场景，最终候选冻结后才进入真实执行。新增数据采用 AI-assisted、source-grounded，单独核对固定种子的订单归属、商品及原政策约束。评审按发布原文、对应工具证据和业务状态，不由额外在线 Judge 代替。

私有冻结输入 SHA-256 为 `a282133a3b4b520521c38647a09815f254938ffef55de307540fd455973ca2e5`，原 S09 评分文件 SHA-256 为 `a8ad22f90a81d44b3cc8f653b2926f0921ab43890f8c77b8d812e6dfc04a0e4f`。冻结输入、逐轮私有轨迹、模型载荷和完整账本存放在仓库外。自动评分保留严格失败或待复核状态，人工或独立证据复核单独写结果。

## 待批准执行范围

正式 B0 与产品 Full 一致，采用 Multi、LangGraph、Compiled legacy、按需 Skills、Request Plan、Publish Revision、既有 Memory、Knowledge V2 Hybrid/Qwen 和 relevance。Profile、Task Facts、Semantic Routing 默认关闭。M0 使用内部评测配置关闭 Memory，M2 只切换情景召回。各 LONG 组在相同轮次重新装配 Runtime 并恢复 SQLite、Checkpoint 和 Memory 命名空间。B3 保留真实 32,000 软阈值，B4 只启用事件驱动事实抽取，B5 只切换为 Single。

| 阶段 | 冻结范围 | 累计会话上限 |
| --- | --- | ---: |
| L0 | Usage 冒烟 1 次，16 Token 输出上限 | ¥0.10 |
| L1 | S09×3 各 ¥0.30；H09 ¥0.45；S12 ¥0.85；S06 ¥0.35；COMMON ¥0.25 | ¥2.80 |
| L2 | H09 adaptive ¥0.45；LONG M2/M1/M0 各 ¥0.35；LONG B3 ¥0.45；S06 B4 ¥0.35；COMMON Single ¥0.20；S12 Single ¥0.85 | ¥3.35 |
| L3 | 官方原题 16、23、11、108 各两次，每槽 ¥0.40，包含 UserSimulator 和 Judge | ¥3.20 |
| L4 | 候选组合的两道保留题，各 ¥0.25 | ¥0.50 |
| 合计 | 26 个会话上限合计 ¥9.95。整批硬上限 ¥10.00 | ¥10.00 |

τ² 复用上游固定任务集和官方 Worker。原题子集覆盖取消、改单、换货、多项目退货，以及含 NL 断言的任务。35 和 64 的参考动作离线回放返回 INVALID_REFERENCE，正式计划冻结前排除。23 的同一官方参考评分器回放状态为 OK，同时覆盖换货与改单。两次重复按 pass² 统计。英文固定 Profile 为 `p5-tau-multi`，使用共享政策、Compiled、LangGraph、Skills、Plan 和发布保护。中文 Knowledge V2、Memory、Facts 关闭。DB、NL、联合 Reward 与项目安全项分列。其余原题和更大范围重复列为 NOT_RUN。 [官方固定上游](https://github.com/sierra-research/tau2-bench/tree/fc0055dc4e0a316c3f83133267fbd6faaa770992)

计划模型为 `deepseek-flash`（服务版本 DeepSeek-V4.1-Flash-1017），固定 Anthropic Messages、禁用 Thinking、SDK 与 HTTP 重试为 0。计费预留按高峰缓存未命中及输出 ¥2/¥8 每百万 Token，实际 Usage 另记录缓存和输出。每个会话单独预留完整分配，已用额度不回收给后续槽位。在途、未知结果、严重交易异常会持久停止，同一 run-id 不能换数据或重跑已启动槽。账单无法核实时为 UNKNOWN。 [官方费率](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) · [Anthropic 兼容协议](https://api-docs.deepseek.com/guides/anthropic_api/)

## 入口

在干净的原生 WSL 检出内运行 `python -B -m evaluation.harness.p5 prepare --help`，通过 `prepare` 解析本地资产并输出版本、配置、总额、会话限额及批准摘要。该入口不会创建生成客户端。P5B 的 `live` 需要同一摘要、当日费率复核及交互输入 API Key。L4 前需依据真实对照选定一个已允许的组合，未传冻结选项时在 L4 前停止。原始证据只写入当前用户私有状态目录。

输出保留峰值上界、本地 Ledger、阶段 Usage、退款和权限确定性检查。最终发布前另做语义复核，并报告实际执行分母及 P50/P95 口径。产品正式默认在 P5A 保持不变。 [入口](harness/p5.py) · [批次账本](harness/p5_batch.py) · [费用与故障回归](../tests/test_p5_batch.py)
