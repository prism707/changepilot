# 真实板组合改版实录：ESP32 音乐播放器 6 步 ECO（v0.2）

- 日期：2026-12-31（北京时间）
- 工具：ChangePilot v0.2 `changepilot combo` × 嘉立创EDA 专业版 **V4.1.148**（离线模式，真实 `lceda-pro` 会话）
- 被测工程：开源 ESP32 音乐播放器 `iyangming/esp32-music-player`（<https://github.com/iyangming/esp32-music-player>）中的 `MusicPlayer` 工程
- 基线规模：6 页原理图（P4 / P8 / P10 / P11 / P12 / P13）、**61 个器件**、**51 个网络**、2 层 PCB 72 × 48 mm
- 结果：**6/6 步 applied 并通过逐步复验**，整组无回滚，端到端 **725.52 秒**（约 12 分钟）

> 上游仓库 README 的 License 标注为 TBD，本报告只记录对该公开工程的实测结果，不重新分发工程文件。

## 1. 一条自然语言请求 → 6 步组合改版

用户只输入一段以中文分号分隔的需求（`changepilot combo --request "..."`）：

> 把 R7 改成 1.5kΩ 0603 C22843；把 R10 改成 4.7kΩ 0603 C23162；把 R13 改成 47kΩ 0603 C25819；把 R14 改成 47kΩ 0603 C25819；在 R13 附近给 VBAT_ADC 和 GND 加一颗 1uF 0603 去耦电容 C21 (C95843)；给 U6 加一颗 10uF 0805 去耦电容 C20 (C1713)

ChangePilot 把请求拆成 6 条子计划，按顺序逐步执行、逐步读回校验；每步提交前对整组工程做快照，任一步失败则整组回滚到改版前。

## 2. 逐步执行与验证（全部来自 EDA 读回）

| # | 步骤 | 类型 | 关键动作 | 状态 | 逐步复验 | 单步耗时 (s) | 改后器件 / 网络 / PCB / ERC / PCB DRC |
|---:|---|---|---|---|---|---:|---|
| 1 | R7：2kΩ → **1.5kΩ**（0603，LCSC C22843） | set_value | 改属性（Value + LCSC 物料号）→ 原理图同步到 PCB → 重铺铜 / DRC | applied | ✅ | 67.47 | 61 / 51 / 61 / 1 warn / **0**（基线 1 条 `Import Changes:Netlist Error` 在同步后消失） |
| 2 | R10：1kΩ → **4.7kΩ**（0603，C23162） | set_value | 同上 | applied | ✅ | 70.24 | 61 / 51 / 61 / 1 warn / 0 |
| 3 | R13：100kΩ → **47kΩ**（0603，C25819） | set_value | 同上；R13 改值后从页级 ATTRMATCHCODE 告警对象中自然掉出（14 → 13） | applied | ✅ | 71.88 | 61 / 51 / 61 / 1 warn / 0 |
| 4 | R14：100kΩ → **47kΩ**（0603，C25819） | set_value | 同上；告警对象 13 → 12 | applied | ✅ | 71.94 | 61 / 51 / 61 / 1 warn / 0 |
| 5 | C21：1uF 0603（C95843）加在 VBAT_ADC ↔ GND，R13 附近 | add_decoupling | 选型（精确 LCSC + 实测 2 脚符号）→ 原理图放置符号、自动连线、标号 → PCB 140 个候选位逐个落位 + DRC → 重建覆铜 → 自动布线 → DRC | applied | ✅ | 214.13 | **62** / 51 / **62** / 1 warn / 0 |
| 6 | C20：10uF 0805（C1713）加在 U6（MAX98357A I²S 功放）3V3 ↔ GND | add_decoupling | 同上 | applied | ✅ | 229.67 | **63** / 51 / **63** / 1 warn / 0 |

## 3. 基线 → 终态（累计 diff）

