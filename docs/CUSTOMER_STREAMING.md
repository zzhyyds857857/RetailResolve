# PostgreSQL 客服文本流

新建中文会话，发送「Wireless Earbuds 蓝牙连接失败怎么办？」或「Wireless Earbuds 如何重新配对？」。仅首轮精确匹配且未启用自适应引用校验的公开问答使用独立模型请求，内容来自公开 PAIR-01 至 PAIR-03，无工具、历史、身份、Memory 或角色草稿。其他输入走原工作流。模型按问题选择公开步骤并按原顺序输出。仅展示允许的公开文本前缀，模型偏离时停止预览。最终结果由 Guard 和正式发布决定。

POST /turns 沿用原 Key。turn_start 与 text_delta 带 session_id、run_id、turn 和 seq。临时文本只在当前连接可见，不写入历史或事件日志。turn_end 替换预览。断线查询原 Run，不恢复旧增量。供应商中断或缺少最终 Usage 时保留预留并待核对，禁止重试。没有停止生成按钮。

## 消费者流程复验

启用 V2 Support 时，完整公开回复经过 Guard 后与实际发布文字一致，才按最终展示的步骤登记 `RRV2.SUP.PAIR01` 至 `03`。直接来源标为 `public_pairing`，不增加检索证据。建议与正式发布共用事务。用户随后明确说“都试过了，还是连不上。”时只关联上一轮所建议的步骤。仅报告仍未解决不能证明已试。中断、缺失用量时不登记临时文字。

- 在独立 Linux PostgreSQL 测试实例设置 `RETAIL_POSTGRES_TEST_ADMIN_DSN` 并准备冻结种子和政策，运行 `python -m pytest -q tests/test_postgres_product.py tests/test_public_stream.py tests/test_retail_plan.py`。测试会创建和销毁临时数据库。前端在 web 下执行 `node --test tests/*.test.mjs` 和 `npm run build`。
- 代码 `2aa7a9e` 的 Chromium 实测使用真实 PostgreSQL、FastAPI、MCP stdio 与脚本模型。桌面端按商品识别四个订单，撤回后重新申请，重登和重启后仅有效会话标记待确认。确认取消后短问查到 544.29 USD、PayPal、本地已登记且未核实到账。390×844 视口提交数码相机退货，预计 2895.55 USD，显示“已申请退货”和查询入口。两笔业务合计两条操作记录。
- 专项在脚本进程中单独启用 V2 Support，跨重启读回三条直接建议，用户反馈后已试从零变三，检索记录始终为零。未启动完整 Full 检索或调用在线模型。该验证不评价真实模型续答质量。
