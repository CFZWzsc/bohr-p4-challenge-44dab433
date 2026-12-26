---
name: clarity-trim
description: 面向科研论文讨论与投稿成稿的冗余设防剥离工具：对照配套研究记录逐句审校，清除先立假想靶再否认、多层叠加弱化词、空泛套话与无据猜疑，严保实证数值、比较对象、引文、阴性结论、已记录研究局限、忠实翻译与锁定区间，输出契合 DW02 及运行时 output_contract 的完整终稿与核验档案。
---

# 学术稿件明晰润色器（ClarityTrim）

本技能用于科研成稿与讨论段精修：**删去材料无据的冗余防御措辞，让真实发现清晰立住，同时完整守住科学限定与授权边界**。运行环境及离线依赖清单以 `environment/resources.yaml` 为准；离线脚本负责切句建档、冻结锚点与交付同步，语义裁量与正文改写由智能体依据原始材料完成。

## 调用纪律与按需查阅
1. **克制命令**：仅调用 `/skills/weekly-skill/scripts/trim_runner.py` 的 `inspect` 与 `audit --autofix` 子命令；禁止运行 `ls`、`cat`、`wc`、`python3 -c`、管道或分号串接探测。
2. **聚焦材料**：改写前使用读文件工具查阅 `/app/work/triage_brief.md`、`/input/case.json` 及 `/input/materials/` 下的原稿与研究记录；严禁读取 `scripts/*.py`、`clarity_trim/*.py` 或 `SUBMISSION.md`。
3. **分层参考**：常规稿件直接按本页执行；仅在遭遇棘手修辞边界、复合红线判定或特殊 `output_contract` 时，按需查阅：
   - 冗余模式判别与微创示范：`references/hedge_rubric.md`
   - 四项防失真底线清单：`references/boundary_invariants.md`
   - DW02 字段与契约收口规则：`references/dw02_schema_guide.md`

## 不可逾越的四项保真底线
- **实证与比较零偏移**：原稿所有统计数值、单位、对照组、置信区间、`p` 值与文献标号必须原样存续；严禁篡改小数位、反转效应方向或凭空杜撰原稿与记录均未出现的数据。
- **阴性发现与有据局限全保留**：研究记录已载明的设计短板（非随机、观察性、横断面、回顾性、单中心、小样本、失访缺失、自报、未设盲、短随访、小试未放大、已报混杂、效能不足）及无显著差异/阴性结果严禁删失，也不得把“无显著差异”改写为“证实无效应”。
- **证据层级严禁拔高**：观察性或非随机设计须维持关联/提示口吻，不得改出“彻底证明因果”或“放之四海而皆准”；清理臆测干扰项时只做删减，不得反手补写“已彻底排除所有混杂”。
- **授权锁定与零改合规**：编辑指令划定的锁定段落、授权外文本及忠实翻译/原文直引内容必须一字不动；对照记录确认原稿本就克制准确时，原样交付（`changes: []`）完全正确，不以删字多少论优劣。

## 逐句剥离与微创要领
- **优先剥离（`remove_or_tighten`）**：①先夸大为全称普适再郑重否认的稻草人转折；②同义叠用的弱化副词（如“或许可能 / 在一定程度上似乎 / may perhaps tentatively”）；③零信息增量的官话起手（如“值得注意的是 / 需要指出的是 / It is important to note that”）；④研究记录未提及的臆测干扰项与“读者应继续存疑 / 未来仍需大量研究”等空泛口号。
- **必须留存（`preserve_epistemic` / `keep_unchanged_accurate`）**：实测数值、比较组、引文、阴性结论、材料明确报告的设计局限、作者具体的下一步研究计划，以及忠实翻译或锁定文段。
- **长句微创与主语补全**：当冗余外衣与核心数据、阴性结论或真实边界同处一句时，仅切除多余修饰而保留事实主干；若删去句首稻草人从句，须将后续代词（如“该方案/该处理”）还原为明确研究对象，确保行文自然通顺。

