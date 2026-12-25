# ChangeBench 运行报告

- 套件：`changepilot-bench-real-v0.1` v1
- 开始：2026-12-26T00:29:54+0800
- 耗时：266.74 秒
- 结果：**3/3 通过**（all_passed=True）

| Case | 类别 | 任务 | 期望 status | 实测 status | 验证 | 结果 | 耗时(s) | 证据 |
| --- | --- | --- | --- | --- | --- | --- | ---: | --- |
| `real-set-value-r1-4k7` | set_value | 真实板改值：R1 5.1kΩ → 4.7kΩ（0603），保留同封装/同引脚 | applied | applied | PASS | ✅ PASS | 100.44 | `v0.1-real-board/real-set-value-r1-4k7/ECO.md` |
| `real-add-decoupling-c3-u1` | add_decoupling | 真实板新增去耦：U1 旁加 100nF 0603 电容 C3，接 VBUS5V/GND | applied | applied | PASS | ✅ PASS | 139.57 | `v0.1-real-board/real-add-decoupling-c3-u1/ECO.md` |
| `real-reject-remove-locked-u1` | constraint_lock_reject | 真实板约束锁拦截：锁定 U1 时删除 U1 直接拒绝，不触碰工程 | rejected_plan | rejected_plan | n/a | ✅ PASS | 26.71 | `v0.1-real-board/real-reject-remove-locked-u1/ECO.md` |

> 本报告由 `changepilot bench run` 依据真实 `lceda-pro` 运行结果自动生成；每个 case 目录保留 result/plan/actions/verification/ECO 与 project_after 副本。
