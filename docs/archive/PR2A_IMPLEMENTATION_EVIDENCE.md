# PR #2A 发布验收记录

## PR #75 最终回归修复

代码验收提交 `e36555c1837efd40bd70e5f728afbc8aedd61386`，Tree `ff70cfbd103ed22bf90577deb43ec8aa5cd64ef2`，父提交为原 PR Head `80332a3100482d296257a99a7fbc3dda3d05d638`。本段记录两个 P2 修复的复测结果。下文的 796 passed、28 skipped 及详细验收记录属于原代码版本。

| 检查 | 本轮实际结果 |
| --- | --- |
| 注销 | 前端定向测试 4 项通过。实际 Chromium 验证正常注销并刷新、注销请求未送达、重复点击只发一次 POST、响应丢失后由当前认证检查确认撤销。释放路由设为失败时，注销独立完成。请求未送达后原会话仍可提交原确认。 |
| 热会话切换 | 默认冷恢复关闭。实际 Chromium 验证目标打开失败保留原会话，A→B→A 保留原预览与 `op_id`，切换零释放请求。真实 Web 和 MCP 回归验证原线程、原操作仅提交一次、显式释放后冷打开受开关限制，以及异主、归档、dirty 和忙碌门禁。 |
| Python 专项 | 原生 WSL2、非 root，51 passed，覆盖 Auth、会话注册、Web 和新增真实进程回归。 |
| 完整离线 pytest | 同一代码提交，798 passed、28 skipped、1 warning。包含 N04、N12 和 N13 的复测。Full 使用隔离 Redis、HTTP Chroma、真实本地 MiniLM 和锁定 Qwen。N13 使用精确 PR #72 检出。 |
| 前端构建 | TypeScript 检查及 Vite 生产构建通过。 |
| 版本边界 | Git 差异检查通过，冻结 PRD Blob 为 `4c424f0338811c90cdd75151682e74643cb2603b`。冷恢复保持默认关闭。模型生成使用脚本传输，新增付费模型请求 0。 |

远端代码提交 `0635a6d5fc55759b4706322c80d21bdbaaafa8ca` 的 Tree 与本地验收提交相同，父提交同为原 PR Head。最终远端 Head 在该代码提交上追加本文。最终 Head 的 GitHub Offline CI 随 PR 核验。

## 提交和验收范围

冻结基线 `8db8c16d367b01897306e441abd6fd67cfb05793`，Tree `983fb7feaef5ac5847ddf603a91edfa7b5199868`。冻结 PRD Blob `4c424f0338811c90cdd75151682e74643cb2603b`。核对了 PR #74 合并与功能分支父链。原草稿先作本机字节保全，再复用 Auth CAS、业务轮次绑定、Saver 回执和派发许可接入 Web 主路由。交付使用 PR #75。

实际被测本地代码 Commit 为 `e324c97abc7df1f426f9364d41e2dda4f418dc26`，远端代码 Commit 为 `c024c9159dece8b8fcf75db8cc5a7e68e37472f6`，对应 Tree 均为 `a065db561e9ec6b188c3166319438182229249e5`。经批准的连接器同步逐个核对了实际 Blob、Tree 和父链。本提交仅更新发布证据。

## 验收结果

