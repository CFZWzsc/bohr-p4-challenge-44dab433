# 交付契约与自动审校收口说明

## 一、主产物 `/app/output/result.json` 字段规范

### 1. 默认 DW02 契约（当 `case.json` 未单独覆盖 `output_contract` 时）
```json
{
  "case_id": "与输入 case.json 一致",
  "result": { "text": "完整连贯的修订后学术正文" },
  "evidence": [
    { "material_id": "materials/evidence.md", "supports": "支撑的关键发现或边界" }
  ],
  "changes": [
    {
      "location": "P1.1",
      "category": "remove_or_tighten",
      "before": "原稿逐字片段",
      "after": "修订后片段或空串",
      "reason": "清除的冗余类型与保留的科学锚点",
      "basis": "materials/evidence.md"
    }
  ],
  "status": { "code": "success", "reason": "" },
  "uncertainties": []
}
```

### 2. 自定义 `output_contract` 对齐规则
运行 `audit --autofix` 时，发布引擎会按以下规则无损收口：
- **嵌套键提升**：若智能体把契约声明键写进了 `result`、`payload`、`output`、`data` 或 `contract_overrides` 内，自动提升至顶层。
- **状态枚举精确映射**：
  - 若 `output_contract.status` 声明了字符串枚举（如 `"answered|partial|insufficient_input"`），完整可读交付优先映射为 `"answered"`（否则 `"success"` 等枚举中的正态值），**绝不把完整可读正文降级为 `"partial"`**；
  - 若无显式字符串枚举，保留 DW02 标准对象 `{"code": "success", "reason": ""}`；
  - 仅在输入缺失、空目录或明确无法判定的真实缺口下，诚实输出 `failed` / `unable_to_determine` / `insufficient_input` 并填写 `uncertainties`。
- **体积无损压紧**：自动将 `result.json` 稳定控制在 `<= 22,528 B`（22 KiB）以内；长篇思路完整保存在 `editing-rationale-report.md`，绝不裁切 `result.text` 或任何必需契约键。

## 二、四份配套同步产物
每次 `audit --autofix` 均会在 `/app/output/` 同步落盘：
1. `revised-manuscript.md`：纯净、未截断的可发表修订正文；
2. `edit-diff-ledger.csv`：LF 换行的逐句分诊与锚点保护台账；
3. `hedge-audit.json`：热点收敛统计、保真指标与非阻断告警明细；
4. `editing-rationale-report.md`：完整中文修订核验报告。
