# DW02 交付契约与五件套同步指南

## 一、主产物 `/app/output/result.json` 结构规范

### 1. 标准 DW02 结构（输入 `case.json` 未另行声明 `output_contract` 时）
```json
{
  "case_id": "与输入 case.json 编号一致",
  "result": { "text": "完整连贯、可直接投稿的修订学术正文" },
  "evidence": [
    { "material_id": "materials/evidence.md", "supports": "支撑的核心结论、数值或真实边界" }
  ],
  "changes": [
    {
      "location": "S01(P1-1)",
      "category": "remove_or_tighten",
      "before": "原稿逐字摘录",
      "after": "修订后片段或空串",
      "reason": "清除的冗余类别与保留的实证锚点",
      "basis": "materials/evidence.md"
    }
  ],
  "status": { "code": "success", "reason": "" },
  "uncertainties": []
}
```

### 2. `audit --autofix` 契约对齐与无损收口机制
- **顶层字段提升**：若契约要求的键被嵌套在 `result`、`payload`、`output`、`data` 或 `contract_overrides` 内，自动提升到顶层。
- **状态字段自适应**：
  - 当 `output_contract.status` 声明字符串枚举（如 `"answered|partial|insufficient_input"`）时，完整可读终稿优先映射为 `"answered"` 或枚举中的完成态正值，**绝不将完整交付错误降级为 `"partial"`**；
  - 若未声明字符串枚举，默认维持 DW02 对象 `{"code": "success", "reason": ""}`；
  - 仅当输入缺失、为空或存在真实不可判定缺口时，诚实输出 `failed` / `unable_to_determine` / `insufficient_input` 并填写 `uncertainties`。
- **22 KiB 无损压紧**：自动将 `result.json` 体积稳定压在 `<= 22,528 B` 以内；完整编辑思路沉淀至 `editing-rationale-report.md`，绝不截断 `result.text` 或任何必需契约键。

## 二、同步落盘的四份配套核验与复现文件
执行 `audit --autofix` 时，会在 `/app/output/` 同步写出以下文件（连同 `result.json` 共计五件套）：
1. `revised-manuscript.md`：未截断的纯净修订学术正文；
2. `edit-diff-ledger.csv`：统一 LF 换行的逐句分诊、受保护锚点与改动对照表；
3. `hedge-audit.json`：输入文件 SHA-256 校验清单、环境配置溯源、热点收敛统计及非阻断保真指标；
4. `editing-rationale-report.md`：包含改动台账、保留边界及核验摘要的完整中文复核报告。
