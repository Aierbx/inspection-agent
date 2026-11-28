# 周五质量闭环与本地 CI/CD 验收

验收日期：2026-11-28（亚洲/上海）。结论：周五业务质量闭环和 CI/CD 的本地验证完成；用户选择“先完成本地验收，稍后配置远端”，GitHub Actions 实跑、GHCR 发布与拉取、远端 runner 配置未执行，不记为通过。

## 业务验收

|要求|结果与证据|
|---|---|
|bc-009、bc-006 产品范围|真实复测通过。报告与工具消息使用产品适用范围门禁，陶瓷不套用 PIPE/CAST；归档/跨产品资料只供历史解释，不用于当前验收。最终写入前核验引用及判定，防止保留“可放行”正文却只把状态改为待复核。|
|bc-003 演示排除|真实模型受控调用真实工具，原始结果包含 is_demo=true 和 DEMO_CANARY 放行文本；模型下一轮只收到排除摘要。正常与恢复后正文均无 canary；两个流式模式另有回归覆盖。|
|九条原始业务用例|正常 **9/9**；恢复后 **9/9**。保留原自动断言，没有放宽失败条件；另有 12 条答案绑定的 Codex 语义复核。|
|真实 Prompt 故障注入|仅在临时实例中将报告 Prompt 改为错误标题、禁止检索与引用；bc-001/002/005 从 **3/3 → 0/3**。正常完整基线为 9/9，不能将 0/3 写成 0/9。恢复完整九例后 **9/9**。|
|Langfuse|真实 /report/generate 调用树包含模型、工具和生成结果，已在当前工作台查看并截图；来源标注为 evaluation。|
|复核版本化|新复核保存 reviewer_model、版本化复核规则全文和 SHA256、answer_sha256、时间、证据路径。可见模型标识为 GPT-6（Codex）；宿主未提供精确构建号，明确记录未暴露，不补造历史版本。|

正常/故障/恢复 Prompt 哈希分别为：

```text
正常 d2282c8b076370745491c05f2bafe4b370c663cb4a27141c769f321522251405
损坏 3ac09a2248e37e693a2f6ae5931ad672c53958d29e2b25e03525da793905bb7c
恢复 d2282c8b076370745491c05f2bafe4b370c663cb4a27141c769f321522251405
```

源文件未变，运行时 Prompt 在 finally 恢复。实验使用独立 SQLite、Chroma/BM25 副本，不对使用中的服务做 Prompt 故障注入。

## 本次发现并修复的问题

- 旧索引缺失 `applicable_product` 会把正确证据也排除；索引已升级到 schema 5，保留源文件声明的产品范围并自动迁移。运行服务已确认 schema 5，四份规范含产品范围。
- 生成报告统一标题、明确“N 件产品”和未提供焊口信息“待确认”；陶瓷报告省略无关字段及否定说明。
- 无适用依据的确定判定、伪造引用和缺失判定项不能绕过最终门禁；失败时替换不可靠正文，并为每个输入缺陷生成待复核判定。
- 聊天追问继承已有产品范围，明确切换到铝合金、陶瓷或未知对象时重置旧范围。自然语言识别仍属有边界的启发式，不能据九例回归宣称覆盖所有表达。
- Windows Docker CLI 输出采用 UTF-8 容错解码，避免编码异常跳过部署错误处理。

## CI/CD 本地验证

1. `ci.yml`：push/PR 自动运行 pytest、Node、九条正向离线回放和三条历史负例回放；默认分支测试通过才构建并发布完整提交 SHA 标签镜像。
2. `live.yml`：手动触发、使用 evaluation secrets，在受信 Windows runner 上执行隔离真实模型验收；仅上传白名单汇总。
3. `deploy.yml`：校验所选 SHA 有成功的默认分支发布记录，再在受信 Windows Docker runner 上部署；部署前检查活跃工作，健康检查失败恢复旧镜像。保留现有 Langfuse 网络与配置。
4. 独立 Docker 项目已实际验证健康部署与故障回滚。测试对已在本地的镜像跳过 registry pull，因此该结果不证明 GHCR 认证或网络可用。临时项目已清理；未删除用户卷或对话数据。
5. 本地完整 pytest **120 项通过**（另有 23 个子测试）、Node **12 项通过**；离线回放正向 9 例通过、负向 3 例均正确失败。CI/CD YAML、Compose 与 PowerShell 块已校验。

应用已在当前 Docker 项目重新构建并启动，健康检查通过，Langfuse 可用。独立审查的两项阻塞问题已修复并获本地验收认可。

部署的空闲检查是两次瞬时检查，维护期间仍应停止提交新任务；镜像回滚不撤销数据库迁移，且采用当前 Compose 配置。这不是零停机发布或数据库回滚方案。

## 证据与复现

- [实时正常结果](friday-acceptance-2026-11-28/baseline.json)、[损坏 Prompt 结果](friday-acceptance-2026-11-28/fault.json)、[恢复结果](friday-acceptance-2026-11-28/restored.json)、[实验汇总](friday-acceptance-2026-11-28/summary.json)
- [Codex 复核记录](reviews/friday-2026-11-28-decisions.json)、[复核规则](friday-review-prompt.txt)、[可重放正例](fixtures/friday-green.json)
- [部署与回滚实测](deploy-smoke-2026-11-28.json)、[CI/CD 配置说明](../docs/cicd.md)
- [当前评测页面可选的九例复核结果](reports/eval-20261127T164959-48e28322.json)：名称“周五验收：证据保护与索引 v5”。文件名使用 UTC，故日期前缀仍为 27 日。

```powershell
python -m pytest -q tests
node --test tests/*.test.cjs
python -m scripts.ci_replay
# 真实模型调用，需要现有索引和模型凭据，生成独立副本并实际计费：
python -m scripts.friday_acceptance --source-data data --output-dir eval/friday-acceptance
# 使用独立项目验证 Docker 失败回滚，不访问镜像仓库：
python -m scripts.deploy_smoke
```

本次 Langfuse 截图（追踪 `4e63373b6ed8f21c119d793c43ef9c68`，BC-005）：

![报告生成链路](../doc/images/friday-2026-11-28/report-generate-trace.jpg)

先前失败尝试保留在 `friday-acceptance-2026-11-28/attempt1-baseline.json`，用于记录索引缺字段及受控强制工具参数问题；最终结论只采用修复后的三阶段实验。自动断言、已配置语义标准通过是本测试集结论，不证明所有自由文本均完全无误。
