# Baseline Repair Report

- 工程：`D:\rj_work\doubao\bisai\liefeng-projects\AIC-191-嘉立创EDA AI生态热身赛\changepilot\bench\fixtures\typec-555-breath-led\typec_555_breath_led.eprj3`
- 修复时间：2026-12-25T23:41:07+0800
- 耗时：121.57s

## 修复前 → 修复后

| 指标 | 修复前 | 修复后 |
|---|---:|---:|
| ERC 条目 | 1 | 0 |
| PCB DRC 条目 | 27 | 0 |
| PCB DRC state | failed | passed |

## 动作

1. 清除无设备库供应商元数据支撑的组件级 Supplier Part / Manufacturer Part 覆写：20 条。
2. `pcb_Document.importChanges` 同步原理图网表，清除 Import Changes: Netlist Error。
3. 官方自动布线（`optimization=2` / ULTRA_FAST）作业 `fe-auto-my35q9v9-lmy46q`：state=completed, elapsed_ms=3785。

## 修复前 DRC 明细

- Common:No Connection: 26
- Import Changes:Netlist Error: 1
- ERC ATTRMATCHCODE (warn, page=P1): 10 objects

## 校验

- 最终 ERC 0：PASS
- 最终 PCB DRC 0：PASS
