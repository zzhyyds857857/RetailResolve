# PostgreSQL 客服文本流

新建中文会话，发送「Wireless Earbuds 蓝牙连接失败怎么办？」或「Wireless Earbuds 如何重新配对？」。仅首轮精确匹配且未启用自适应引用校验的公开问答使用独立模型请求，内容来自公开 PAIR-01 至 PAIR-03，无工具、历史、身份、Memory 或角色草稿。其他输入走原工作流。模型按问题选择公开步骤并按原顺序输出。仅展示允许的公开文本前缀，模型偏离时停止预览。最终结果由 Guard 和正式发布决定。

POST /turns 沿用原 Key。turn_start 与 text_delta 带 session_id、run_id、turn 和 seq。临时文本只在当前连接可见，不写入历史或事件日志。turn_end 替换预览。断线查询原 Run，不恢复旧增量。供应商中断或缺少最终 Usage 时保留预留并待核对，禁止重试。没有停止生成按钮。
