---
name: prose-calibrator
description: 学术成稿过度设防清理与证据校准技能：结合配套实验记录对讨论段落逐句核查，精准去除空泛官话、先立靶再否认及无据猜疑，严守数据、引文、无显著差异结论、已记载研究局限、非因果措辞及锁定文段，交付符合 output_contract 与 DW02 规范的完整修订正文与核验台账。
---

# 学术成稿精准校准台（ProseCalibrator）

本技能专为科研论文讨论与成稿润色设计，核心目标是**剥除缺乏材料支撑的多余防御措辞，同时完好守住真实研究边界与实证锚点**。工具脚本承担离线切句、锚点提取及终稿合同同步；语言判断与正文改写由智能体对照原始材料直接完成。

## 适用边界与基本守则

1. **按需读档与克制调用**：
   - 仅运行 `bin/prose_calibrator_cli.py` 提供的 `scan` 与 `audit --autofix` 指令，严禁使用 `ls`、`cat`、`wc`、`python3 -c` 或管道拼接等额外探测命令。
   - 正文改写前，直接用读文件工具查看 `/app/work/calibration_brief.md`、`/input/case.json` 与 `/input/materials/` 下的原始稿件及研究记录；无需读取源码或 `SUBMISSION.md`。
   - `references/triage_taxonomy.md`、`references/fidelity_redlines.md`、`references/delivery_contract.md` 仅在遇到疑难边界或非常规 `output_contract` 时按需用读文件工具查阅，常规案例不必全量展开。
2. **四项核心保真底线**：
   - **实证锚点零偏移**：原稿全部数值、单位、统计量（`p`、`CI`、`n`、`HR` 等）与文献标号必须原样存续，严禁凭空编造原稿与记录均未出现的数据。
   - **阴性结论与有据局限刚性保留**：记录已载明的研究短板（非随机、观察性、回顾性、横断面、单中心、小样本、失访、自报、短期、台架小试等）及无显著差异/阴性结果绝不可误删或改写为“证实无效应”。
   - **证据力度精准匹配**：观察性或非随机研究严禁强行拔高为“证实因果”或“普遍适用于所有情形”；清除未报告混杂臆测时，也不得反手写成“已彻底排除混杂”。
   - **授权范围与零改合法性**：锁定段落、授权外文本及忠实翻译要求须一字不动；核对材料后若确认原稿本就克制准确，直接原样交付（`changes: []`）完全合乎标准，不以删减字数论高下。

## 逐句分诊准则

- **清理收紧（`remove_or_tighten`）**：
  1. 先把结论拔高到“覆盖所有场景”再郑重否认的稻草人转折；
  2. 叠床架屋的重复弱化词（如“或许可能 / 在一定程度上似乎 / may perhaps tentatively”）；
  3. 不携带实质信息的开场官话（如“值得注意的是 / 需要指出的是 / It is important to note that”）；
  4. 材料从未提及的臆测干扰项清单，以及“读者仍应继续存疑 / 未来仍需大量研究”类空洞套话。
- **保留不动（`preserve_epistemic` / `keep_unchanged_accurate`）**：
  - 全部实测数字、对照对象、引文、阴性结论、材料明确记录的设计短板、作者具体后续实验方案以及锁定/翻译文段。
- **长句微创剥离与指代完整**：若多余套话与核心数据、阴性发现或有据局限混在同一长句中，只切除冗余外衣，完整留住事实内核与限定边界；删去句首稻草人从句后须将后半句的代词（如“该处理/该方案”）还原为明确研究主语，保持学术行文自然通顺。

## 三阶段执行闭环

### 阶段一：离线切句扫描与锚点冻结（`scan`）
```bash
python3 /skills/weekly-skill/bin/prose_calibrator_cli.py scan --input /input --work /app/work --out /app/output
```
执行后读取 `/app/work/calibration_brief.md`，并通读 `/input/case.json` 及 `/input/materials/` 下的原稿与实验记录，逐条比对候选热点是否确无材料依据，并核查是否存在锁定或翻译约束。

### 阶段二：智能体直写修订正文与 `/app/output/result.json`
直接将完整 UTF-8 JSON 写入 `/app/output/result.json`，顶层须包含：
- `case_id`：与 `/input/case.json` 一致；
- `result`：`{"text": "完整连贯的最终修订学术正文"}`（严禁用修改清单或 JSON 片段顶替正文；原稿已准确时原样写入）；
- `evidence`：`[{"material_id": "材料相对路径", "supports": "所支撑的关键数据、结论或真实限制"}]`；
- `changes`：`[{"location": "P1.1", "category": "remove_or_tighten", "before": "原稿逐字摘录", "after": "修订后片段或空串", "reason": "清除的冗余类型及所护留的事实边界", "basis": "对应材料路径"}]`（无需改动时为 `[]`）；
- `status`：默认 DW02 格式填 `{"code": "success", "reason": ""}`；若 `/input/case.json` 的 `output_contract` 声明了字符串枚举（如 `answered|partial|insufficient_input`），填对应的完成态字符串；确有材料缺口时如实标注并在 `uncertainties` 中披露；
- `uncertainties`：真正影响交付的材料缺口列表，无缺口填 `[]`；
- `rationale_prose`：以简明中文说明去冗取舍、保留的研究边界及未改段落依据（将完整沉淀至中文核验报告）；若 `output_contract` 声明了其他自定义顶层键，一并补齐。

### 阶段三：非阻断合同同步与保真审校（`audit --autofix`）
```bash
python3 /skills/weekly-skill/bin/prose_calibrator_cli.py audit --autofix --input /input --work /app/work --out /app/output
```
该命令自动完成以下收口工作：
1. 将嵌套在子对象内的 `output_contract` 键自动提升至顶层，并把 `status` 严格对齐运行时契约枚举（完整可读正文绝不被降级为 `partial`）；
2. 同步生成四份配套核验产物，形成完整五件套交付：
   - `/app/output/result.json`：机器可读主契约结果（无损压紧至 `<= 22,528 B`，绝不截断 `result.text` 或任何契约键）；
   - `/app/output/revised-manuscript.md`：纯净、未截断的可发表修订正文；
   - `/app/output/edit-diff-ledger.csv`：LF 换行逐句分诊与受保护锚点台账；
   - `/app/output/hedge-audit.json`：热点收敛统计、保真指标与告警明细；
   - `/app/output/editing-rationale-report.md`：完整中文改稿思路与复核报告；
3. 启发式保真检查仅输出非阻断 `warnings`，只要 JSON 合法且所有契约键与声明文件路径完整非空即返回 `"ok": true`。

### 审校后收尾判断
- 若返回的 `warnings` 中含高危项（`level == "high_warning"`，例如遗漏原稿数值/引文、删去有据设计边界、抹除阴性结论、在观察性研究中新增绝对因果断言或改动锁定文本），请仅针对该项修补 `/app/output/result.json` 并重跑一次 `audit --autofix`。
- 确认 `"ok": true` 且无高危告警后，严禁再重复读取 `/app/output/*` 或执行多余探测命令；直接用简洁中文汇报修订要点、保留的科学边界及核验指标，并明确指向 `/app/output/result.json` 结束任务。

## 异常与缺失输入处理
若输入目录不存在、内容为空或文档损坏无法提取文本层，脚本以退出码 `0` 诚实生成降级版 `/app/output/result.json`（标注 `failed` 或 `unable_to_determine` 并写入 `uncertainties`），绝不编造稿件文本或实验数据。