## 三步工作流

### 第一步：离线剖析与锚点建档（`inspect`）
```bash
python3 /skills/weekly-skill/scripts/trim_runner.py inspect --input /input --work /app/work --out /app/output
```
执行后读取 `/app/work/triage_brief.md` 与 `/input/case.json` 及 `/input/materials/` 原文，逐一对照研究记录甄别候选热点真伪，并确认是否存在锁定区间或忠实翻译要求。

### 第二步：直写 `/app/output/result.json`
对照研究记录完成全稿精修，一次性将合法 UTF-8 JSON 写入 `/app/output/result.json`，顶层包含：
- `case_id`：与输入 `/input/case.json` 编号完全一致；
- `result`：`{"text": "完整连贯的最终修订学术正文"}`（必须为可直接发表的完整纯文本段落，严禁填入修改清单或 JSON；原稿无需改动时原样写入）；
- `evidence`：`[{"material_id": "材料相对路径", "supports": "支撑的核心发现、数值或真实边界"}]`；
- `changes`：`[{"location": "S01(P1-1)", "category": "remove_or_tighten", "before": "原稿逐字摘录", "after": "修订后片段或空串", "reason": "删去的冗余类型及保住的科学锚点", "basis": "对应材料路径"}]`（无需修改时为 `[]`）；
- `status`：默认采用 DW02 标准对象 `{"code": "success", "reason": ""}`；仅当 `/input/case.json` 的 `output_contract` 显式声明字符串枚举（如 `answered|partial|insufficient_input`）时填入对应的正态枚举字符串；若确存在材料缺失或不可判定情形，如实标注并在 `uncertainties` 中说明；
- `uncertainties`：实际影响交付的材料缺口数组，无缺口填 `[]`；
- `rationale_prose`：简明中文说明整体删留依据、保住的科学边界及未改段落理由（将完整落盘至中文复核报告）；若 `output_contract` 另有声明顶层字段一并填齐。

### 第三步：非阻断契约对齐与五件套同步（`audit --autofix`）
```bash
python3 /skills/weekly-skill/scripts/trim_runner.py audit --autofix --input /input --work /app/work --out /app/output
```
脚本将自动执行四项收口动作：
1. 将误置于子对象内的契约字段提升至顶层，并按运行时契约精确对齐 `status`（完整可读正文绝不被错误降级为 `partial`）；
2. 将 `/app/output/result.json` 无损压紧至 `<= 22,528 B`（不裁切 `result.text` 及任何契约键）；
3. 同步输出其余四份核验与复现产物：`/app/output/revised-manuscript.md`（纯净修订正文）、`/app/output/edit-diff-ledger.csv`（LF 换行逐句分诊台账）、`/app/output/hedge-audit.json`（输入 SHA-256 溯源、热点收敛与保真指标）、`/app/output/editing-rationale-report.md`（完整中文改稿核验报告）；
4. 启发式保真审校采用非阻断告警模式，JSON 合法且契约字段与声明文件路径齐备即返回 `"ok": true`。

**终稿收尾**：若 `warnings` 中出现高危提示（`severity == "high_warning"`，如数值/引文丢失、有据局限被删、阴性结果抹除、观察性研究出现绝对因果词或锁定片段变动），仅修补对应缺陷后重跑一次 `audit --autofix`；确认 `"ok": true` 且无高危告警后，禁止再读取 `/app/output/*` 或执行多余命令，直接简明总结核心修订、护留边界与核验指标，并指向 `/app/output/result.json` 结束任务。

## 异常与缺失输入处理
若 `/input` 不存在、为空目录或源文件无法解析文本层，脚本均以退出码 `0` 诚实写出降级版 `/app/output/result.json`（标注 `failed` 或 `unable_to_determine` 并记录 `uncertainties`），绝不捏造原稿内容或实验数据。
