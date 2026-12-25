# 作品提交说明：ProseCalibrator（学术成稿精准校准台）

## 好任务

本技能聚焦科研论文讨论与投稿终稿中的“过度设防与空泛退让清理”需求。真实科研写作中，作者在多轮修改后往往残留大量无材料依据的防御性套话——例如先虚构“适用于全部场景”再急忙否认、叠加多层模糊副词、用冗长官话铺垫已知结论，或列举实验记录里从未提及的臆测混杂因素并呼吁读者继续存疑。这些问题冲淡了核心实证发现的表达力度；但如果粗暴删除所有谨慎词，又极易误删非随机设计、单点小样本、无显著差异结论等关键科学限定，导致事实失真。

本技能适用于“持有配套研究记录、完整初稿及编辑要求”的离线改稿场景，典型输入为 `case.json`、初稿文本（支持 `.txt` / `.md` / `.tex` / `.docx` / `.pdf`）与实验记录材料（如 `evidence.md`），期望输出为符合运行时 `output_contract` 与 DW02 规范的完整修订正文、可追溯改动明细及材料依据。明确界定的不处理范围包括：脱离研究记录编造或改写实验统计值、擅自修改任务声明的锁定段落或忠实翻译文本，以及对本就准确得体的原稿为凑删减量而强行改写。

## 好作品

作品采用完全离线、纯 Python 标准库优先（所有可选文档解析库均置于 `try ... except ImportError` 保护内）的模块化架构，职责切分清晰：

- **规范入口与分层参考（`SKILL.md` + `references/*.md`）**：`SKILL.md` 以约 80 行自然中文阐明四项保真底线、逐句分诊原则与“扫描 -> 智能体直写 -> 自动对齐审校”三阶段闭环；细化判别案例、防失真红线与契约规范拆分至 `references/triage_taxonomy.md`、`references/fidelity_redlines.md` 与 `references/delivery_contract.md`，兼顾可读性与上下文精简。
- **离线扫描与锚点冻结（`prose_calibrator/models.py` + `prose_calibrator/clause_scanner.py`）**：基于强类型枚举与不可变数据类构建句子单元，采用小数点与常见英文缩写保护掩码对中英混排稿件稳定切句；同步抽取数值统计量、文献标号、阴性结果标记及 11 类科研设计局限，并与研究记录交叉比对，明确区分“材料有据的必保边界”和“仅现于原稿的疑似无据局限”，辅以四类过度设防热点标注，生成精炼的 `/app/work/calibration_brief.md`。
- **保真守卫与非阻断合同发布（`prose_calibrator/boundary_guard.py` + `prose_calibrator/contract_publisher.py`）**：审校阶段逐项检查数值/引文漂移、阴性结论留存与防误改、有据边界完整度、观察性研究防因果拔高与防反手宣称无混杂、锁定片段原样性以及改动前原文逐字匹配；`audit --autofix` 自动将嵌套契约键提升至顶层，按运行时 `output_contract` 枚举精确映射 `status`（绝不把完整可读正文降级为 `partial`），同步落盘 `revised-manuscript.md`、`edit-diff-ledger.csv`、`hedge-audit.json` 与 `editing-rationale-report.md`，并将 `result.json` 无损压紧至 `22,528 B` 以内；软性启发式提示以非阻断告警呈现，确保合法完整交付始终稳定通过。
- **双入口与跨案复用（`bin/prose_calibrator_cli.py`、`scripts/run_skill_safe.py`、`config/runtime_spec.yaml`、`samples/ecological_microbiome_demo/`）**：复用至任意新稿件时，只需将新 `case.json` 与材料目录挂载到输入路径并依次调用 `scan` 与 `audit --autofix`；`scripts/run_skill_safe.py` 为正常、缺失、空输入三种状态提供零异常退出保障。

## 好效果

全部验证均在本地离线环境利用自建农田生物炭微生物组合样例与自动化测试套件完成，不编造任何外部评测分数：

- **内建离线自检（`bin/prose_calibrator_cli.py selftest`）**：6 组确定性用例全部通过，覆盖中英混排长句微创去冗零漂移、准确原稿零改动（`changes=[]`）合法交付、8 类高危保真陷阱精准检出（漏数值、造假 `p` 值、漏引文、抹阴性结果、删有据边界、观察性注入绝对因果、篡改锁定声明、伪造 `before` 摘录）及非阻断告警策略验证、嵌套契约键自动提升与 `answered` 字符串枚举映射、`>35 KB` 负载无损压缩至 `<= 22,528 B`，以及缺失/空目录 `exit 0` 诚实降级。
- **仓库静态合规与三态烟测**：单包规范校验实现零错误零警告（无二进制、无缓存文件、无敏感凭证或宿主机路径、全部可选依赖经受控导入保护）；三态烟测在正常、缺失目录与空对象输入下 3/3 通过且稳定输出合法 JSON。
- **16,384-token 本地端到端沙箱回放**：在自建农田生物炭田间观察样例（`samples/ecological_microbiome_demo/`）上驱动大模型完整跑通 `scan -> 撰写 result.json -> audit --autofix` 闭环，一次性产出自然流畅的中文修订正文与全部 5 份同步文件，`result.json` 体积远低于 `22,528 B` 上限，契约键与声明文件路径零缺失，数值引文零漂移且单点单季非随机边界及锁定资助声明完整保留。
- **已知局限**：正则热点扫描与边界匹配仅提供结构化线索，对高度隐晦的跨句修辞退让或同义改写仍需智能体结合研究记录全文审慎研判；若输入为缺少可提取文本层的纯扫描版 PDF，程序仅能诚实写入 `unreadable_file` 缺口而不作猜测补写。
