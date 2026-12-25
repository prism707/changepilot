# ChangeBench 运行报告

- 套件：`changepilot-bench-v0.1` v1
- 开始：2026-12-26T00:45:09+0800
- 耗时：887.06 秒
- 结果：**7/7 通过**（all_passed=True）

| Case | 类别 | 任务 | 期望 status | 实测 status | 验证 | 结果 | 耗时(s) | 证据 |
| --- | --- | --- | --- | --- | --- | --- | ---: | --- |
| `set-value-r1-10k` | set_value | 改值：R1 4.7kΩ → 10kΩ（同封装 0201，保留符号/封装绑定） | applied | applied | PASS | ✅ PASS | 105.14 | `v0.1-official-example/set-value-r1-10k/ECO.md` |
| `replace-r1-c144833` | replace_part | 兼容替代料：R1 换成 LCSC C144833（10kΩ ±1% 0201） | applied | applied | PASS | ✅ PASS | 119.98 | `v0.1-official-example/replace-r1-c144833/ECO.md` |
| `remove-l1` | remove_component | 移除器件：删除 L1，原理图/PCB 同步移除，其余网络成员不变 | applied | applied | PASS | ✅ PASS | 113.07 | `v0.1-official-example/remove-l1/ECO.md` |
| `add-decoupling-c4-r1` | add_decoupling | 新增去耦：R1 旁加 100nF 0402 电容 C4，接 VCC/GND，自动布线并同步 PCB | applied | applied | PASS | ✅ PASS | 196.41 | `v0.1-official-example/add-decoupling-c4-r1/ECO.md` |
| `reject-remove-locked-l1` | constraint_lock_reject | 约束锁拦截（写前）：锁定 L1 时删除 L1 直接拒绝，不触碰工程 | rejected_plan | rejected_plan | n/a | ✅ PASS | 43.34 | `v0.1-official-example/reject-remove-locked-l1/ECO.md` |
| `rollback-add-decoupling-exact-lock` | rollback_lock_conflict | 约束锁拦截（写后回滚）：GND/VCC exact 锁下新增去耦 C4，真实写入后验证失败并逐文件回滚 | rolled_back | rolled_back | FAIL | ✅ PASS | 202.42 | `v0.1-official-example/rollback-add-decoupling-exact-lock/ECO.md` |
| `rollback-injected-verification` | rollback_self_test | 回滚自检：真实改值写入后由 --fault verify 关闭验证闸门，确认快照逐文件恢复 | rolled_back | rolled_back | FAIL | ✅ PASS | 106.68 | `v0.1-official-example/rollback-injected-verification/ECO.md` |

> 本报告由 `changepilot bench run` 依据真实 `lceda-pro` 运行结果自动生成；每个 case 目录保留 result/plan/actions/verification/ECO 与 project_after 副本。
