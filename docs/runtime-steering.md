# 运行中补充要求

聊天：`POST /chat/turns/{request_id}/instructions`；后台报告：`POST /report/jobs/{job_id}/instructions`。

```json
{"content":"措辞更保守，先复检再决定处置","scope":"wording","instruction_id":"客户端唯一ID"}
```

返回 202，包含递增 revision。scope 可为 auto / wording / replan。任务必须处于运行或排队状态。相同 ID 和相同内容重试不重复追加；改变内容应使用新 ID。每任务最多 8 条、12000 字符，单条上限 2000。

补充在共享 agent_loop 安全边界作为用户消息注入，完整工具调用与结果不会被拆开。最终写入事务校验收件箱修订号，已结束任务返回 409。纯措辞调整复用检索和规划，范围变化重新规划。取消优先通过现有取消接口。

报告正文继续存于版本表，不为实现补充功能复制到对话表。前端独立问题最多排队三条，在本轮完成后单独发起下一轮。

`GET /workbench/runtime` 提供当前进程的有界队列、模型许可、RAG、报告任务数、CPU 累计时间和 Linux 进程 RSS，供压力测试采样。

配置项在 `.env.Template`。阈值、实测容量与限制见 [压力测试报告](../eval/runtime-capacity-report-2026-11-27.md)。
