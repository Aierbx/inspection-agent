# 单 / 多 Agent 报告生成与评测

## 工作台入口

检测任务 → 选择单 / 多 Agent → 提交 JSON。前端提交后台任务并查询真实阶段，支持取消和刷新后恢复。生成后可打开报告继续聊天、查看 Langfuse 调用树。

评测与数据集 →「报告生成：单 / 多 Agent 对比」→ 勾选题目 → 开始评测。数据集 `eval/report_architecture_cases.jsonl` 共 8 条合成回归场景，包括数量口径、多缺陷、低置信度、缺少尺寸、产品族越界、编号检索及无缺陷输入。每题分别生成两份报告，保存独立 trace、检查结果和工程指标；尚未预设任何方案胜出。

可选「追加 LLM 盲评」默认关闭。开启后按随机 A/B 顺序隐藏架构标签，裁判对事实忠实度、专业度和逻辑性分别给 1–5 分，并选胜者或平局。保存理由、裁判模型与 prompt 哈希。模型评分不是人工真值；裁判 tokens 单独统计，未配置单价不估算金额。

## 架构与权限

`generate_report_single`、`generate_report_multi` 是两条生成工具入口，由 `generate_with_strategy` 统一限时和落库。所有模型角色复用 `agent_loop`，每次调用传入独立 prompt、工具 schemas 和 dispatcher；执行前由代码验证 allowlist。

| 角色 | 职责 | 工具 |
|---|---|---|
| 单 Agent | 检索并撰写 | 现有报告工具 |
| 多 Agent 总控 | 把子 Agent 当作工具调用 | 现有工具 + 四个子 Agent；报告请求不授权知识库写入 |
| 分析与规划 | 解析原始 JSON、提出最多四条检索问题 | 无 |
| 规范检索 | 获取真实原文及适用范围 | 仅 RAG，最多四次 |
| 报告撰写 | 依据原始 JSON 和 RAG 证据写草稿 | 无 |
| 质检审核 | 原始 JSON、真实证据、代码检查和初稿交叉核对 | 无 |

子 Agent 工具不接受替换原始输入的参数，产物和证据保存在服务端状态中。只有真实检索 chunk 算证据，模型概括不能替代原文。最多修订一次、再审核一次；仍不通过时保留可查看草稿、标记业务状态 `needs_review`，评测算失败。总控漏掉必要阶段时任务失败，不悄悄回退单 Agent。

普通聊天的 `update_report` 与 `/report/refine` 保持轻量单 Agent 路径；即使报告最初由多 Agent 生成，简单润色也不经过多 Agent 链路。

## 指标口径

- 缺陷遗漏率：正文缺陷类型覆盖与判定条目数；同类型多个缺陷位置仍须语义核对。
- 数值声明篡改率：逐路径比较原始 JSON 的数值和模型附带的数值声明。缺失、改变、凭空新增均算不一致。未提供的可选字段不填成原始数值。追加代码生成的原始数值核对表。
- 模板合规率：检测概况、异常明细、判定依据、复检与待补信息四节覆盖率。
- 引用与标准号：核对 chunk、原文 quote、引用资格与常用标准编号是否来自真实可用证据；编号模式并非所有标准号的完备解析。
- 语义质量：结构化数值正确不证明自由文本每句话正确。多 Agent 审核和可选 LLM 盲评检查证据适用性、数值语义及推理，可再人工并排查看。
- 工程代价：LLM / 工具调用次数、输入/输出/总 tokens、平均生成耗时、端到端 P95、错误率。P95 包含排队和轮询；少量样本仅供参考。同题两方案并发运行，会共享本机资源。

可用的代码指标和 LLM 分数通过 Langfuse `create_score` 关联对应报告 trace。追踪页继续展示链路，评测页展示评分；提示词与工具页可看各角色 prompt 和权限。

## 异步 API 与预算

```text
POST /report/jobs {detection: <原始检测JSON>, strategy: "single" | "multi", request_id?: UUID}
GET  /report/jobs/{id}
POST /report/jobs/{id}/cancel
```

POST 返回 202，SQLite 保存状态、输入与结果。同一 request_id、相同输入不重复生成；同一 ID 携带不同输入返回 409。默认同时运行 2 个任务，最多 20 个内存待处理任务；队列满返回 429。重启会把未完成任务标记中断，不自动重烧 Token。当前后台执行器面向单进程，多个 worker / 副本需要外部队列与任务租约。

`REPORT_JOB_TIMEOUT_SECONDS=300` 为全流程硬时限，`REPORT_STAGE_TIMEOUT_SECONDS=90` 为子 Agent 阶段时限，`REPORT_JOB_CONCURRENCY=2` 为并发数。`REPORT_JOB_MAX_TASKS=20` 为运行和等待任务总上限，`REPORT_JOB_QUEUE_TIMEOUT_SECONDS=120` 为等待执行的时限。子阶段时间不会无限累加超过总时限。关闭浏览器不会取消后台任务，请点击取消。执行中可提交补充要求；纯措辞修改复用规划与证据，范围变化重跑相关阶段，沿用原总时限。详见 [补充接口](runtime-steering.md) 与 [压力报告](../eval/runtime-capacity-report-2026-11-27.md)。

取消与报告保存通过同一 SQLite 事务检查：先取消则不能保存；先保存则保留报告并返回已完成。不能保证外部模型服务立即停止计算/计费，也不能强制终止同步 CPU 线程。

旧 `/report/generate` 保持兼容。同步调试可用 `?strategy=single|multi`；前端与成对评测均使用 jobs API，避免长请求网关超时。

实现文件：`app/report_agents.py`、`app/report_quality.py`、`app/routers/report_jobs.py`、`eval/report_architecture.py`。
