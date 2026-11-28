# Evaluation Pipeline Implementation Plan

**Goal:** 在现有项目内实现可解释的HTTP回归评测和离线回放。

**Architecture:** runner负责接口与报告，assertions负责可复用规则。语义判断保留人工复核，缺失证据不得自动判通过。现有应用接口保持原样。

**Tech Stack:** Python、httpx、sqlite3、unittest。

- [x] 核实9条现有用例、接口路由与SSE回合格式。
- [x] 先添加行为测试并确认缺失模块导致失败。
- [x] 实现JSON/JSONL读取、筛选、接口调用、规则与人工复核结果汇总。
- [x] 实现只读会话检索证据、JSON/Markdown报告、版本和数据快照。
- [x] 补充旧用例的422、标题、引用及人工语义标准。
- [x] 用历史真实badcase回放，标明来源与原始token/耗时。
- [x] 完成实际接口验证和最终回归检查（30项测试通过；3条真实聊天为1失败、2待复核）。
- [x] 完成逐项功能说明 `eval/README.md`。

验证命令：`rtk proxy D:\PythonEnvs\CondaEnvs\inspection-agent\python.exe -m unittest discover -s tests -p test_eval_pipeline.py -v`。

实际模型验证仅使用用户此前明确批准外发的三个聊天问题。bc-004使用本地FastAPI ASGI验证，避免外发报告输入。
