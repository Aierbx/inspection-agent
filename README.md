# 工业检测报告智能助手

基于结构化检测结果、质检规范和历史案例，通过可追踪的 Agent 与 RAG 生成带核验引用的质量异常报告草稿，并在统一工作台完成问答、版本修订和回归评测。

## 项目定位

服务接收检测前端提供的 JSON，整理异常事实、检索适用证据，为质检工程师生成报告草稿。检测算法、图像采集与模型训练不在本仓库范围内；工作台的「检测任务」提供检测 JSON 输入和报告生成入口。

知识库中的规范和历史报告是项目演示与测试资料，不作为真实工业验收授权。缺少适用规范、必要检测条件或人工确认时，系统保留检测事实并标记待复核。

## 架构

```mermaid
flowchart TD
    UI[Agent Studio 工作台] --> API[FastAPI]
    INPUT[检测前端 JSON] --> API
    API --> CHAT[聊天与报告修改 Agent Loop]
    API --> JOB[后台报告任务：202 / 轮询 / 取消]
    JOB --> STRATEGY{生成方案}
    STRATEGY --> SINGLE[单 Agent：检索与撰写]
    STRATEGY --> CTRL[多 Agent 总控]
    CTRL --> PLAN[分析规划 Agent]
    CTRL --> RET[规范检索 Agent]
    CTRL --> WRITE[报告撰写 Agent]
    CTRL --> AUDIT[质检审核 Agent]
    CHAT --> TOOLS[受权限约束的工具]
    SINGLE --> TOOLS
    RET --> TOOLS
    TOOLS --> RAG[向量 / BM25 → RRF → CrossEncoder]
    DOC[Markdown 规范与历史报告] --> INDEX[切块、版本元数据、编号保护]
    INDEX --> VECTOR[(Chroma)]
    INDEX --> BM25[(BM25)]
    RAG --> VECTOR
    RAG --> BM25
    RAG --> POLICY[产品适用范围与演示数据过滤]
    POLICY --> TOOLS
    SINGLE --> VERIFY[引用核验与判定保护]
    AUDIT --> VERIFY
    VERIFY --> STORE[(SQLite：报告版本 / 会话 / 任务)]
    CHAT --> STORE
    API -.装饰器与调用埋点.-> LF[Langfuse]
    EVAL[评测管线与数据集] --> API
    EVAL --> RESULT[断言、人工复核与方案对比]
    UI --> EVAL
```

所有 Agent 复用手写 `agent_loop`。多 Agent 采用 sub-agent-as-tool：总控调度子 Agent，子 Agent 使用独立 Prompt、消息与工具权限；阶段产物保存在服务端，以结构化数据传递。

## 功能清单

|模块|能力|
|---|---|
|对话工作台|普通／RAG 问答、完整回答与两种 SSE 策略、多 session 历史、执行中补充与停止|
|检测任务|输入或载入检测 JSON，校验数据，选择单／多 Agent，后台生成、查询与取消报告|
|报告画布|挂载指定版本，区分咨询与修改意图，修订生成新版本，查看历史版本，将旧版恢复为新版本|
|知识库|Markdown 切块、变更预览和同步、现行／归档版本区分、四路检索、编号精确匹配保护|
|质量保护|演示资料排除、产品族适用性检查、引用原文摘录核验、缺少证据时阻止确定性验收判定|
|监控|Langfuse 总览、完整请求调用树、模型与工具输入输出、RAG 证据、追踪转回归用例|
|评测与数据集|实时评测、历史重判、失败重跑、局部抽测、基线比较、人工复核、题库管理与 JSONL 导出|
|方案比较|单／多 Agent 同输入对比、代码质量指标、模型调用与 Token 开销、可选 LLM 盲评|
|工程保护|有界并发与排队、超时与取消释放、请求去重、原子版本提交、镜像健康检查与失败回滚|

### 报告生成与修订

默认单 Agent。多 Agent 按「分析规划 → 规范检索 → 报告撰写 → 质检审核」执行，审核不通过时最多修订一次并再次审核。[架构与指标口径](docs/report-agent-comparison.md)

聊天挂载报告时传入 `report_id` 和 `version_id`，正文从版本表临时加载，不反复复制到聊天历史。用户明确要求修改时调用 `update_report`；简单润色使用单 Agent 修订链路。旧版可阅读；需要回退时，将其恢复为新版本，保留原有历史。

执行中可补充当前任务，也可排队为独立问题。补充在完整工具调用批次结束等安全边界加入，最终提交前检查修订号。纯措辞调整可复用多 Agent 的规划与证据；范围变化重新执行相关阶段。[补充接口与限制](docs/runtime-steering.md)

