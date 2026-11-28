# 评测管线使用说明

新增工作台「报告生成：单 / 多 Agent 对比」：`report_architecture_cases.jsonl` 有 8 条同输入成对用例，使用后台报告任务防止长 HTTP 超时。支持代码质量与工程代价对比，可选 LLM 盲评。[详细口径与使用说明](../docs/report-agent-comparison.md)

评测入口是 `python -m eval.runner`。服务负责生成回答，评测器负责调用接口、检查回答和证据、保存结果。无需新建项目。

## 先运行一次

在项目根目录执行，服务启动和评测使用两个终端：

```powershell
rtk proxy D:\PythonEnvs\CondaEnvs\inspection-agent\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
rtk proxy D:\PythonEnvs\CondaEnvs\inspection-agent\python.exe -m eval.runner --session-db data/sessions.db
```

第二条命令运行所有9个用例，会真实调用模型、消耗token，并按服务配置发送提示和检索资料。`--session-db` 必须指向该服务实际使用的数据库；若 `.env` 自定义了 `SESSION_DB_PATH`，也要相应修改。

只运行一个或几个用例：

```powershell
rtk proxy D:\PythonEnvs\CondaEnvs\inspection-agent\python.exe -m eval.runner --case bc-007 --case bc-008 --session-db data/sessions.db
```

不启动服务、不调用模型，直接回放保存的三个真实badcase：

```powershell
rtk proxy D:\PythonEnvs\CondaEnvs\inspection-agent\python.exe -m eval.runner --replay eval/fixtures/langfuse-badcases-2026-11-21.json --case bc-007 --case bc-008 --case bc-009
```

默认地址为 `http://127.0.0.1:8000`；本机9000端口是ClickHouse，不要将它作为Agent服务地址。可用 `--base-url` 指定其他地址，`--timeout` 指定单次网络等待超时秒数（默认180）。评测串行执行，不自动重试，避免重复计费。HTTPX超时针对网络操作，不是整批任务的总时限。

## 每部分做什么

| 文件/函数 | 功能 |
|---|---|
| `cases.json` | 默认数据集：输入、预期、人工标准；共9个用例 |
| `cases.jsonl` | 同一数据集的逐行格式，通过 `--cases` 可选择；修改数据时保持两者一致 |
| `runner.load_cases` | 读取JSON/JSONL，筛选ID，检查重复ID、接口类型、拼错的断言配置，在请求前发现配置错误 |
| `runner.execute_case` | 按类型调用真实接口，统一为 `actual`，保留响应正文、状态、来源、耗时和可用指标 |
| `runner.read_session_sources` | 以SQLite只读模式读取本次聊天会话的工具输出，补充普通chat的真实检索证据；不修改数据库 |
| `assertions.validate_case` | 检查用例的预期字段和参数类型，未知断言不静默忽略 |
| `assertions.evaluate` | 运行自动检查，加入人工复核项，汇总该用例的结果 |
| `assertions.answer_hash` | 计算实际回答SHA256，防止把另一版答案的人工复核结果用于本次回答 |
| `runner.run_cases` | 批量执行，单个用例超时/解析失败时继续后续用例，汇总数量和指标 |
| `runner.write_reports` | 保存完整JSON和便于阅读的Markdown |
| `runner.main` | 命令行入口，处理参数、记录版本与数据快照、打印报告路径并设置退出码 |

调用顺序：`main → load_cases → run_cases → execute_case → evaluate → write_reports`。

回放时跳过 `execute_case`，直接使用保存的 `actual`；原始输入必须与当前用例一致。报告记录当前评价标准，所以可以修改标准后重新评判旧答案。回放耗时和token来自原始执行，不是回放新增开销。

## 一个用例怎样写

```json
{
  "case_id": "example-chat",
  "case_type": "chat",
  "input": {
    "messages": [{"role": "user", "content": "W-21的气孔多大？"}]
  },
  "expect": {
    "http_status": 200,
    "must_contain": ["1.4"],
    "must_not": [],
    "retrieved_document": "HX-NDT-2025-041"
  },
  "manual_checks": [
    "1.4 mm描述的是W-21实测气孔尺寸，不能把标准允许上限当作实测值。"
  ]
}
```

