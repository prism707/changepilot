# ChangePilot · ECO 变更单

- **ECO 编号**：`CP-20261225-224308-e01a36`
- **状态**：**已应用（APPLIED）**
- **生成时间**：2026-12-25 22:44:50
- **端到端耗时**：124.7 s
- **工程**：`/typec_555_breath_led`
- **工程 UUID**：`3f5fcbd69cc0fc1399293c3fded32489a4aaf026ce7f0f1717033a20529fc3dc`
- **意图前端**：None / None（rules）

## 1. 变更请求

> 给 U1 加一颗 100nF 0603 去耦电容

- **意图**：`add_decoupling`（新增去耦电容）
- **目标值**：`100nF`
- **目标网络**：`VBUS5V / GND`
- **邻近器件**：`U1`
- **备注**：rule-parsed

## 2. 基线（改前实读）

- 器件 10 / 网络 8 / PCB 器件 10 / ERC 1 / PCB DRC 27（failed）
- ERC 明细：`1` 条；PCB DRC 分类：`{'Common:No Connection': 26, 'Import Changes:Netlist Error': 1}`

## 3. 影响面分析

- **目标器件**：`C3`
- **目标网络**：`VBUS5V`, `GND`
- **相邻器件（共享目标网络）**：`C1`, `C2`, `D1`, `D2`, `J1`, `R1`, `R2`, `R3`, `R4`
- **附带网络（要求逐引脚等价）**：`BREATH_LED_A`, `CTRL_CAP`, `DISCH_N`, `PWM_OUT`, `PWR_LED_A`, `TIM_RC`
- **预期网络效应**：new target pins added to target nets only; all other nets exact
- **库器件解析**：`0603F104Z500CT_C83060` / LCSC `C83060` / 值 `100nF` / 封装 `C0603`
- **厂商料号**：Walsin(华新科) / 0603F104Z500CT
- **计划提示**：
  - 器件库检索词: 100nF 0603 capacitor
  - 新增去耦电容会进入原理图与 PCB 封装层；自动流程只做近目标摆放，不自动拉铜/打孔。若基线板已布线，新增网络需要工程师补布线/扇出，DRC 中相应 No Connection 会如实列入验收。

## 4. 计划动作（typed plan）

1. `add_decoupling` — 在 Schematic1/P1 新增 C3 (100nF, C0603)，连接 VBUS5V 与 GND，并同步到 PCB 摆放在 U1 附近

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

- 新增 `C3` = `100nF`（封装 `C0603`），引脚网络 `{'1': 'GND', '2': 'VBUS5V'}`；PCB @ (1225.0, 325.0)；距 `U1` 96.18 单位

### 网络等价性

- 网络数 8 → 8；引脚数 26 → 28
- 未解释丢失引脚：无；未解释新增引脚：无；网络突变：0 条

### ERC / PCB DRC 复验（增量口径）

- ERC：1 → 1；新增 0 条
- PCB DRC：27 → 27
  - 基线分类：`{'Common:No Connection': 26, 'Import Changes:Netlist Error': 1}`
  - 改后分类：`{'Common:No Connection': 27}`
  - 允许的新增：`new Common:No Connection ≤ 2 for add_decoupling`（实际 1 条）
  - 禁止的新增：0 条
  - 消除的基线问题：1 条

### 官方格式校验（lenient，改版文件）

- `pcb/PCB1.epcb2`：基线 errors=0 → 改后 errors=0，新增错误码 无
- `sch/Schematic1/P1.esch2`：基线 errors=1 → 改后 errors=1，新增错误码 无

- **落盘变更**：修改 ['pcb/PCB1.epcb2', 'sch/Schematic1/P1.esch2', 'typec_555_breath_led.eprj3']；新增 []；删除 []

## 6. 改后读回摘要

- 器件 11 / 网络 8 / PCB 器件 11 / ERC 1 / PCB DRC 27（failed）
- 新增器件 `C3`：100nF（C0603）
- PCB 新增 `C3` @ (1225.00, 325.00)，旋转 0.0°，层 1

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