### RAG 与引用

默认策略 `hybrid_rerank`：向量与 BM25 各召回候选，经 RRF 融合去重，再用 CrossEncoder 对 `(query, chunk.text)` 打分。编号保护保留 `W-21`、`HX-QIM-PIPE-2025` 等完整标识；语义精排后保留编号精确命中位置。默认最多精排 20 个去重候选，返回前 5 个。

`current` 约束现行可引用资料，`history` 支持归档版本查询。历史可读不等于允许用于当前验收；索引 schema 5 保留 `applicable_product`，供产品范围门禁校验。

报告生成（原有 generate、单 Agent、多 Agent 及报告修订链路）仅向模型提供可引用证据：向量与关键词检索先按 `citation_eligible=true` 筛选，工具结果再经过产品适用性与引用资格检查，不可引用片段不写入模型上下文或引用候选。当前历史模式的参考片段会被标为不可引用，因此也被报告链路排除；普通聊天的历史查询仍可读取这些资料。

模型输出 `[引用:chunk_id]` 与原文摘录；服务端检查真实召回、引用资格、重复引用和原文子串，再渲染为 `[来源：文档编号｜章节]`。伪造引用、适用性冲突或无依据的确定判定会触发安全处理。

## 快速启动

以下命令在仓库根目录执行，适用于 Windows PowerShell。Docker 方式需要 Docker Desktop；本地 Python 方式使用 Python 3.11。模型凭据只配置在后端。

### 配置环境

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.Template .env }
```

在 `.env` 填写 `API_KEY`、`BASE_URL`。默认模型为 `deepseek-flash`，通过 `model_name` 修改。源资料为 `data/catalog.json`、`data/standards/`、`data/reports/`。

当前合成知识库包含6个产品族、12份新旧版规范和17份历史案例，覆盖同名缺陷的跨产品、跨区域及跨版本差异。[10份手工检测JSON与预期观察点](data/test_inputs/README.md)可直接粘贴到工作台「检测任务」；这些资料只用于测试，不作为真实工业验收依据。

### Docker：复用已有 Langfuse

配置现有项目的 `LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY` 和 `LANGFUSE_PROJECT_ID`。默认复用 `langfuse_default` 网络，不同网络名通过 `INSPECTION_LANGFUSE_NETWORK` 指定。

```powershell
# 仅在已有可用模型缓存时设置；不设置则在构建阶段下载
$env:INSPECTION_MODEL_SOURCE = './data/models'
docker compose -f compose.yaml -f compose.existing-langfuse.yaml up -d --build --wait app
```

应用容器默认通过 `http://langfuse-web:3000` 访问 Langfuse，可用 `INSPECTION_LANGFUSE_URL` 覆盖。

### Docker：同时启动 Langfuse

```powershell
docker compose -f compose.yaml -f compose.langfuse.yaml up -d --build --wait
```

