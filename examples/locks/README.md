# 约束锁（Constraint Lock）示例

锁文件是普通 YAML，记录“这次改版绝不能破坏什么”。它不依赖自然语言模型，
在**写前计划**与**写后验证**两处分别生效：

| 字段 | 含义 | 写前 | 写后 |
| --- | --- | --- | --- |
| `locked_components` | 位号列表；电气身份（页/封装/器件/符号/引脚→网络）与 PCB 坐标/旋转/层均不可变 | 目标被锁 → `rejected_plan` | 身份或位置变化 → 验证失败回滚 |
| `locked_nets` | `mode: exact`：成员集合逐一相等；`mode: preserve_members`：只禁止丢失既有引脚，允许新增（如去耦电容） | 新增去耦的 exact 锁会在写后校验被拦截 | 成员违背锁 → 验证失败回滚 |
| `locked_regions` | PCB 矩形 `[x_min,y_min,x_max,y_max]`；区域内基线器件不可移动/删除，`forbid_new: true` 时禁止新增器件落入 | 删除/目标位于锁区 → 拒绝 | 移动/新增违背 → 验证失败回滚 |

## 示例

- `eprj3-example.lock.yaml`：常规锁。固定 `L1`、`C1`；`GND`/`VCC` 保留既有成员
  （允许 `add_decoupling` 新增电容引脚）；PCB 右上净空区禁止新增器件。
- `eprj3-example.strict-vcc.lock.yaml`：严格锁。`GND`/`VCC` 成员 exact；用于演示
  约束冲突：`remove L1` 在计划阶段直接拒绝，`add_decoupling` 在真实写入后验证阶段
  被判违规并**逐文件回滚**。

## 用法

```powershell
changepilot plan <工程目录或.eprj3> "删除 L1" --lock examples/locks/eprj3-example.strict-vcc.lock.yaml
changepilot run  <工程副本> "给 R1 加一颗 100nF 0402 去耦电容" --lock examples/locks/eprj3-example.strict-vcc.lock.yaml
changepilot diff runs/<run>/baseline_state.json runs/<run>/after_state.json --lock examples/locks/eprj3-example.lock.yaml --strict
```