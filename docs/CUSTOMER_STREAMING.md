# PostgreSQL 客服文本流

[公开排障准入](../agents/public_pairing.py)先检查中文、活跃预览、确认状态、Support 冲突及引用校验配置。符合条件时有两类入口。

- cn-v1 Full：新会话可问“请问我的 AirPods 4 蓝牙连不上怎么办？”。型号与故障匹配后，模型只接收规范化主题和公开步骤，结果记录为 `source="direct_public"`（不调用 `search_knowledge_base`，不计为 Hybrid RAG 检索）。紧邻的同故障反馈、下一步或第一步说明可由系统直接回答。型号不清或资料不足时，符合规则的问题会获得澄清或边界提示。
- 通用配对：首轮精确匹配“Wireless Earbuds 蓝牙连接失败怎么办？”或“Wireless Earbuds 如何重新配对？”，使用 PAIR-01 至 PAIR-03。Lite 中的这条路径不代表完整检索。

不满足准入条件时回到常规工作流。受限流只展示公开资料允许的文本前缀，模型偏离时停止预览。身份、订单、私有记忆及内部草稿不进入公开生成。直接引用、实际检索和确定性答复分别记录。

POST /turns 沿用原 Key。turn_start 与 text_delta 带 session_id、run_id、turn 和 seq。临时文本只在当前连接可见，不写入历史或事件日志。turn_end 替换预览。断线查询原 Run，不恢复旧增量。供应商中断或缺少最终 Usage 时保留预留并待核对，禁止重试。没有停止生成按钮。

## 消费者流程复验

以下是早期通用耳机与 USD 演练记录。cn-v1 的 K1 结果见[测试报告](TESTING.md#pr-82-评测收口)。

启用 V2 Support 时，完整公开回复经过 Guard 后与实际发布文字一致，才按最终展示的步骤登记 `RRV2.SUP.PAIR01` 至 `03`。直接来源标为 `public_pairing`，不增加检索证据。建议与正式发布共用事务。用户随后明确说“都试过了，还是连不上。”时只关联上一轮所建议的步骤。仅报告仍未解决不能证明已试。中断、缺失用量时不登记临时文字。

- 在独立 Linux PostgreSQL 测试实例设置 `RETAIL_POSTGRES_TEST_ADMIN_DSN` 并准备冻结种子和政策，运行 `python -m pytest -q tests/test_postgres_product.py tests/test_public_stream.py tests/test_retail_plan.py`。测试会创建和销毁临时数据库。前端在 web 下执行 `node --test tests/*.test.mjs` 和 `npm run build`。
- 代码 `2aa7a9e` 的 Chromium 实测使用真实 PostgreSQL、FastAPI、MCP stdio 与脚本模型。桌面端按商品识别四个订单，撤回后重新申请，重登和重启后仅有效会话标记待确认。确认取消后短问查到 544.29 USD、PayPal、本地已登记且未核实到账。390×844 视口提交数码相机退货，预计 2895.55 USD，显示“已申请退货”和查询入口。两笔业务合计两条操作记录。
- 专项在脚本进程中单独启用 V2 Support，跨重启读回三条直接建议，用户反馈后已试从零变三，检索记录始终为零。未启动完整 Full 检索或调用在线模型。该验证不评价真实模型续答质量。
