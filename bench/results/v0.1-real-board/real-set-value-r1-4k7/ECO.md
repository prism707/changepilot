# ChangePilot · ECO 变更单

- **ECO 编号**：`CP-20261225-224205-817ec1`
- **状态**：**已应用（APPLIED）**
- **生成时间**：2026-12-25 22:42:45
- **端到端耗时**：62.7 s
- **工程**：`/typec_555_breath_led`
- **工程 UUID**：`095c01c0d58d3a99604cd4b47caa7cf9abdb8a21ea4d9ea2dabd7869119650ce`
- **意图前端**：None / None（rules）

## 1. 变更请求

> 把 R1 改成 4.7kΩ 0603

- **意图**：`set_value`（改值/换参数）
- **目标器件**：`R1`
- **目标值**：`4.7kΩ`
- **备注**：rule-parsed

## 2. 基线（改前实读）

- 器件 10 / 网络 8 / PCB 器件 10 / ERC 1 / PCB DRC 27（failed）
- ERC 明细：`1` 条；PCB DRC 分类：`{'Common:No Connection': 26, 'Import Changes:Netlist Error': 1}`

## 3. 影响面分析

- **目标器件**：`R1`
- **目标网络**：`PWR_LED_A`, `VBUS5V`
- **相邻器件（共享目标网络）**：`D1`, `J1`, `R2`, `U1`
- **附带网络（要求逐引脚等价）**：`BREATH_LED_A`, `CTRL_CAP`, `DISCH_N`, `GND`, `PWM_OUT`, `TIM_RC`
- **预期网络效应**：none (pin→net topology must stay identical)
- **库器件解析**：`RMC 0603 4K7 F N` / LCSC `C269713` / 值 `4.7kΩ` / 封装 `R0603`
- **厂商料号**：Tyohm(幸亚电阻) / RMC 0603 4K7 F N
- **计划提示**：
  - 器件库检索词: 4.7kΩ 0603 resistor

## 4. 计划动作（typed plan）

1. `set_component_properties` — 保持符号/封装/Unique ID 不变，更新 R1 的商业属性为 RMC 0603 4K7 F N（4.7kΩ）

## 5. 验证结果

- **总体判定**：✅ 通过（`APPLIED`）

| 检查项 | 结果 | 说明 |
|---|---|---|
| 目标变更效果（读回） (`target_effect`) | ✅ 通过 | 见 verification.json |
| 非目标网络等价性 / 目标网络精确增量 (`net_topology`) | ✅ 通过 | 见 verification.json |
| constraints.lock.yaml 约束锁 (`constraint_locks`) | ✅ 通过 | 见 verification.json |
| ERC 复验：无新增错误或警告 (`erc_clean`) | ✅ 通过 | 见 verification.json |
| PCB DRC 增量复验（对标基线，不伪造 0 违规） (`pcb_drc_delta`) | ✅ 通过 | 见 verification.json |
| 官方 format validate（lenient）改版文件相对基线无新增 error (`file_format_valid`) | ✅ 通过 | 见 verification.json |
| 工程文件确有落盘修改 (`on_disk_change`) | ✅ 通过 | 见 verification.json |

### 目标效果

- `R1`：`5.1kΩ` → `4.7kΩ`，期望 `4.7kΩ`；identity 不变：True
- BOM 身份：Supplier Part `C269713` / MPN `RMC 0603 4K7 F N` / LCSC `4.7kΩ ±1% 100mW`

### 网络等价性

- 网络数 8 → 8；引脚数 26 → 26
- 未解释丢失引脚：无；未解释新增引脚：无；网络突变：0 条

### ERC / PCB DRC 复验（增量口径）

- ERC：1 → 1；新增 0 条
- PCB DRC：27 → 27
  - 基线分类：`{'Common:No Connection': 26, 'Import Changes:Netlist Error': 1}`
  - 改后分类：`{'Common:No Connection': 26, 'Import Changes:Netlist Error': 1}`
  - 允许的新增：`none`（实际 0 条）
  - 禁止的新增：0 条
  - 消除的基线问题：0 条

### 官方格式校验（lenient，改版文件）

- `sch/Schematic1/P1.esch2`：基线 errors=1 → 改后 errors=1，新增错误码 无

- **落盘变更**：修改 ['sch/Schematic1/P1.esch2', 'typec_555_breath_led.eprj3']；新增 []；删除 []

## 6. 改后读回摘要

- 器件 10 / 网络 8 / PCB 器件 10 / ERC 1 / PCB DRC 27（failed）
- 器件 `R1` 值：`5.1kΩ` → `4.7kΩ`

## 7. 约束锁复核

- `component` `U1`：✅ 通过
- `component` `J1`：✅ 通过
- `net` `GND`：✅ 通过
- `net` `VBUS5V`：✅ 通过
- `region` `usb_connector_zone`：✅ 通过

## 8. 回滚记录

- 是否回滚：False

## 9. 证据与复现

- `plan.json`：解析后的类型化计划（含目标、影响面、动作参数）
- `baseline_state.json` / `after_state.json`：真实编辑器读回的改前/改后状态
- `verification.json`：逐项检查结果（不依赖执行器自报）
- `format_before.json` / `format_after.json`：官方 format validate 输出摘要
- `manifest_before.json` / `manifest_after.json`：文件哈希清单
- `actions.json`：每个动作的真实 EDA API 返回

> 本 ECO 由 ChangePilot 自动生成；所有结论仅来自真实嘉立创 EDA 读回与官方工具输出，不含预设结果。
