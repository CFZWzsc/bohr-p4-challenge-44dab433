# 农田生物炭微生物组讨论段校准演示（合成样例，非正式评测用例）

## 演示说明
本样例用于本地验证 `ProseCalibrator` 三阶段闭环：
1. `python3 /skills/weekly-skill/bin/prose_calibrator_cli.py scan --input /input --work /app/work --out /app/output`
2. 阅读 `/app/work/calibration_brief.md` 与 `materials/evidence.md`、`materials/original.txt`，将完整修订结果直接写入 `/app/output/result.json`
3. `python3 /skills/weekly-skill/bin/prose_calibrator_cli.py audit --autofix --input /input --work /app/work --out /app/output`

## 样例涵盖要点
- 混合呈现稻草人先扩后否、叠加模糊词、空转提示框架与未报告的臆测干扰项；
- 包含阳性主终点（土壤有机碳与微生物 Shannon 指数）、阴性次要终点（土壤容重无显著差异）、单点单生长季非随机小区边界、作者多点三年验证计划以及需逐字保留的锁定资助与伦理声明。
