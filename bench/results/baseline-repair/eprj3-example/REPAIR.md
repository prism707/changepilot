# Baseline Repair Report

- 工程：`D:\rj_work\doubao\bisai\liefeng-projects\AIC-191-嘉立创EDA AI生态热身赛\changepilot\bench\fixtures\eprj3-example\eprj3-example.eprj3`
- 修复时间：2026-12-25T23:39:00+0800
- 耗时：99.2s

## 修复前 → 修复后

| 指标 | 修复前 | 修复后 |
|---|---:|---:|
| ERC 条目 | 0 | 0 |
| PCB DRC 条目 | 15 | 0 |
| PCB DRC state | failed | passed |

## 动作

1. 清除无设备库供应商元数据支撑的组件级 Supplier Part / Manufacturer Part 覆写：0 条。
2. `pcb_Document.importChanges` 同步原理图网表，清除 Import Changes: Netlist Error。
3. 官方自动布线（`optimization=2` / ULTRA_FAST）作业 `fe-auto-my35nj7c-mg103l`：state=completed, elapsed_ms=3761。

## 修复前 DRC 明细

- Common:No Connection: 14
- Import Changes:Netlist Error: 1

## 校验

- 最终 ERC 0：PASS
- 最终 PCB DRC 0：PASS