| 项目 | 基线 | 终态 | 说明 |
|---|---|---|---|
| 器件（原理图 / PCB） | 61 / 61 | **63 / 63** | 新增 C20、C21；改值 R7、R10、R13、R14（封装与引脚连接不变） |
| 网络 | 51 | 51 | 无新增网络；`3V3` 增 C20.1，`GND` 增 C20.2、C21.1，`VBAT_ADC` 增 C21.2 |
| ERC | 1 条警告 / 0 错误 | 1 条警告 / 0 错误 | **新增 0**；基线 ATTRMATCHCODE 页级告警（P13）对象集合 14 → 12，减少的两个对象正是改值的 R13、R14，属于既有告警成员收缩，不是新增告警 |
| PCB DRC | 1 条（`Import Changes:Netlist Error`） | **0** | 基线唯一问题由第一次同步消除；每颗新增电容均重建覆铜后通过 DRC |
| 严格校验（`diff_states`） | — | `strict_passed = true` | 无违规项 |

逐项改后值（EDA 读回）：

- R7 `2kΩ → 1.5kΩ`，R10 `1kΩ → 4.7kΩ`，R13 `100kΩ → 47kΩ`，R14 `100kΩ → 47kΩ`
- C21 `1uF / 0603 / C95843`：原理图在 P8 从 `VBAT_ADC`、`GND` 走线接入；PCB 落在 R13 旁（2964.016, 1816.654），距 R13 约 101 mil
- C20 `10uF / 0805 / C1713`：原理图在 P12 就近接入 U6 的供电网络 `3V3` 与 `GND`；PCB 落在（3384.094, 1450.551），距 U6 约 198 mil

## 4. 本次实测暴露并修复的问题

真实板上 R13 改值使基线页级 `ATTRMATCHCODE` 告警的对象列表少一个成员，EDA 给出的告警 key（含对象 ID 列表）随之改变，原校验器把"新 key 的告警"误判为新增告警并触发了第 3 步回滚。

修复（`verifier._absorb_subset_residuals`，`verify_change` 与 `compare.diff_states` 同步采用）：

- 仅当改后告警与某条基线告警 **domain / rule / severity / page 相同**，且 **对象集合是基线对象的严格子集** 时，才认定它是既有告警的残差，不计入新增，并在验证详情中记入 `changed_existing`（附 `before_objects` / `after_objects` / `dropped_objects`）。
- 只要多出任何新对象、换了规则 / 级别 / 页面，或找不到基线父告警，仍判为新增并拦截。

回归测试：`pytest -q` → **57 passed**（新增 `tests/test_combo.py` 6 例、`tests/test_verifier_erc.py` 7 例及 3 例 LCSC 意图解析）。

## 5. 证据清单（本地 `changepilot/runs/e2e_combo_musicplayer_v11/out/`，`runs/` 不入库）

- `CHANGESET.md` / `changeset.json`：组合变更单（6 步状态、逐步验证、累计 diff、回滚记录）
- `diff_baseline_to_final.json`：基线 vs 终态完整 diff（含 `strict_passed`）
- `manifest_changeset_before.json` / `manifest_changeset_after.json`：整组改版前后的工程文件哈希清单
- `steps/01…06/`：每步独立的 baseline_state / plan / actions / after_state / verification / ECO.md

## 6. 复现

```powershell
cd changepilot
changepilot combo <MusicPlayer 工程目录> "把 R7 改成 1.5kΩ 0603 C22843；把 R10 改成 4.7kΩ 0603 C23162；把 R13 改成 47kΩ 0603 C25819；把 R14 改成 47kΩ 0603 C25819；在 R13 附近给 VBAT_ADC 和 GND 加一颗 1uF 0603 去耦电容 C21 (C95843)；给 U6 加一颗 10uF 0805 去耦电容 C20 (C1713)" --output-dir runs/e2e_combo_musicplayer_v11/out
```

退出码：`0` = 全部 applied；`2` = 计划阶段被拒绝；`3` = 中途失败并已整组回滚。

## 7. 公开演示

- 抖音口播优化版（嘉立创EDA 专业版 V4.1.148 真实界面，9 段 AI 口播 + 实际输入提示词卡 + 两张实战经验卡 + 终态结果卡，1 分 19 秒，2026-12-31 22:51 发布，平台审核中）：<https://www.douyin.com/video/7725480787461688595>
- 活动页投稿：2026-12-31 第三次驳回后已按「优化节奏 + 分享提示词与经验 + 增加 AI 口播 + 携带可点击官方话题 `#嘉立创EDAAI生态热身赛`」整改重发，并在活动页重新提交，显示「作品审核中」。
- 历史留档：1 分 58 秒无口播版（2026-12-31 第三次驳回，已由口播优化版替换）：<https://www.douyin.com/video/7725323344987295039>
