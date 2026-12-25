# ChangePilot · ECO 变更单

- **ECO 编号**：`CP-20261225-224517-d8a951`
- **状态**：**计划被拒绝（REJECTED_PLAN）**
- **生成时间**：2026-12-25 22:45:19
- **端到端耗时**：28.8 s
- **工程**：`/typec_555_breath_led`
- **工程 UUID**：`6d6c26a1b3b7af604e1954eb50142b45e0333bfc2168d34b7a994036337fb61f`
- **意图前端**：None / None（rules）

## 1. 变更请求

> 删除 U1

- **意图**：`remove_component`（移除器件）
- **目标器件**：`U1`
- **备注**：rule-parsed

## 2. 基线（改前实读）

- 器件 10 / 网络 8 / PCB 器件 10 / ERC 1 / PCB DRC 27（failed）
- ERC 明细：`1` 条；PCB DRC 分类：`{'Common:No Connection': 26, 'Import Changes:Netlist Error': 1}`

## 3. 影响面分析

- **目标器件**：`U1`
- **目标网络**：`CTRL_CAP`, `DISCH_N`, `GND`, `PWM_OUT`, `TIM_RC`, `VBUS5V`
- **计划阻塞项**：
  - ❌ 约束冲突：U1 被 locked_components 锁定，不能修改

## 4. 计划动作（typed plan）

- 无动作（计划未通过或仅分析）

## 5. 验证结果

- 未进入验证阶段。
## 7. 约束锁复核

- 未进入复核阶段

## 9. 证据与复现

- `plan.json`：解析后的类型化计划（含目标、影响面、动作参数）
- `baseline_state.json` / `after_state.json`：真实编辑器读回的改前/改后状态
- `verification.json`：逐项检查结果（不依赖执行器自报）
- `format_before.json` / `format_after.json`：官方 format validate 输出摘要
- `manifest_before.json` / `manifest_after.json`：文件哈希清单

> 本 ECO 由 ChangePilot 自动生成；所有结论仅来自真实嘉立创 EDA 读回与官方工具输出，不含预设结果。
