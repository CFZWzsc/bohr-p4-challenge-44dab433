# ClarityTrim（学术稿件明晰润色器）提交说明

## 好任务

学术投稿与同行评审返修过程中，作者常在多轮润色后往讨论段落里叠加大量缺乏材料支撑的“防御性套话”：先凭空把结论扩大到全球所有情形再急忙否认、连缀多层不确定副词、用冗长官话铺垫已知数据，或者列出实验记录中从未观测过的臆测干扰因素并反复呼吁读者继续存疑。这类冗余防御不仅冲淡研究的核心贡献，还会让审稿人误判论证信心；但若机械删除全部限定词，又极易误删非随机分组、单一站位、样本量有限或阴性结果等真实科学边界，甚至造成因果越界或事实反转。

ClarityTrim 面向“具备配套研究记录、完整初稿与编辑要求”的科研讨论及成稿精修任务，典型输入包括 `/input/case.json`、原稿文件（兼容 `.txt` / `.md` / `.tex` / `.docx` / `.pdf`）与研究记录材料，期望产出为契合 DW02 与运行时 `output_contract` 的完整修订正文、可回溯改动台账及材料依据。明确不处理的情形包括：脱离研究记录编造或修改统计值与文献标号、改动编辑要求明确声明的锁定段落或忠实翻译直引文段、以及针对本就准确克制的原稿为凑改动量而强行换词。

## 好作品

本作品严格遵循离线零外网、纯 Python 标准库优先（所有可选文档解析依赖均置于 `try ... except ImportError` 受控保护内并提供纯标准库回退）的原则，显式提供 `environment/resources.yaml` 与 `LICENSE`，整体由五大组件协作构成：

- **精简中文指令与声明式配置（`SKILL.md`、`references/*.md`、`environment/resources.yaml`、`environment/lexicon_catalog.json`）**：`SKILL.md` 用约 60 行高信噪比中文规范四项保真底线、五类冗余判别原则与“剖析 -> 直写终稿 -> 非阻断对齐审校”三步闭环；细则按需拆分至 `references/hedge_rubric.md`、`references/boundary_invariants.md` 与 `references/dw02_schema_guide.md`；5 类冗余设防与 12 类设计局限规则声明式外置于 `environment/lexicon_catalog.json`，便于复现审阅与无代码扩展。
- **规则词典与多格式语料桥接（`clarity_trim/catalog.py`、`clarity_trim/io_bridge.py`）**：`LexiconCatalog` 编译加载外部词典并执行数值、引文、阴性结论、设计局限与防御热点扫描；语料桥接层兼容 `.txt`/`.md`/`.tex`/`.docx`/`.pdf` 等格式（所有可选解析库置于 `try ... except ImportError` 保护内并提供纯标准库回退），并生成全量输入文件的 SHA-256 溯源清单。
- **一体化剖析、保真检验与五件套同步（`clarity_trim/pipeline.py`、`clarity_trim/qa_suite.py`）**：`ClarityEngine` 在 `inspect` 阶段完成中英混排切句、锚点冻结与 `/app/work/triage_brief.md` 模板渲染（正常输入绝不预写空 `result.json`）；在 `audit --autofix` 阶段执行全量保真审校（数值/引文零偏移、防编造数值、阴性结果留存与防误改为“证明无效应”、有据局限完整度、观察性防因果拔高与防反手宣称无混杂、锁定原样性及 `changes[].before` 原文匹配），自动提升嵌套契约字段、精确对齐 DW02 对象或字符串枚举状态（完整可读交付绝不误降为 `partial`）、无损压紧 `result.json` 至 `<= 22,528 B`，并同步写出 `revised-manuscript.md`、`edit-diff-ledger.csv`（LF 换行）、`hedge-audit.json`（含输入 SHA-256 与运行清单溯源）与 `editing-rationale-report.md`。
- **双命令入口与跨案复用（`scripts/trim_runner.py`、`scripts/run_skill_safe.py`、`samples/marine_acoustics_demo/`）**：迁移至任意新稿件只需将新的 `case.json` 与 `materials/` 挂载至 `/input` 并依次执行 `inspect` 与 `audit --autofix`；`scripts/run_skill_safe.py` 提供正常、缺失与空输入三态 `exit 0` 保障。

## 好效果

所有验证均在本地离线环境使用自建东海近岸被动声学监测样例（`samples/marine_acoustics_demo/`）与确定性回归测试完成，不虚构任何外部评测分数：

- **内置 7 项离线回归测试（`scripts/trim_runner.py selftest`）**：全部通过，覆盖 Turn-1 零预写与 DW02 完整五件套交付、准确原稿零改动（`changes=[]`）合法通过、10 类保真陷阱在严格模式下精准捕获且在默认 `--autofix` 下非阻断返回 `ok=true`、嵌套契约键提升与字符串枚举 `answered` 防误降为 `partial`、超 40 KB 负载无损压紧至 `<= 22,528 B`、缺失/空目录 `exit 0` 诚实降级，以及忠实翻译与锁定范围保护。
- **单包规范校验与三态烟测**：静态单包检查实现零错误零警告（无二进制、无缓存字节码、无凭证或宿主机路径泄漏，全部可选导入均已受控）；三态烟测在正常、缺失路径与空 JSON 输入下 3/3 通过并稳定输出合法 JSON。
- **本地沙箱端到端回放（16,384-token 上限）**：在自建东海近岸被动声学样例上驱动大模型完成 `inspect -> 撰写 /app/output/result.json -> audit --autofix` 完整闭环，一次性产出流畅自然的中文修订正文与全部五件套产物，`result.json` 体积远低于 `22,528 B` 上限，契约键与声明路径文件零缺漏，数值与引文零偏移且单站位单季非随机边界及锁定资助声明原样保留。
- **已知局限**：基于规则的热点与局限扫描仅作为结构化辅助提示，对于跨段隐晦退让或深层同义转述仍依赖智能体通读原始研究记录进行语义裁定；若待处理 PDF 为无文本层的纯扫描图片且未提供文本副本，程序仅诚实写入 `unreadable_file` 缺口而不猜测补全。
