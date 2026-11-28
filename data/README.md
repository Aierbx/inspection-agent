# 检索资料使用规则

## 目录
- `standards/`：完整的质量检验与验收手册。一个产品族的一个版本对应一份独立文件；章节是手册内部结构，不拆成独立规范文件。
- `reports/`：批次检验、返修、复验和在役检查报告。

当前包含6个产品族、12份手册和17份历史报告。原有压力管道预制件和铸钢承压阀体使用2024/2025版本；新增铝合金压铸壳体、PA66连接器外壳、氧化铝绝缘套管、低合金承压钢板使用2025/2026版本。现行版本以catalog.json为准，不能全局假定最新年份为2025。

新资料均为合成测试夹具，数值、试验条件、处置及历史记录不代表真实工业验收要求。新增规范包含适用范围、判定条件、缺失信息处理、批次控制、返工和放行规则。RAG 应按章节切片，并保留文档编号、产品族、版本、引用资格和产品适用范围；原始版本声明保存在源文件，索引使用归一化元数据。

手工测试检测输入见 [test_inputs/README.md](test_inputs/README.md)，包含10份可粘贴到工作台的JSON。`scripts/expand_demo_corpus.py`记录生成这些新增夹具的定义，重复执行只接受与当前生成内容一致的文件，不覆盖已人工修改的资料。

## 新增资料入口

|产品|现行规范|归档规范|历史案例|
|---|---|---|---|
|铝合金压铸壳体|[2026](standards/HX-QIM-ALDIE-2026.md)|[2025](standards/HX-QIM-ALDIE-2025.md)|[非关键区气孔](reports/HX-DEMO-2026-ALDIE-001.md) · [同尺寸密封面气孔](reports/HX-DEMO-2026-ALDIE-002.md) · [一件多缺陷](reports/HX-DEMO-2026-ALDIE-003.md)|
|PA66连接器外壳|[2026](standards/HX-QIM-PA66-2026.md)|[2025](standards/HX-QIM-PA66-2025.md)|[外观区气泡](reports/HX-DEMO-2026-PA66-001.md) · [功能区气泡](reports/HX-DEMO-2026-PA66-002.md) · [疑似裂纹复核纠正](reports/HX-DEMO-2026-PA66-003.md)|
|氧化铝绝缘套管|[2026](standards/HX-QIM-ALUMINA-2026.md)|[2025](standards/HX-QIM-ALUMINA-2025.md)|[浅坑条件齐全](reports/HX-DEMO-2026-ALUMINA-001.md) · [同尺寸关键区缺陷](reports/HX-DEMO-2026-ALUMINA-002.md) · [黑斑资料不足](reports/HX-DEMO-2026-ALUMINA-003.md)|
|低合金承压钢板|[2026](standards/HX-QIM-PLATE-2026.md)|[2025](standards/HX-QIM-PLATE-2025.md)|[分层批准返工](reports/HX-DEMO-2026-PLATE-001.md) · [同面积承压路径分层](reports/HX-DEMO-2026-PLATE-002.md) · [划伤与厚度复验](reports/HX-DEMO-2026-PLATE-003.md)|

## 版本与引用
以同一 `manual_family` 为版本链。仅 `status: current` 且 `citation_eligible: true` 的手册可以作为当前判定依据。`superseded` 文件保留用于版本过滤验证，不得用于回答当前产品的合格性。

召回报告后，逐项检查其 `standard_refs` 是否都指向当前可引用手册；不满足时，报告可供内部追溯，不可作为当前结论的引用证据。输出当前结论时，必须同时引用最新手册的文件编号和章节。

同一缺陷名称不代表同一判定规则。先匹配对象、材料、制造或服役阶段与检测方法，再检索规程。缺少壁厚、图样等级、检测方法、缺陷定性或测量单位时，输出信息不足或待复核，不得给出放行结论。

## 分块建议
手册按“总则、原材料、过程检验、无损检测、返修、放行、附表”等章节分块；报告按“概况、异常明细、处置、批次结论、判定依据”分块。每个报告分块携带报告编号、批次号、产品族、检测日期、状态和 `standard_refs`。
