# CI/CD 操作与验收

`Quality and image` 在 push、PR 和手动触发时执行 Python 测试、Node 测试和离线回放。测试使用假的 API key、不可访问的模型地址和离线模型模式，不需要真实服务。真实恢复运行的九例答案必须全部通过当前断言及答案 hash 绑定的版本化复核，三个历史坏答案必须全部被评测器拒绝。正例与负例报告分别保存到 replay-positive、replay-negative，保留 14 天；离线重放不代表重新调用了真实模型。

只有默认分支的 push 且测试全部成功后，才构建并发布 `ghcr.io/aierbx/inspection-agent:<完整40位提交SHA>`。PR、fork 和手动测试不发布。构建使用 Dockerfile 中的 CPU torch、依赖和模型下载，需要网络及足够磁盘；镜像包含模型，不能省略 `model_source=./docker` build context。默认分支由 GitHub 仓库设置决定。仓库 Actions 必须允许 GITHUB_TOKEN 写 packages，并允许所用 actions。

## Windows Docker Desktop 部署

目标默认为当前 Windows 电脑的 Docker Desktop Linux containers。远程 Windows 主机也可采用同样配置。手动 `Deploy released image` 验证指定 SHA 在默认分支上存在成功的质量与镜像工作流，再在 production 环境的受信 runner 执行部署。自动 push 不会触发部署。

准备 Python 3.11+（命令 `python`）、PowerShell 7（`pwsh`）、Docker Desktop、Compose v2+，runner 账户须能访问运行中的 Docker Desktop。安装并注册 GitHub 官方 self-hosted runner，标签 `inspection-production`（Windows/X64）。不要让此 runner 执行不受信任的 PR；私有仓库也应限制 Actions/runner group。production environment 应限制默认分支并按团队需要配置审批人。Windows Desktop 通常要求登录交互用户，避免将 runner 装为无法访问 Desktop 的服务账户。

在 production environment 配置变量 `INSPECTION_DEPLOY_TARGET` 为已有应用的绝对目录，例如 `D:\project_files\学习\agent\inspection-agent`。该目录须有私有 `.env` 和现有数据目录；项目名默认为 `inspection-agent`，须与现有 Compose 项目一致。部署只替换这个项目的 app，要求恰好存在一个 app 容器，首次安装先用原有 Compose 流程启动应用。对自定义项目名可在本地命令传 `--project`，工作流固定使用默认项目名。

部署读取独立的 `compose.deploy.yaml`。请在目标 `.env` 明确保留 `INSPECTION_PORT`、绝对路径的 `INSPECTION_DATA_DIR`、`INSPECTION_EVAL_DIR`（如果原来用过自定义目录）。缺省目录为目标下的 data 和 eval/reports。app 同时加入默认网络和既有 external observability 网络，名称默认 `langfuse_default`，可用 `INSPECTION_LANGFUSE_NETWORK` 覆盖；该网络及 Langfuse 服务须预先运行。环境与现有 Compose 一致：`INSPECTION_LANGFUSE_URL` 默认 `http://langfuse-web:3000`，`INSPECTION_LANGFUSE_BROWSER_URL` 默认 `http://localhost:3000`。不要把容器内采集地址设为 localhost。此部署不部署或修改 Langfuse。

GHCR 私有包需要在 runner 用户下预先用最小 read:packages 权限登录；public 包可匿名拉取。不要把 registry token 或 `.env` 放到仓库、Actions 日志或 artifacts。

本地调用同一部署实现：

```powershell
python scripts/deploy.py --image ghcr.io/aierbx/inspection-agent:<40位SHA> --target 'D:\你的部署目录'
```

部署先保存当前容器本地 image ID，并通过容器内 `/workbench/runtime` 检查聊天、同步报告、模型、RAG 的运行/等待计数及报告作业；有任务或状态不可验证时拒绝部署。拉取新镜像后立即再检查一次，随后执行 Compose `up --no-deps --wait` 并等待 `/workbench/config` 健康检查。这是状态快照，无法阻止检查之后新进入的请求；应在空闲维护窗口执行。拉取失败不重建服务；启动或健康检查失败则用原 image ID（禁止再次 pull）恢复并再次等待健康，工作流仍返回失败。首次无已有容器会拒绝部署。全程没有 down、卷删除或数据库重置。健康检查只验证 HTTP 服务存活，不替代业务回归。镜像回退不能撤销数据 schema 变更；有迁移时须单独准备数据备份与兼容策略。部署有短暂重启窗口。

## 手动真实模型验收

`Manual live acceptance` 仅手动运行默认分支代码，在 evaluation 环境使用受信 Windows/X64 runner，标签 `inspection-evaluation`（可在同一台机器注册并限制标签）。需要 Docker Desktop 和 PowerShell 7。

evaluation secrets：`EVAL_API_KEY`、`EVAL_BASE_URL`。evaluation variables：`EVAL_MODEL_NAME`（真实模型名）、`INSPECTION_EVAL_SOURCE_DATA`（已有索引知识库的绝对目录，须包含 bm25_index.pkl、chroma、index_manifest、standards、reports、catalog.json）、`INSPECTION_EVAL_IMAGE`（已构建并包含 Python 依赖和模型的本地或可拉取镜像）。建议该镜像使用完整提交 SHA。runner 账户应已能读取镜像和目录。不得依赖 GitHub hosted runner 自带业务数据。

工作流以只读方式挂载 checkout 与知识库，在临时隔离副本执行真实九例基线、损坏提示词故障注入、恢复九例。真实模型调用会产生费用。只上传白名单汇总指标和提示词 hash，原始答案、工具结果与会话库不上传。临时原始报告在 finally 清除；异常中止时 runner 管理员应清理相应 `RUNNER_TEMP/inspection-live-<run-id>`。模型 API 错误也会使作业失败。

## 本地验证与远端状态

可执行 `python -m unittest discover -s tests -p test_deployment.py -v`、`python -m scripts.ci_replay`；完整 CI 使用 `python -m pytest -q`、`node --test tests/*.test.cjs`。部署单测覆盖成功等待健康、拉取失败不重建、启动失败恢复原镜像、回退失败及 mutable tag 拒绝。它们通过模拟 Docker 验证控制流，不代表真实目标部署成功。

本次仅提供并本地验证工作流及控制逻辑。尚未提交/push，也未获得可用 GitHub 发布认证，不能宣称 GitHub Actions 已绿、GHCR 已发布或生产部署完成。提交所有必要源码（包括 Dockerfile、脚本、eval fixture）并 push 后，在 Actions 查看实际运行结果；成功发布后才可手动部署该 SHA。
