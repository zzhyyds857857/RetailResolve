# 第三方资源

本仓库代码使用[MIT许可证](LICENSE)。依赖库、独立下载的模型和数据保留各自的许可证，根许可证不替代它们。

| 资源 | 用途 | 获取与许可证 |
| --- | --- | --- |
| OrderWeave | 上游 LangGraph、MCP、两阶段写入与评测基础代码 | [OrderWeave](https://github.com/zaughterCoding/OrderWeave)，MIT，Copyright (c) 2026 Haokun Zheng（保留于根 [LICENSE](LICENSE)） |
| τ²-bench retail | 可选的外部虚构订单种子、政策及基准环境 | [固定上游提交](https://github.com/sierra-research/tau2-bench/tree/fc0055dc4e0a316c3f83133267fbd6faaa770992)，MIT；准备工具会同时下载上游 LICENSE |
| τ²-bench v2.0.0 中文区域零售种子 | `cn-v1` 人民币演示订单种子来源（本地转换构建） | [固定上游提交](https://github.com/sierra-research/tau2-bench/tree/989d3285ae669e49503324bdb9981bf14fccedeb)，MIT，Copyright (c) 2025 Sierra Research（许可全文见 [knowledge/cny/LICENSE](knowledge/cny/LICENSE)） |
| τ²-bench retail 工具语义 | `mcp_tools/retail_domain.py` 移植官方 retail 写工具的业务规则，使数据库状态与官方评分一致 | 同上固定提交 `src/tau2/domains/retail/tools.py`，MIT，Copyright (c) 2025 Sierra Research |
| Qwen3-Embedding-0.6B | 可选本地向量编码（Full RAG） | [官方模型卡](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B)，Apache-2.0 |
| Qwen3-Reranker-0.6B | 可选本地相关性重排（Full RAG） | [官方模型卡](https://huggingface.co/Qwen/Qwen3-Reranker-0.6B)，Apache-2.0 |
| all-MiniLM-L6-v2 (ONNX) | 可选本地记忆向量编码（Chroma `ONNXMiniLM_L6_V2`，Full Memory） | [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)，Apache-2.0 |
| DeepSeek-V4.1-Flash `tokenizer.json` | 可选 P2 本地 Token 估算对照（默认关闭） | [固定快照](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/blob/314113f8a7dadb388215396ba5fbee2c610a04d6/tokenizer.json)，遵循上游模型条款 |
| Python 与 Qwen Worker 依赖 | API、工作图、MCP、存储、监控及本地推理 Worker | 锁定版本见 `pyproject.toml`、`uv.lock` 与 `evaluation/embedding_requirements.lock`，许可见各发行包 |
| 前端 npm 依赖 | React / Vite 消费者 Web 界面与字体包 | 锁定版本见 `web/package.json` 与 `web/package-lock.json`（MIT / ISC / OFL-1.1 等，见各包许可） |
| Docker 基础镜像与数据服务 | 容器化部署（`python:3.12-slim`、`node:22-alpine`、`nginx:1.27-alpine`、`postgres:17.7-alpine`、`redis:7-alpine`、`chromadb/chroma:0.5.23`、`ghcr.io/astral-sh/uv:0.13.7`） | 分别保留各自上游开源许可证 |

本仓库不分发上述模型权重、订单数据、第三方手册原文、评测数据或运行轨迹。`mcp_tools/model_knowledge.py`（`RR-CN-K1`）为原创中文排障摘要并仅保留厂商支持页链接，相关品牌与产品名称商标归原权利人所有。使用者自行获取外部资源并遵守对应条款。外部基准和虚构订单不代表真实商城、支付、邮件或人工服务。