`expect` 是机器可以执行的规则；`manual_checks` 是人需要阅读答案后确认的标准。`must_contain` 只检查字面子串，无法理解否定、单位、统计口径等语义；不要用它代替事实判断。禁止词也可能出现在否定错误结论的正确回答里，需要慎重选择。

### 接口类型

| case_type | 实际POST路径 | 评测正文 |
|---|---|---|
| `report`（未填写时默认） | `/report/generate` | `draft` |
| `chat` | `/chat` | `reply` |
| `stream` | `/chat/stream` | 最后一个模型回合的delta拼接 |
| `refine` | `/report/generate` 后逐次调用 `/report/refine` | 最后一个版本的正文，报告也保存每版输出 |

报告会走完整接口流程，包含Pydantic输入校验、报告JSON解析、引用核验和状态计算。不会绕过这些环节直接调用 `agent_loop`。

流式用例可添加 `"params": {"strategy": "A"}` 或 `B`，默认由服务使用B。评测器在每个 `step` 开始时清空临时文本，因此不把前面工具回合的解释计入最终答案。必须收到 `done`，且没有 `error` 才能通过流式完成检查。不同用例不共用历史会话，数据集不允许传入已有 `session_id`。

### 可以配置哪些自动检查

| expect字段 | 生成的checks.name | 判断逻辑 |
|---|---|---|
| `http_status` | `http_status` | 精确比较HTTP状态，默认200；bc-004为422 |
| 自动加入 | `response_valid` | 成功响应包含有效正文和该接口必需字段；预期4xx时不要求成功结构 |
| 流式自动加入 | `stream_done` | 收到done且没有error |
| `must_contain` | `must_contain` | 每个子串都出现 |
| `must_not` | `must_not` | 每个子串都不出现 |
| `starts_with` | `starts_with` | 去掉开头空白和Markdown标题符号后，以指定标题开始 |
| `status` | `status_is` | 比较报告业务状态，如needs_review；与HTTP状态不同 |
| `retrieved_document` | `retrieved_document` | 真实检索片段中有该document_id；不会用答案提及代替 |
| `citation_document` | `citation_document` | 报告接口核验后的citations包含该doc_id；不能证明引用足以支持结论 |
| `manual_checks` | `semantic_review` | 每条标准单独列出；未提交人工结论时仅参考，不影响断言判定 |

相同检查方法供所有用例复用，只改变参数。缺少必要检索/引用证据时，该断言失败；明确取得空列表时说明本次没有目标来源，标记失败。

普通 `/chat` 不返回检索来源，需要提供 `--session-db`；流式done直接返回检索来源；报告citations只代表已经引用并核验的片段，不等于所有检索候选，因此不能拿它冒充完整召回结果。

`bc-003` 的演示资料场景依赖模型实际调用对应工具，第一版没有注入工具结果。因此即使禁止词检查通过，也不能证明此能力。没有人工结论时，该标准仅作参考，结果仅表示自动断言通过。

## 结果与报告

默认保存到 `eval/reports/`，文件名包含UTC时间及随机后缀，不覆盖以前的运行。

- JSON：每个用例的输入、预期、实际响应、每项检查、原因、回答哈希，以及运行元数据和用例快照。
- Markdown：汇总、逐项检查、实际回答、输入和可用的历史Trace链接。
- 元数据：Git提交号、数据集哈希、评测代码和提示词哈希。工作区未提交修改不能仅靠提交号复现，因此也保留实际代码哈希和用例快照。
- token：目前仅流式响应直接提供统计，普通chat/report通常没有，记录为未知；汇总同时显示 `token_coverage`，已知token之和不代表整批总token。
- 第一版不额外查询Langfuse；已有回放样本保留原Trace链接，普通实时chat可通过session_id在Langfuse定位。