首次打开 [Langfuse](http://localhost:3000/) 创建项目，将项目公钥、密钥和 ID 写回 `.env`，再执行同一命令加载配置。Langfuse 配套 PostgreSQL、ClickHouse、Redis 和 MinIO；应用会话与报告使用 SQLite。Compose 默认开发凭据仅用于本机环境，共享部署前应设置独立的 `OBS_*` 凭据。

### 本地 Python：启动后端

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.15.0
python -m pip install -r requirements.txt
python -m scripts.seed_data
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`scripts.seed_data` 初始化数据库并检查知识库，首次使用或资料／索引 schema 变化时同步索引。本地模型默认缓存到 `data/models/`，首次使用需要下载；Docker 镜像包含 embedding 与 rerank 权重。开发时可为 Uvicorn 添加 `--reload`。

不使用 Langfuse 时保留项目密钥为空。本地运行配置 `LANGFUSE_BASE_URL=http://localhost:3000`；容器运行时必须使用容器可达地址。

- [Agent Studio 工作台](http://127.0.0.1:8000/)：FastAPI 同时提供 HTML、脚本和业务接口，无需另起前端服务。
- [Swagger API 文档](http://127.0.0.1:8000/docs)。

### 重建与停止

```powershell
docker compose -f compose.yaml -f compose.existing-langfuse.yaml up -d --build --wait app
docker compose -f compose.yaml -f compose.existing-langfuse.yaml logs --tail 100 app
docker compose -f compose.yaml -f compose.existing-langfuse.yaml stop app
```

修改 `.env` 后需重建容器以加载新环境。端口冲突可设置 `INSPECTION_PORT`；Docker 默认仅绑定 `127.0.0.1:8000`。`data/`、`eval/reports/` 挂载保留，更新镜像不会主动清空数据。部署前应等待运行中的任务结束。

## 工作台使用

1. **检测任务**：载入示例或粘贴检测 JSON，选择单／多 Agent，生成报告并查询结果。
2. **Agent 对话工作台**：选择报告和版本后咨询或提交修改；不挂载报告时进行普通问答。
3. **链路追踪**：查看一次请求的模型、工具和真实证据；点击「加入测试集」，确认标准后启用用例。
4. **评测与数据集**：选择业务回归、报告修改、追踪题库、四路检索或单／多 Agent 对比，填写运行名称与修改说明，运行后选择历史基线对照。

追踪页展示执行事实，评测结果集中在评测页。普通业务回归没有自动生成通用忠实度分数；单／多 Agent 对比可额外启用 LLM 盲评。

## 主要接口

|接口|用途|
|---|---|
|`POST /chat`、`POST /chat/stream`|完整／SSE 回答，可绑定报告版本|
|`POST /chat/turns/{request_id}/instructions`|补充本轮要求|
|`POST /chat/turns/{request_id}/cancel`|停止本轮，返回已保存版本引用（如果有）|
|`POST /report/jobs`|创建单／多 Agent 后台报告任务，返回 202|
|`GET /report/jobs/{job_id}`|查询状态、阶段与结果|
|`POST /report/jobs/{job_id}/instructions`|补充报告任务要求|
|`POST /report/jobs/{job_id}/cancel`|取消后台报告任务|
|`POST /report/generate`、`POST /report/refine`|同步生成、修订报告|
|`GET /report/sessions`|报告列表|
|`GET /report/sessions/{session_id}`|版本列表|
|`GET /report/sessions/{session_id}/versions/{version}`|指定版本|
|`POST /report/sessions/{session_id}/restore`|将旧版恢复为新版本|
|`POST /workbench/evaluation/jobs`|发起业务评测任务|
|`GET /workbench/runtime`|当前进程任务、队列和资源统计|

报告的 `session_id` 对应聊天参数 `report_id`，与聊天自己的 `session_id` 不同。工作台每轮附加 `request_id`，用于取消、去重和提交保护。完整请求结构见 Swagger。

## 评测与质量闭环

链路为「实际请求／保存答案 → 自动断言 → 已提交的语义复核 → JSON 与 Markdown 结果 → 基线比较」。人工结论按答案 SHA256 绑定；没有人工结论时只按自动断言判定，文字标准保留为参考，不产生待复核评价。报告业务状态 `needs_review` 与评测是否通过是两个概念。

|类型|数据与检查|
|---|---|
|业务回归|`eval/cases.jsonl` 九例：数量口径、标题、演示排除、输入校验、引用、跨产品标准与历史版本|
|检索对比|`eval/retrieval_cases.jsonl` 30 题，按同块的文档、章节及关键词核对证据，统计 Hit Rate@5、MRR@5|
|报告修改与画布|多轮版本变化、修改意图、引用重验与判定保持|
|单／多 Agent|8 条成对用例：缺陷覆盖、结构化数值、模板、引用、工程代价；可选事实忠实度／专业度／逻辑性盲评|
|故障注入|临时实例更换报告 Prompt，实际调用模型，验证通过率下降后恢复，不修改正在使用的服务 Prompt|

2026-11-28 验收：正常九例 **9/9**，损坏 Prompt 后选取三例 **0/3**，恢复九例 **9/9**。Codex 复核记录答案哈希、可见模型标识与复核规则哈希。[验收报告](eval/friday-acceptance-report-2026-11-28.md)

```powershell
# 代码回归，不依赖真实模型回答
python -m pytest -q tests
node --test tests/*.test.cjs
# 九个正例和三个历史负例离线回放，不调用模型
python -m scripts.ci_replay
# 实时业务回归：先启动后端，实际调用模型并消耗 Token
python -m eval.runner --cases eval/cases.jsonl --session-db data/sessions.db
# 检索器对比：无需启动 API，需本地索引与模型
python -m eval.retrieval --output eval/retrieval-results-local.md
# SSE A/B：先启动后端；指定新文件，避免覆盖历史证据
python -m eval.run_sse_ab --base-url http://127.0.0.1:8000 --output eval/sse-ab-local.jsonl
```

自定义数据库时，`--session-db` 必须与服务一致。Docker 部署下可优先使用工作台评测，避免本机评测器指向错误数据库。离线回放使用旧答案，不能证明新 Prompt 或新模型的真实效果。[评测管线说明](eval/README.md)

## 实测对比

以下是对应日期、模型和输入规模下的历史测量，不能作为所有请求的保证值。

### 四路检索

2026-11-25，30 题，取前 5；预热后串行检索，CrossEncoder 使用 CPU。

|指标|向量|BM25|Hybrid|Hybrid + Rerank|
|---|---:|---:|---:|---:|
|Hit Rate@5|26/30|27/30|29/30|30/30|
|MRR@5|0.6117|0.6583|0.8139|0.8833|
|编号题 Hit@5|9/13|13/13|13/13|13/13|
|P95 检索耗时|30 ms|3 ms|35 ms|2902 ms|

精排改善证据排序，同时增加 CPU 延迟。[逐题结果与口径](eval/retrieval-results-2026-11-25.md)

### SSE 流式 A/B

A 为非流式工具决策、末轮流式回答；B 为各轮模型输出均流式。工作台默认 A，可切换 B。下表由 2026-11-14 的 24 对真实记录计算均值，普通与检索问答各 12 对。

|场景|A 首字耗时|B 首字耗时|A / B 模型调用次数|A / B 总 Token|
|---|---:|---:|---:|---:|
|普通问答|1408 ms|514 ms|2.00 / 1.00|1442 / 1195|
|检索问答|4384 ms|613 ms|3.08 / 2.08|6870 / 4937|

首字耗时从客户端发起到第一个非空正文增量；B 可能包含检索前中间文字，不代表最终有证据答案已经完成。此实验早于默认 rerank 配置，不与后续压测直接横比。[原始记录](eval/sse-ab-results-2026-11-14-live-delta.jsonl)

### Docker 压测

2026-11-26，真实 DeepSeek，三场景 × 并发 1／5／10，共 99 个正式请求，全部成功。下表为端到端总耗时 P95。

|场景|并发 1|并发 5|并发 10|
|---|---:|---:|---:|
|普通问答|3.09 s|3.60 s|4.40 s|
|检索问答|9.53 s|18.95 s|34.67 s|
|同步报告生成|27.21 s|47.84 s|64.72 s|

该轮主要瓶颈为本地 CPU CrossEncoder 精排。[环境、逐请求数据与瓶颈分析](eval/load-test-report-2026-11-26.md)

2026-11-27 增加了有界并发、模型单次加载和 CPU 推理互斥。真实混合场景下，8 个聊天与 2 个后台报告均完成；该样本单 Agent 报告约 22 秒，多 Agent 约 80 秒，应用内存高水位约 2 GiB。隔离替身的 128 请求突发验证了超额拒绝与取消释放，不代表 128 路真实模型吞吐。[容量测试](eval/runtime-capacity-report-2026-11-27.md)

**下一步优化**：在固定回归集上验证精确编号查询跳过精排、降低语义精排候选数，补充长时间混合负载测试。当前阈值控制接收量与排队，不保证所有任务都能在等待期限内开始执行。

## 配置与上下文管理

|配置|默认值|含义|
|---|---|---|
|`RETRIEVE_STRATEGY`|`hybrid_rerank`|支持 vector／bm25／hybrid／hybrid_rerank|
|`RERANK_CANDIDATE_K`|20|精排候选上限|
|`CHAT_HISTORY_MAX_TURNS`|10|最多携带的历史轮数|
|`CHAT_CONTEXT_TOKEN_BUDGET`|12000|聊天开始时的估算上下文预算|
|`CHAT_CONCURRENCY / CHAT_QUEUE_LIMIT`|8 / 16|聊天执行／等待数量|
|`MODEL_CONCURRENCY / MODEL_QUEUE_LIMIT`|8 / 16|共享模型客户端执行／等待数量|
|`RAG_CONCURRENCY / RAG_QUEUE_LIMIT`|2 / 8|检索执行／等待数量|
|`REPORT_JOB_CONCURRENCY / REPORT_JOB_MAX_TASKS`|2 / 20|后台报告执行数／运行与排队总数|
|`REPORT_JOB_QUEUE_TIMEOUT_SECONDS`|120|报告等待执行期限，秒|
|`REPORT_JOB_TIMEOUT_SECONDS / REPORT_STAGE_TIMEOUT_SECONDS`|300 / 90|报告总时限／子阶段时限，秒|

更多配置见 [.env.Template](.env.Template) 和 [Settings](app/config.py)。限流按应用进程计算，超额请求返回 429；报告的 20 个接收名额包含等待任务，并非 20 个同时生成。

聊天按完整轮次裁剪历史，固定输入超预算时拒绝；报告正文动态挂载，子 Agent 获取阶段数据。当前没有自动对话总结、长期记忆检索或统一循环内 Token 压缩；SQLite 历史不会因 Prompt 裁剪自动删除。

## CI/CD

```text
push / PR → pytest + Node + 正负离线回放
默认分支 push 且通过 → 构建镜像 → 发布 ghcr.io/<owner>/<repo>:<commit SHA>
手动选择已通过的 SHA → 检查目标空闲 → 拉取与更新 → 健康检查 → 失败回滚
```

自动测试由 `.github/workflows/ci.yml` 编排；真实模型评测和部署分别由 `live.yml`、`deploy.yml` 手动触发。真实模型调用使用 evaluation secrets，部署通过受信 Windows Runner 调用 `scripts/deploy.py`，不会在每次提交时自动更新当前电脑。

本地验收包含 120 项后端、12 项前端测试，以及独立 Docker 项目的实际启动失败回滚。

2026-11-28 已完成首轮远端验证：提交 `dd5fa5676e2c6e6e166a8dc86ad22cbcc06478cc` 推送到默认分支 `dev` 后，GitHub Actions 的自动测试和镜像发布均成功。[查看本次流水线](https://github.com/Aierbx/inspection-agent/actions/runs/46102793196)

发布的镜像已成功拉取到本机，版本标签与提交一致。无网络临时容器验证了两套模型权重均已打包，工作台 `/` 和配置接口 `/workbench/config` 均返回 200；该检查未调用真实模型 API，也未替换现有服务。

```powershell
docker pull ghcr.io/aierbx/inspection-agent:dd5fa5676e2c6e6e166a8dc86ad22cbcc06478cc
```

镜像摘要：`sha256:bee8939cde36a6b063504e1141af1df2dc5c56f135044834fd84096254500293`。提交 SHA 标识源代码版本，摘要标识本次发布的具体镜像内容。

部署脚本已通过本地回滚演练，但用于本机部署的 self-hosted Windows Runner、production 环境变量及手动真实评测的 evaluation 环境仍需配置。因此，当前已打通“推送 → 自动测试 → 自动发布镜像”，尚未打通“从 GitHub Actions 更新本机服务”。[配置与部署限制](docs/cicd.md)

## 目录结构

```text
inspection-agent/
├── app/
│   ├── agent/                 # 共享循环、工具注册、调用追踪
│   ├── rag/                   # 切块入库、编号保护、四路检索与精排
│   ├── routers/               # Chat、报告、任务、评测与观测接口
│   ├── workbench/             # HTML、CSS、JavaScript 工作台
│   ├── canvas_chat.py         # 报告动态上下文与修改工具绑定
│   ├── report_agents.py       # 单／多 Agent 报告生成
│   ├── report_quality.py      # 代码质量检查
│   ├── report_store.py        # 报告版本与任务持久化
│   ├── evidence_policy.py     # 产品适用范围与演示证据过滤
│   └── workload.py            # 模型、HTTP 与检索并发保护
├── data/                      # 源规范、历史报告与本地持久化数据
├── eval/                      # 数据集、断言、评测器、实验与报告
├── tests/                     # Python 与前端逻辑回归测试
├── scripts/                   # 初始化、压测、故障注入、回放与部署
├── .github/workflows/         # CI、真实评测、镜像发布与部署
├── docker/                    # 镜像模型打包
├── doc/                       # 周任务表、项目资料与截图
├── docs/                      # 专题使用说明与实现计划
├── Dockerfile
├── compose.yaml
├── compose.langfuse.yaml
├── compose.existing-langfuse.yaml
├── compose.deploy.yaml
├── .env.Template
└── requirements.txt
```

## 已知边界

- 产品范围识别采用当前知识库的明确别名和上下文规则，不能覆盖所有产品及自然语言表达。
- 引用可追溯、代码检查通过，不等于自由文本语义完全正确；结构化数值核对不覆盖所有正文数值推理。
- 评测样本规模较小，合成资料的检索成绩和单次盲评不能直接外推到真实生产数据。
- 多 Agent 增加调用、Token 与延迟；简单修改保留单 Agent 路径，方案质量由同输入评测比较。
- SQLite、任务状态和并发保护面向当前单机部署；跨进程共享队列、多实例调度及高可用不在当前范围。
- 健康检查验证服务存活，不替代业务回归；镜像回滚不撤销数据库迁移，发布期间仍应避免新增任务。
- 工作台面向本机使用，尚未提供完整的多用户认证、租户隔离和公网访问控制。
