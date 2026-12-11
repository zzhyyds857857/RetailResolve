# PR #2A 本地实施与验收记录

## 冻结基线

| 项目 | 实际值 |
| --- | --- |
| 冻结 PR | [RetailResolve PR #74](https://github.com/zzhyyds857857/RetailResolve/pull/74)，已合并 |
| 获批文档提交 | `9c0e045a2eda478ea5e1f0b59fe526ce13961a46` |
| 实施基线 | `8db8c16d367b01897306e441abd6fd67cfb05793` |
| 基线 Tree | `983fb7feaef5ac5847ddf603a91edfa7b5199868` |
| 冻结 PRD Blob | `4c424f0338811c90cdd75151682e74643cb2603b` |
| 本地分支 | `feat/v1.2-session-recovery` |
| 阶段一提交 | `ec8b6ed4022b8c119eec3969b52e8ba2f9fc77ae`，Tree `624a5caae8c3c4b5a8a000cef7be9b95e947004d` |
| 阶段二提交 | `931282a2ea946883843a7022e60515ab94610d6c`，Tree `0c5120fcfbf451296ead5e2fea76e93a42ef7636` |

冻结 PRD 的 29 个编号组、30 条测试记录及 77 个唯一 AC–Test 对原样保留。本文记录已执行测试和待执行项。

## 阶段与验收状态

| 阶段 | 状态 | 本地证据 |
| --- | --- | --- |
| 会话注册、归档、正式历史 | PASS（已执行定向组） | 26 项 Web/Auth 回归通过。另有安全失败回复的历史与 SSE 一致及同发布键冲突 2 项通过。 |
| N04-A | PASS（已执行的 WSL 原生 ext4 开库组） | 非 root UID 65534，Python 3.12.16、SQLite 3.53.1。6 项通过。真实 Runtime 启动覆盖 RetailStore、Ledger、AsyncSqliteSaver、MCP stdio、Web 独立只读。 |
| N04-B | NOT_RUN | 阶段三草稿的 Auth CAS 和脚本模型候选校验 3 项通过。生产路由接线遭自动审批拒绝，尚未执行 Web 冷恢复、原预览及原操作续接。 |
| 工作台、N12 与 N13 | NOT_RUN | 四配置完整重启、旧版迁移兼容、应用和配置回退、备份恢复与再升级未执行。 |
| TypeScript / Vite | PASS | Node 24.22.2，现有锁定依赖。 `tsc --noEmit` 退出 0，Vite 5.4.11 构建 44 个模块。 |
| 完整离线 pytest | FAIL（原始全量记录） | 766 passed、28 skipped、2 failed。两个失败随后各自在对应环境中重测通过，整套结果保留原等级。 |
| GitHub Offline CI | NOT_RUN | 功能分支和功能 PR 未建立，自动审批拒绝了外部代码上传。 |

精确阶段二提交另外导出到原生 WSL 文件系统，以 UID 65534 跑完 Web/Auth/开库组合，结果为 34 passed。全量运行的两个失败分别是旧录制测试要求原始文件字节、Windows 生成的 worktree 指针在 WSL 中无法由安全 Git 检查解析。前者改为断言最终交付投影后复测通过。后者在同树的原生 WSL Git 检出通过，付费评测入口和 Git 环境过滤保持原行为。

## Eval、Trace、Deploy、Security

- **Eval**　安全失败回复按正式发布键读取一次。未运行完整 Web 恢复验收，原预览及原 `op_id` 端到端恢复有效样本为 0。阶段一归档与释放验证没有重演该回复。
- **Trace**　N04-A 健康副本保留原主库文件身份和原 `thread_id`（1/1）。观察实际 SQL 提交、SQL trace 和 authorizer，健康装配窗口内 DDL、业务 DML、图写及账本写为 0。故障样本的缺库替代文件为 0。正常关闭的两个 MCP 子进程和直接开库失败的一个子进程均确认退出。
- **Deploy**　Windows 工作区挂载为 9p，安全开库证据来自 Ubuntu 24.04 WSL2 的原生 ext4 和独立临时副本。本地验证未使用正式用户库。部署仍须提供固定私有 ext4 路径和单 worker，并完成 N12/N13 后再审批开放。
- **Security**　定向验证覆盖异主读写、过期和撤销、归档竞争、实际 ASGI 交接、旁路元数据、录制替换及原库只读样本。在测试样本中没有成功的异主读写或未决派发清脏。新增付费模型请求为 0，模型超时测试用脚本传输。

`BEGIN IMMEDIATE` 单独不能证明可写。UID 65534 的实测中，显式只读和文件权限导致的只读回退都可能成功取得该事务。现在结合实际新打开的文件描述符、原文件标识、受控文件系统、目录权限和 SQLite 连接检查，失败关闭。

## AC 状态

| AC | 状态 | 已有证据及缺口 |
| --- | --- | --- |
| AC01 | PARTIAL | N04-A 实际开库复用原三库。原线程的业务续接待 N04-B。 |
| AC02 | PARTIAL | 归属、撤销和交付边界有定向测试。在途派发综合验收未执行。 |
| AC03 | PARTIAL | 正式发布键与安全失败有验证。重启后续接原 `op_id` 未执行。 |
| AC04 | PARTIAL | 缺库和异常挂载失败关闭。未知跨库结果和进程崩溃矩阵待运行。 |
| AC05 | NOT_RUN | 原 Runtime 关闭有回归，新的冷打开 single-flight 尚未接线。 |
| AC06 | PARTIAL | Auth 迁移回滚和幂等、历史投影和录制定向通过。完整版本回退待运行。 |
| AC07 | NOT_RUN | Lite Single、Lite Multi、Full B0 Multi、Full Single 均未进行 N12 完整重启验收。 |
| AC08 | PARTIAL | 显式归档、释放及旧 DELETE 退役有证据。完整工作台和回退验证待执行。 |

## 交付状态

结论为 **PR2A_PARTIAL**。阶段三底层草稿保留在本地功能工作树，未纳入前述阶段提交。包括原 Auth CAS、尝试和派发上下文、原 Ledger 预留关联、MCP 代次和原回执、Saver 完成回执以及终态证据读取。尚缺主路由接线、实际 cold open 与 single-flight、热路径 owner 串接、完整 N04-B 和崩溃矩阵。自动审批把本轮接线和外部代码上传识别为超出上一轮只读审查范围，因此未建立功能 PR，也未开放恢复执行。原工作树和 `main` 保持原状。



## 续接验证

- N04-A 在 WSL2 原生 ext4、UID 65534、Python 3.12.16、SQLite 3.53.1 上运行，12 项通过。修正故障注入参数后重新执行。追加真实 Runtime 的逐库缺失及 Checkpoint 损坏分支后，单独复测 1 项通过。
- 原数据库身份及原线程保留 1/1。正常装配及故障窗口观测到的意外主库创建、DDL、业务 DML、Graph 和 Ledger 逻辑写入均为 0。受控复制件另有 1 次显式试写。Web 独立历史与业务直读通过，已观测 MCP 均退出。
- Draft PR #75 的首次 Offline CI（运行 48563082285）因授权测试依赖本机种子和政策而失败。合成 fixture 修复后，9 项独立授权测试及该修复提交的 Offline CI（运行 48698423610）通过。这些结果未覆盖之后的提交。
- 本次运行的模型客户端为确定性测试替身。新增实际付费模型请求 0。N04-B、N12、N13 及最终全量回归仍待运行。