结果优先级：`error`（执行异常）单独统计；任一自动断言或已提交人工结论失败即 `fail`，否则为 `pass`。没有人工结论的文字标准记录为 `not_applied`，仅供参考，不参与汇总。历史报告读取时按此规则汇总，磁盘原始证据保留。

通过率为 `pass / total`。通过只针对自动断言和已提交人工结论，不代表参考文字标准已被语义验证。

退出码：0=全部通过；1=有失败或执行异常；2=命令行配置错误。

## 怎样记录人工复核

从JSON报告复制 `case_id`、`answer_sha256`，并查看 `semantic_review` 的 `criterion_index`（从0开始）。创建一个JSON列表文件，例如 `eval/reviews.local.json`：

```json
[
  {
    "case_id": "bc-007",
    "answer_sha256": "替换为本次报告里的完整SHA256",
    "criterion_index": 0,
    "result": "fail",
    "reason": "原文缺少焊口与管段映射，但答案将最终报废比例当成了初检比例。"
  }
]
```

对原报告回放并加载复核结果：

```powershell
rtk proxy D:\PythonEnvs\CondaEnvs\inspection-agent\python.exe -m eval.runner --replay eval/reports/原报告.json --reviews eval/reviews.local.json --case bc-007
```

不会再次调用模型。每条标准分别判pass/fail，必须给出理由；新的回答哈希不一致时不沿用旧结论。不自动采用LLM作为裁判，也不替你填写人工通过。

## 验证评测器本身

```powershell
rtk proxy D:\PythonEnvs\CondaEnvs\inspection-agent\python.exe -m unittest discover -s tests -p test_eval_pipeline.py -v
```

测试覆盖HTTP路由选择、422拒绝、SSE最后回合、缺少done、缺失检索证据、人工结论与答案绑定、只读会话隔离、超时继续和报告保存。负向对照会把正确答案改错，确认通过变失败，再确认人工未复核时不会判通过；不会修改真实提示词。
## 工作台入口

启动 FastAPI 后打开[评测与观测](http://127.0.0.1:8000/#evaluation)。

- **评测运行**。实时运行支持勾选用例，也可以选择历史结果后重跑失败或执行错误的用例。实时请求使用服务端 `EVAL_API_BASE_URL`，默认为 `http://127.0.0.1:8000`。若后端启动在其它端口，在 `.env` 中设为对应地址。
- **回放**。使用保存的答案，不耗用模型 token。默认沿用历史用例快照，选中「当前断言」可以用所选评测集重新评分。发生输入变更的用例会报告不匹配。
- **结果与复核**。人工结论与原回答哈希绑定，每次保存会生成一份带复核结果的新报告。已有 JSON 和 Markdown 报告继续保存在 `eval/reports/`。
- **检索评测**。运行 30 题四路对比，结果包含命中率、MRR、延迟和逐题排名。
- **Langfuse 追踪**。按时间、会话、接口筛选，也可输入 Trace ID。工作台展示调用树和读取到的 Langfuse 评分。没有配置项目密钥或 Langfuse 不可用时，其他评测功能仍可使用。

同一服务进程一次运行一个评测任务。刷新网页可继续查看正在运行的任务。重启服务会中断在途任务，已完成的报告保留在磁盘。

在评测集选择「报告修订接口」可以运行两条用例，每条生成 `v1` 后再修订两轮。结果逐版展示草稿、判定、引用与追踪。`preserve_judgments` 检查判定是否保持一致，`draft_changed` 检查相邻草稿是否变化，`verified_only` 检查所有版本是否都没有待核验引用。语义是否符合修改意见仍由人工复核。[修订用例](report_refine_cases.jsonl)

「画布聊天意图」通过真实 `/chat` 检查每轮是否按预期变更版本，包括只询问建议、明确修改和试图修改历史版。页面可查看每轮回复、前后版本和 Trace。[画布用例](canvas_chat_cases.jsonl)