| 检查 | 状态 | 实际证据 |
| --- | --- | --- |
| N04-A | PASS | WSL2 原生 ext4、非 root，开库专项 12 项通过，另复测三个原主库分别缺失及 Checkpoint 损坏。实际 RetailStore、Ledger、Saver、MCP 及 Web 独立读路径均经过核验。 |
| N04-B | PASS | 六个真实 Web 进程重启样本通过。分别覆盖确认、撤回、确认落库后中断、业务提交后中断、MCP 回执丢失及模型预留未决。缺失和额外 Saver 行、dirty 重启均阻断执行。 |
| N10 | PASS | Auth、历史和 ASGI 专项 29 项通过。本地撤回与确认各验证撤销先提交、派发先提交，共 4 项。 |
| N12 Lite Single | PASS | 确认和撤回各独立重启，原线程、预览及操作保留。 |
| N12 Lite Multi | PASS | 确认和撤回各独立重启，原线程、预览及操作保留。 |
| N12 Full B0 Multi | PASS | 确认和撤回各独立重启，使用真实 Redis、HTTP Chroma、MiniLM、锁定 Qwen 和脚本生成。 |
| N12 Full Single | PASS | 确认和撤回各独立重启，实组件要求同上。 |
| N13 | PASS | 上一版 PR #72 `2f1e60abba01468edf76a3ce11868d80bd8892a6`，Tree `a09ccbdcbebd1e2a0d015f9d728f7980648573f2`。实际旧应用 Auth、父表归属、禁写网关、配置回退、同代备份恢复与重升级均通过。旧独立 API 在已验证的回退配置下关闭。 |
| 完整 pytest | PASS | 最终代码精确检出启用了实组件 Full 和 N13，796 passed、28 skipped。 |
| TypeScript / Vite | PASS | 静态类型检查及生产构建均通过。 |
| Git / Offline CI | PASS | 冻结 PRD Blob 未变，Git 差异核验通过。相同代码树的 Offline CI 运行 48707260832 通过。 |
| 工作台 | PASS | 实际浏览器重新登录后显示同一份正式回复和原操作编号。显式归档后历史保留，页面进入只读。 |

冻结追踪保持 29 个编号组、30 条记录、77 个唯一 AC–Test 对，双向引用一致。

| AC | 状态 | 验证范围 |
| --- | --- | --- |
| AC01 | PASS | 原会话、原三库、原线程及准入前原 Checkpoint。 |
| AC02 | PASS | 账号隔离、凭据撤销与实际派发、最终 ASGI 交付复核。 |
| AC03 | PASS | 原预览、原展示轮次、原操作防重及正式发布取回。 |
| AC04 | PASS | 资源及证据异常、跨库故障、未知操作保持阻断。 |
| AC05 | PASS | 并发单实例、单等待者取消、启动失败后清理和重试。 |
| AC06 | PASS | Auth 迁移、历史投影、独立录制、旧版回退和重升级。 |
| AC07 | PASS | 四配置、全量回归、工作台构建、CI 和回退。 |
| AC08 | PASS | 切换、注销及释放保留历史，旧 DELETE 拒绝，显式归档。 |

## 量化证据

- **Eval**　N04-B 的原线程和原操作保留 6/6。N12 原会话、原线程、原预览、原操作各保留 8/8。四配置正常确认产生 4 笔合法业务提交，四个撤回样本产生 0 笔。N04-B 另有两笔已提交业务后的故障样本。重复业务提交和未知操作自动重放均为 0。
- **Trace**　正式发布与原事件 ID 一起保存，按尝试关联原业务轮次、操作、订单版本、Checkpoint、派发及 Ledger 预留。未知 MCP 回执和模型结果保留未决证据。
- **Deploy**　并发冷开每个样本装配 1 个 Runtime，观测到的残留 MCP 和验证服务进程均为 0。一次 Lite Multi 冷打开为 11,093.31 ms，三次热打开为 5.66、4.77、5.57 ms。采样环境为 WSL2、32 vCPU、7.56 GiB 可见内存，同期还有验收任务运行。
- **Security**　N04-B 的异主历史、打开和回合尝试 18 次均拒绝。成功越权访问、写入、意外主库创建和 DDL 均为 0。新增付费模型请求 **0**。

## 失败保留与发布边界

上一轮离线回归为 766 passed、28 skipped、2 failed，后续精确原生 Git 检出分别有 779 passed、28 skipped 和 791 passed、33 skipped。Full 首轮 4 项因测试环境缺少 MiniLM 路径配置而失败，补齐已有本地缓存后复测 4 项通过。原始终端记录和完整验证档案留在本机。

恢复执行默认关闭。正式开放遵守冻结 PRD 的发布批准、已验证的私有持久卷及单 worker 约束。
