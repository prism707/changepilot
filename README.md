# ChangePilot · 硬件工程改版 Agent

> **受约束、可验证、可回滚的嘉立创 EDA 工程 ECO 引擎**  
> 赛事话题：`#嘉立创EDA AI生态热身赛` ｜ 抖音官方可点击话题：`#嘉立创EDAAI生态热身赛` ｜ 赛道：AI Agent ｜ 对应官方方向 2「AI 辅助工程改版」
> 公开仓库：https://github.com/prism707/changepilot

一句话：**给一块已有的真实 `.eprj3` 工程、一句自然语言变更需求和一组约束锁，ChangePilot 完成影响面分析、最小 ECO 改动、原理图/PCB/BOM 联动、ERC/DRC 与等价性复验，交付可审、可复现、可回滚的「ECO 工程变更单」。**

它不负责「一句话从零生成一块板」，而是做硬件团队的**改版工程师**：只改该改的地方，锁住不能动的地方，并用真实嘉立创 EDA 编辑器读回结果证明改对了。

---

## 为什么不是又一个「AI 画板」工具

开源社区已经有优秀的从零生成工具（如 easyeda-agent）与全流程审板/保护工具（如 moli-skill）。ChangePilot 刻意避开这两条拥挤路线，聚焦一个被忽略但每天发生的工程问题：

> 板子已经画好、外壳和认证都定了、一个物料要停产/降本/改参数，怎样用 Agent 安全地完成改版，并给出能过评审的变更证据？

差异点：

| 维度 | 从零生成板 | 通用审板 | **ChangePilot** |
| --- | --- | --- | --- |
| 输入 | 功能描述 | 已有工程 | **已有工程 + 变更请求 + 约束锁** |
| 核心产物 | 新 PCB | 审查报告 | **类型化计划 + 最小 ECO + 回滚快照 + ECO 变更单** |
| 是否改工程 | 生成 | 以建议为主 | **真实调用 `lceda-pro invoke` 读写，并回读验证** |
| 安全边界 | 依赖生成质量 | 局部保护 | **写前锁检查 + 写后锁/网络/ERC/DRC 复验 + 失败逐文件回滚** |
| 评测 | 看 Demo 板 | 看报告 | **可复现的 10 例 ChangeBench（官方示例 7 + 真实开源板 3）** |

### 六条「不予立项」逐条自查

| # | 评审情形 | ChangePilot 的回答 |
| --- | --- | --- |
| ① | 只换界面或加按钮 | 无 UI，做的是 CLI + 受约束 Agent 工作流；核心能力是变更影响面分析、约束锁、ECO 补丁、写后等价性复验与回滚 |
| ② | 没有实际场景、说不清给谁用 | 目标用户：硬件创业团队/方案商（改款降本、换停产料）、开源硬件维护者（迭代旧板）、实验室（把开源板改成自有版本）、FAE（客户定制 variant） |
| ③ | 简单复刻已有工具且无明显提升 | 不做从零造板/通用审板；已有工具不提供「变更计划 → 约束锁 → 真实写入 → 非目标网络零误改 → 失败回滚 → ECO 变更单」的完整闭环 |
| ④ | 未实质接入 EDA 或用预设结果 | 每次运行都复制 fixture、打开真实嘉立创 EDA Pro、`lceda-pro invoke` 读写并回读基线/改后状态；运行 ERC/DRC；证据文件记录每次真实耗时、动作与前后摘要，无 mock |
| ⑤ | 赛前已有成品改名换壳 | 本项目为赛期新立项、从零开发；第三方开源板只作为带 MIT/官方许可的测试 fixture，并保留 LICENSE/NOTICE 与出处 |
| ⑥ | 核心功能/技术实现高度雷同 | 核心状态机是「快照→计划→约束锁→写入→回读→验证→ECO/回滚」；即使与已有工具同样调用官方 CLI，ChangePilot 的验证闸门与可回滚 ECO 流程是独立实现，代码/测试/报告全部公开可核 |

---

## 一条改版是怎么完成的

```text
自然语言请求（可选 LLM 解析）
        │
        ▼
[1] ChangeRequest（四类：改值 / 换料 / 删器件 / 加去耦）
        │  LLM 输出先过 schema + 语义校验；不合法则退回确定性规则解析
        ▼
[2] 读取真实工程基线（scan/inspect：器件、引脚、网络、PCB、ERC、DRC）
        │
        ▼
[3] 计划器 planner：目标检查、约束锁冲突、官方库选型、封装/引脚兼容、影响面
        │  ── 命中约束锁 → rejected_plan（不写入，立即返回冲突证据）
        ▼
[4] 快照：复制整个工程目录，记录文件哈希
        │
        ▼
[5] 执行器 executor：通过 lceda-pro invoke 调用编辑器 API 写入
        │  改值 / 换料 / 删器件 / 加去耦（含符号、连线、PCB 摆位与网络）
        │  写后等待持久化屏障，关闭会话
        ▼
[6] 读回改后状态 → 格式校验（format validate --lenient true）
        │  若官方 importChanges 在 legacy epcb2 上遗留悬空 legacy ATTR：
        │  repair.py 仅清理官方 validator 明确报错的悬挂 ATTR 并复验
        ▼
[7] 验证闸门 verifier：
        │  · 约束锁哈希（区域/网络成员/器件存在性/exact 全等）
        │  · 非目标网络与未变更器件等价性
        │  · ERC / PCB DRC 增量（支持 primitive id 轮换时的规则计数回退）
        │  · 文件格式错误数不高于基线
        │  · 故障注入（--fault verify）可强制失败
        ├─ 通过 → ECO 变更单 + 证据包（状态 applied）
        └─ 失败 → 逐文件从快照回滚，复读校验 restored_identical（状态 rolled_back）
```

LLM 只负责把自然语言**解析**为结构化的 `ChangeRequest`；坐标、网络、器件选型、写入顺序均由确定性计划器与执行器决定，模型不直接写板，也不生成原始工程文件。

---

## 当前已实现能力

### 四类真实改版

| 类型 | 请求示例 | 真实动作 | 示例/真实板证据 |
| --- | --- | --- | --- |
| `set_value` 改值 | 「把 R1 改成 10kΩ」 | 修改器件 Value，保留符号/封装/引脚绑定 | 官方示例 `set-value-r1-10k`；真实板 `real-set-value-r1-4k7` |
| `replace_part` 换料 | 「把 R1 换成 C144833」 | 通过官方库搜索 C 编号 → 校验同封装/同引脚 → 替换器件 | 官方示例 `replace-r1-c144833` |
| `remove_component` 删器件 | 「删除 L1」 | 原理图/PCB 同步移除，检查网络成员变化 | 官方示例 `remove-l1` |
| `add_decoupling` 加去耦 | 「给 R1 加一颗 100nF 0402 去耦电容」 | 在官方库选器件 → 原理图符号/连线 → PCB 摆位/网络 → DRC | 官方示例 `add-decoupling-c4-r1`；真实板 `real-add-decoupling-c3-u1` |

`add_decoupling` 的摆位不是硬编码：从页面内所有电源/地引脚对中按 Manhattan 代价选锚点，放在已有器件右侧网格槽位，用回读的真实引脚位置生成两段正交连线；PCB 侧根据封装尺寸与间距自动摆位并连接目标网络。

### 约束锁（写前拦截 + 写后复验）

`examples/locks/*.lock.yaml` 支持：

- 锁定器件存在性与关键属性（如 U1/J1 不可删、R1 不允许被替换）；
- 锁定网络成员（`exact` 或 `preserve_members`），防止去耦/走线误接；
- 锁定 PCB 区域（如 Type-C 连接器区 `forbids new`，禁止新增器件侵入）；
- 锁定结构字段（板框、安装孔、叠层等，按快照哈希比对）。

锁定命中时计划阶段直接 `rejected_plan`，不触碰工程（真实板 `real-reject-remove-locked-u1` 已证明）。若锁在写入后才被违反，验证闸门失败并触发回滚（官方示例 `rollback-add-decoupling-exact-lock`）。

### 验证与回滚（可审计证据）

每次 `run` 输出独立目录，关键文件：

- `result.json`：最终状态（`applied` / `rejected_plan` / `rolled_back`）、摘要、耗时；
- `plan.json` / `actions.json`：类型化计划与逐步动作；
- `verification.json`：每项检查通过/失败、锁结果、ERC/DRC 变化；
- `before.json` / `after.json`：真实读回状态；
- `eco_report.md`：面向人的 ECO 工程变更单；
- `format_before.json` / `format_after.json` / `format_repair.json`：官方格式校验与定向修复证据（如发生）；
- `rollback.json`：回滚清单与 `restored_identical` 结果（如发生）。

两个回滚路径均已真实验证：

1. **写后约束冲突**：strict-vcc 锁的 `exact` 网络成员被新增去耦改变 → 验证失败 → 逐文件回滚 → 复读一致；
2. **显式故障注入**：`--fault verify` 在真实写入后关闭验证闸门 → 回滚 → 复读一致。

### 工程实现中踩到并修掉的问题

这些是工程实现里最值得评审关注的部分：

1. **`importChanges(schUuid, true)` 全量导入导致 PCB primitive id 轮换**  
   真实板的 PCB 旧对象 id 全部重建，按对象 key 对比 DRC 会误报大量「消失/新增」。`verifier.py` 检测到 id 轮换后自动切换为**规则计数回退比较**：按 `rule/severity` 计算 delta，新增仅允许 `add_decoupling` 的 `No Connection` 正向增加且总量 ≤2，其余规则正向 delta 一律失败；证据中记录 `comparison_mode`、`primitive_ids_rotated`、`rule_deltas`、`new_allowed`、`new_forbidden`、`removed`。没有隐藏失败或放松阈值。
2. **`.epcb2` 的 legacy 独立 ATTR 在器件重建后悬挂**  
   官方 `format validate --lenient true` 报 30 个 `REF_DANGLING`。`repair.py` 只解析官方 validator 明确指出的缺失 `parentId`，只扫描 PCB 文档块中 body 非空的 `COMPONENT` header id，只删除 `parentId` 既在官方缺失集合、又不在当前 component id 中的独立 `ATTR` 记录；保留全部 COMPONENT/PAD_NET/内嵌 SYMBOL 文档。复验官方 validator 错误 30 → 0，并在 `format_repair.json` 记录每条删除明细。真实板加去耦 C3 最终 `applied`，11 器件；在 0/0 基线上，ERC 0 / PCB DRC 0。

### 基线修复：真实工程基线 ERC 0 / PCB DRC 0

`changepilot repair-baseline <project>` 在真实嘉立创 EDA 中打开工程并原地修复；原文件先备份到证据目录 `backup/`：

1. **首次读数**：记录 ERC / PCB DRC 明细与对象。
2. **清理供应商覆写**：仅删除“内嵌器件库 DEVICE META 无 Supplier Part / Manufacturer Part 元数据”支撑的组件级覆写（真实板 20 条；官方示例 0 条），消除 `ATTRMATCHCODE` warning，不动有设备库元数据支撑的属性。
3. **同步网表 + 官方自动布线**：`pcb_Document.importChanges(undefined, true)` 清除 `Import Changes: Netlist Error`；随后调用官方 `startAutoRouting({optimization: 2})`（ULTRA_FAST），等待作业完成并保存。
4. **新会话复验**：重新打开工程，确认最终 ERC 0 / PCB DRC 0；证据写入 `REPAIR.md` / `repair_report.json`。

| Fixture | 规模 | ERC | PCB DRC | 自动布线 | 证据 |
|---|---|---:|---:|---:|---|
| 官方示例 `eprj3-example` | 12 器件 · 3 页 | 0 | 0 | 3,761 ms | `bench/results/baseline-repair/eprj3-example/REPAIR.md` |
| 真实板 `typec-555-breath-led` | 10 器件 · 8 网络 | 0 | 0 | 3,785 ms | `bench/results/baseline-repair/typec-555-breath-led/REPAIR.md` |

两个正式 fixture 均为 ERC 0 / PCB DRC 0 基线，ChangeBench 在 0/0 基线上全量运行。原始读数、备份与复验记录见各自 `REPAIR.md` / `repair_report.json`。

**0/0 基线下的产品行为**：

- `set_value` / `replace_part` 在 PCB 存在时追加 `sync_pcb` 动作，改完原理图后同步 PCB 并清掉因器件重建产生的悬空 Track/Via；若仍有 `No Connection`，调用官方自动布线补线（官方 `set-value-r1-10k` 验证：DRC 0）。
- `remove_component` 同步 PCB 时迭代清理被删器件留下的悬空 Track/Via（真实板官方 API 链：2 Track → 1 Track + 1 Via → 1 Track），再自动补线（官方 `remove-l1` 验证：DRC 0）。
- `add_decoupling` 在元件包络内生成最多 140 个候选摆放点，优先非 NC 违规最少、其次总数最少；放置后保存并调用官方自动布线（官方 `add-decoupling-c4-r1` 验证：DRC 0；真实板 `real-add-decoupling-c3-u1` 验证：DRC 0，C3 距 U1 90 单位）。
- 4.1.148 适配：该版本器件库模糊检索会把多单元电容阵列（`CAP-ARRAY` 8 脚）排在单颗 MLCC 前面；`planner` 的 `add_decoupling` 将检索放宽到 30 条，用 `library.rank_value_candidates(exclude_arrays=True)` 剔除阵列后逐个按符号实测引脚数，只接受 2 脚去耦电容（真实板端到端验证：10 → 11 器件、8 网络不变、ERC 0 / DRC 0）。
- `planner.py` 对没有供应商元数据的器件库不写组件级 `Supplier Part` / `Manufacturer Part` 覆写；`repair-baseline` 也可用于其它同类工程。

### 约束与边界（诚实声明）

- 当前支持 1 页原理图与常规 PCB 改版；跨页层次原理图、连接器针脚数量变更、整路电源方案替换（多器件协同）尚未实现。
- `replace_part` 依赖官方器件库搜索与同封装/同引脚校验；找不到匹配料号时计划被拒绝，不会硬改。
- `set_value` 保留原符号/封装/Device 绑定，但本工具不负责重新做 3D 模型或结构配合。
- 没有 GUI；对象是 CLI 与可被 Agent 调用的确定性引擎。
- 多模型已实测 3 条路线：本地 Qwen2.5-0.5B-Instruct、知乎直答 `zhida-fast-1p5`、阿里云百炼 `qwen-plus`；均记录真实请求与响应，不含密钥。

---

## ChangeBench：可复现的改版评测集

所有用例在 `bench/cases*.yaml` 中公开，运行前把 fixture 复制到 `runs/` 下独立工作目录，真实打开 EDA、真实写入、真实读回。

### 官方示例工程 `eprj3-example`（7 例）

| 用例 | 请求 | 期望 | 结果 |
| --- | --- | --- | --- |
| `set-value-r1-10k` | 把 R1 改成 10kΩ | applied，12 器件，R1=10kΩ，ERC 0 / DRC 0 | ✅ PASS，applied，105.14s |
| `replace-r1-c144833` | 把 R1 换成 C144833 | applied，12 器件，R1=10kΩ，ERC 0 / DRC 0 | ✅ PASS，applied，119.98s |
| `remove-l1` | 删除 L1 | applied，11 器件，L1 不存在，ERC 0 / DRC 0 | ✅ PASS，applied，113.07s |
| `add-decoupling-c4-r1` | 给 R1 加一颗 100nF 0402 去耦电容 | applied，13 器件，C4 接 VCC/GND，ERC 0 / DRC 0 | ✅ PASS，applied，196.41s |
| `reject-remove-locked-l1` | 锁定 L1 时删除 L1 | rejected_plan，不写入 | ✅ PASS，rejected_plan，43.34s |
| `rollback-add-decoupling-exact-lock` | strict-vcc 锁下加去耦 | rolled_back，constraint_locks 失败，逐文件恢复 | ✅ PASS，rolled_back，202.42s |
| `rollback-injected-verification` | 改值 + `--fault verify` | rolled_back，injected_fault 失败，逐文件恢复 | ✅ PASS，rolled_back，106.68s |

**官方示例套件实测：7/7 通过，总耗时 887.06 秒**（`bench/results/v0.1-official-example/REPORT.md`、`bench_report.json`；0/0 基线来自 `repair-baseline`）。

### 真实开源板 `typec-555-breath-led`（3 例）

Fixture 来源：`linxi27667/agent-eda-flow` revision `fb441236815e7c0d1c26ed79307064250c25a8cc`，子目录 `examples/case1-555-typec-breath-led/board_eprj3`，MIT 许可；`NOTICE.md` 与 `LICENSE` 随 fixture 保留。真实板基线 10 器件、8 网络、ERC 0、PCB DRC 0；基线备份与修复记录见 `bench/results/baseline-repair/typec-555-breath-led/`。

| 用例 | 请求 | 期望 | 结果 |
| --- | --- | --- | --- |
| `real-set-value-r1-4k7` | 把 R1 改成 4.7kΩ 0603 | applied，10 器件，R1=4.7kΩ，锁通过 | ✅ PASS，applied，100.44s |
| `real-add-decoupling-c3-u1` | 给 U1 加一颗 100nF 0603 去耦电容 | applied，11 器件，C3=100nF，锁通过 | ✅ PASS，applied，139.57s |
| `real-reject-remove-locked-u1` | 锁定 U1 时删除 U1 | rejected_plan，不写入 | ✅ PASS，rejected_plan，26.71s |

**真实板套件实测：3/3 通过，总耗时 266.74 秒**（`bench/results/v0.1-real-board/REPORT.md`、`bench_report.json`）。

> 注：真实板与官方示例的 ChangeBench 均在 ERC 0 / PCB DRC 0 基线上运行；改版后 ERC / PCB DRC 保持 0，非目标网络 0 改动。原始读数、备份与复验记录保存在 `bench/results/baseline-repair/`。

---

## 模型接入与实测（3 条路线）

ChangePilot 把模型放在「自然语言 → ChangeRequest」这一层，通过 OpenAI 兼容的 `chat/completions` 接入：

- 内置提供方配置：DeepSeek、通义千问 DashScope、智谱 GLM、Kimi、SiliconFlow、OpenRouter、火山方舟 Ark、知乎直答、OpenAI、Ollama 与本地 OpenAI 兼容服务等；
- 支持任意本地 OpenAI 兼容服务（llama.cpp / Ollama / vLLM 等）；
- API key 只从环境变量或本地 `models.yaml` 读取，不写入证据文件、不随仓库分发（`.gitignore` 已忽略 `models.yaml` 与 `runs/`）；证据中只记录 provider / model / base_url / `api_key_set`，不记录密钥；
- **LLM 输出必须通过 schema + 语义校验**，否则自动退回确定性规则解析（可用 `--strict-llm` 禁止回退做纯模型测试）。

### 同一组 4 条样例实测

四条固定样例：S1「把 R1 改成 10kΩ」、S2「删除 D1」、S3「把 R2 从 10kΩ 改为 4.7kΩ」、S4「在 VCC 和 GND 之间给 U1 加一颗 100nF 0603 去耦电容」。每条均保存原始响应与耗时于 `bench/results/models/`。

| 路线 | 提供方 / 模型 | S1 | S2 | S3 | S4 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| 本地 llama.cpp | `local` / `qwen2.5-0.5b-instruct`（Q4_K_M，468.6 MB） | accepted 0.45s | accepted 0.75s | accepted 0.62s | 语义护栏拒绝 2.01s（位号不能是 0603，自动规则回退） | 3/4 accepted + 1 条护栏拦截证据 |
| 知乎直答 | `zhihu` / `zhida-fast-1p5` | accepted 1.81s | accepted 2.23s | accepted 1.79s | accepted 1.81s | 4/4 accepted |
| 阿里云百炼 | `dashscope` / `qwen-plus` | accepted 1.03s | accepted 0.74s | accepted 0.87s | accepted 1.34s | 4/4 accepted |

接入适配：

- **知乎直答**：鉴权要求 `Authorization: Bearer` + `X-Request-Timestamp`（秒级 Unix 时间戳），请求体只发送官方支持的 `model` / `messages` / `stream`；其接口忽略 `system` 角色，客户端把系统提示词合并进单条用户消息，模型稳定输出严格 JSON。
- **阿里云百炼**：标准 OpenAI 兼容 `/chat/completions`，使用百炼工作空间专属兼容 endpoint（`provider` 名称 `dashscope`）。

### 真实 EDA 端到端（`--strict-llm`，禁止规则回退）

| 提供方 / 模型 | 样例 | 结果 | 耗时 | 复验 | 证据目录 |
| --- | --- | --- | ---: | --- | --- |
| 知乎直答 / `zhida-fast-1p5` | 把 R1 改成 10kΩ | applied，LLM accepted，fallback=false，12 器件 | 91.7s | ERC 0 / PCB DRC 0 | `bench/results/models/e2e_zhihu_zhida_fast_1p5_set_value_r1_10k/` |
| 阿里云百炼 / `qwen-plus` | 把 R1 改成 10kΩ | applied，LLM accepted，fallback=false，12 器件 | 89.23s | ERC 0 / PCB DRC 0 | `bench/results/models/e2e_dashscope_qwen_plus_set_value_r1_10k/` |

### 本地 Qwen2.5-0.5B-Instruct 补充说明

- 模型文件：`qwen2.5-0.5b-instruct-q4_k_m.gguf`（ModelScope 公开权重，468.6 MB）
- 推理引擎：llama.cpp `b13710`，`llama-server` 监听 `127.0.0.1:8080`，OpenAI 兼容接口
- 模型名：`qwen2.5-0.5b-instruct`
- 0.5B 小模型能稳定解析简单句式；S4 复杂句把封装值 `0603` 写进位号，被语义校验拦截并自动回退规则解析。`accepted:false` 的样本不计作模型成功解析，该记录保留为护栏证据。

### 复现命令

启动本地模型（Windows PowerShell，路径按本机安装调整）：

```powershell
D:\Apps\llm\llama.cpp\llama-server.exe `
  -m D:\Apps\llm\models\qwen2.5-0.5b-instruct-q4_k_m.gguf `
  --host 127.0.0.1 --port 8080 -c 2048 -t 6
```

> 也可用 Ollama / LM Studio / vLLM 等任何 OpenAI 兼容服务替代；`models.example.yaml` 给出了云端与本地配置模板。

测试模型真实解析（生成证据 JSON 到 `bench/results/models/`）：

```powershell
# 本地 Qwen
changepilot models test --provider local --model qwen2.5-0.5b-instruct --text "把 R1 改成 10kΩ"

# 知乎直答（Access Secret 放在环境变量 ZHIHU_ACCESS_SECRET）
changepilot models test --provider zhihu --model zhida-fast-1p5 --text "把 R1 改成 10kΩ"

# 阿里云百炼 qwen-plus（API Key 放在环境变量 DASHSCOPE_API_KEY；地址从百炼控制台复制）
changepilot models test --provider dashscope `
  --base-url "https://<你的百炼工作空间>.maas.aliyuncs.com/compatible-mode/v1" `
  --model qwen-plus --text "把 R1 改成 10kΩ"
```

`plan` / `run` / `bench` 都可附加 `--provider ... --model ... --strict-llm`；云端模型接入命令与 `models test` 相同。也可把多家配置与密钥写进本地 `models.yaml`（已被 `.gitignore` 排除），用 `--llm-config models.yaml` 加载；证据文件不含密钥。

---

## 快速开始

### 环境要求

- Windows 10/11（当前验证环境 Windows 本地）
- Python ≥ 3.11
- 嘉立创 EDA 专业版 ≥ 4.1.70（验证版本 4.1.148；需要已登录并能在桌面打开主窗口）
- 官方 `lceda-pro.exe`（安装器自带 CLI 子命令）
- 无需任何云端 API key 即可跑完整 ChangeBench；只有 `models test` 调用云端模型时才需要 key

### 安装

```powershell
cd changepilot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

如果 EDA 不在默认路径，设置：

```powershell
$env:CHANGEPILOT_EDA_EXE = "D:\Apps\lceda-pro\lceda-pro.exe"
```

> 临时文件不写系统临时目录（默认在 C 盘）：EDA invoke 的临时 JS 默认落在仓库内 `.tmp/`，pytest 临时目录为 `.pytest_tmp/`；如需改位置可设置 `CHANGEPILOT_TMPDIR`。本项目整体放在 D 盘，避免占用 C 盘空间。

检查与官方 CLI 的连接：

```powershell
changepilot doctor
```

看到 `connected: true`、`resultChannel: true` 和版本号即可。

### 跑测试套件（不依赖 EDA）

```powershell
pytest -q
```

当前为 **57 passed**，覆盖请求解析、模型输出语义校验、知乎直答协议适配、器件值等价、约束锁/区域封锁/diff、LLM 配置与密钥不落盘、legacy ATTR 定向清理、供应商覆写定向清理、4.1.148 器件库多单元电容阵列识别与剔除，以及 v0.2 的**组合改版编排**（分号分句、整组快照、任一步失败整组回滚、指定 LCSC 物料号）与 **ERC 基线残差吸收**（仅吸收同规则/同页且对象集合为基线严格子集的既有告警收缩，新增对象仍拦截）等纯逻辑。

### 01 · 读取真实工程（语义图）

```powershell
changepilot inspect bench/fixtures/typec-555-breath-led
changepilot scan bench/fixtures/eprj3-example --out runs/example_state.json
```

### 02 · 只做计划（不写工程，先审查）

```powershell
changepilot plan bench/fixtures/eprj3-example "把 R1 改成 10kΩ" `
  --lock examples/locks/eprj3-example.lock.yaml
```

### 03 · 执行一次真实改版

```powershell
changepilot run bench/fixtures/eprj3-example "把 R1 改成 10kΩ" `
  --lock examples/locks/eprj3-example.lock.yaml `
  --output-dir runs/demo_set_value
```

`--output-dir` 必须不存在或为空；运行后会生成上文列出的完整证据包。

### 03·补 · 组合改版：一条请求 → 多步 ECO（v0.2）

```powershell
changepilot combo <工程目录> `
  "把 R1 改成 10kΩ；给 U1 加一颗 100nF 0603 去耦电容 C3" `
  --output-dir runs/combo_example
```

- 多条请求用中文分号 `；` 或换行分隔，按顺序拆成子计划，逐步真实写入、逐步读回复验；支持改值/换料（可指定 `LCSC` 物料号，如 `C22843`）与新增去耦电容（可指定位号、封装、`LCSC`、目标器件/网络）。
- **原子性**：整组开始前对工程做外层快照；任一步验证失败即停止并整组回滚到改版前，输出 `rollback` 记录。
- **产物**：`CHANGESET.md` / `changeset.json`（组合变更单）、`diff_baseline_to_final.json`（累计 diff 与严格校验）、`steps/NN_*/`（每步完整单步证据）、`manifest_changeset_before/after.json`。
- 退出码：`0` = 全部 `applied`；`2` = 计划阶段被拒绝；`3` = 中途失败并已整组回滚。
- 真实板实测：在 6 页 / 61 器件 / 51 网络的开源 ESP32 音乐播放器上完成 6 步组合改版（4 处改值 + 2 颗去耦电容），6/6 通过、累计 725.52 秒；报告见 [`bench/results/v0.2-combo-musicplayer/REPORT.md`](bench/results/v0.2-combo-musicplayer/REPORT.md)。

### 04 · 运行真实板示例（3 例）

```powershell
changepilot bench run --cases bench/cases-real-board.yaml `
  --out bench/results/v0.1-real-board
```

> 运行前请关闭正在编辑同一工程的窗口或会话；`bench` 会串行打开工程，避免多个 session 冲突。单次完整 bench 建议留足 10 分钟，后台运行更稳妥。

### 04·补 · 修复/复核工程基线（可选，会原地修改工程）

```powershell
# 先自动备份原工程到证据目录，再清理无设备库元数据支撑的供应商覆写、同步网表、官方自动布线并复验
changepilot repair-baseline bench/fixtures/typec-555-breath-led
# 只读取数、不做修复时使用 inspect；不自动布线可加 --no-route
```

两个正式 fixture 已经修复为 ERC 0 / PCB DRC 0；原文件备份保存在 `bench/results/baseline-repair/<工程名>/backup/`，修复报告为同目录 `REPAIR.md` / `repair_report.json`。

### 05 · 运行官方示例套件（7 例）

```powershell
changepilot bench run --cases bench/cases.yaml `
  --out bench/results/v0.1-official-example
```

### 06 · 对比两份状态与严格约束校验

```powershell
changepilot diff runs/before.json runs/after.json `
  --lock examples/locks/eprj3-example.lock.yaml --strict
```

### 07 · 回滚自检

```powershell
changepilot run bench/fixtures/eprj3-example "把 R1 改成 10kΩ" `
  --lock examples/locks/eprj3-example.lock.yaml `
  --fault verify --output-dir runs/demo_rollback
```

预期 `status=rolled_back`、`verification_passed=false`、`failed_checks=[injected_fault]`、`restored_identical=true`。

---

## 目标验收表（当前完成度，诚实版）

| # | 立项目标 | 验收命令/证据 | 通过标准 | 当前状态 |
| --- | --- | --- | --- | --- |
| 1 | 解析真实 `.eprj3` 工程为语义图 | `changepilot inspect` / `scan`；`bench/results/v0.1-real-board` | 器件/网络/PCB 数量与 CLI 读回一致 | ✅ 已实现并在两个工程验证 |
| 2 | 变更需求编译为变更计划（含影响面） | `changepilot plan ... --lock ...`；`plan.json` | 输出受影响/保留清单，可人工审 | ✅ 四类请求已实现；计划被锁拦截路径已验证 |
| 3 | 换料改版（同封装同引脚） | `changepilot bench run --case replace-r1-c144833` | 仅目标位号/值变化，其余网络不变，ERC/DRC 不恶化 | ✅ 官方示例已通过（详见上方结果表） |
| 4 | 接口改版（连接器/针脚数） | — | 原理图/PCB/BOM 同步 | ⏳ 未实现（后续里程碑） |
| 5 | 电源改版（整路供电方案） | 当前仅 `add_decoupling` 局部去耦 | 电源网络/器件改动并复验 | 🟡 部分：新增去耦已通过官方示例+真实板；整路替换未实现 |
| 6 | 约束锁：锁定项一个不变 | `changepilot diff --strict`；`reject-*` / `rollback-*` 用例 | 锁命中写前拒绝；写后冲突必须回滚 | ✅ 已通过 3 个锁相关用例（1 拒绝 + 1 写后回滚 + 1 真实板拒绝） |
| 7 | 非目标网络零误改 | `verifier.py` / `verification.json` / `diff --strict` | 非目标网络等价性检查通过 | ✅ 已实现（含 primitive id 轮换时的规则计数回退） |
| 8 | 失败回滚 | `rollback-injected-verification`、真实板格式修复失败回滚路径 | 回滚后工程与快照一致 | ✅ 两种真实路径均已验证 `restored_identical=true` |
| 9 | 多模型实测（目标 ≥6 家） | `bench/results/models/`；`changepilot models test` | 写清模型名+版本、样例、预期、命令 | 🟡 已实测 3 条路线：本地 Qwen2.5-0.5B-Instruct、知乎直答 `zhida-fast-1p5`、阿里云百炼 `qwen-plus`（云端 2 家） |
| 10 | ≥3 个可运行测试案例 + ChangeBench | `pytest -q`；两份 bench 套件 | README 写明安装、运行命令、预期结果 | ✅ 10 个真实工程用例 + 57 个纯逻辑测试 |
| 11 | 组合改版（多步 ECO + 整组原子回滚） | `changepilot combo`；`bench/results/v0.2-combo-musicplayer/REPORT.md` | 多条请求按序执行、逐步复验、任一步失败整组回滚 | ✅ 开源 ESP32 音乐播放器 6 步实测 6/6 applied（4 改值 + 2 去耦，725.52s；ERC 新增 0，PCB DRC 1→0）；回滚路径有单测覆盖 |

**当前加权完成度自评**：核心闭环（语义图、四类改版、约束锁、等价复验、回滚、ChangeBench、真实板、基线修复、单元测试、多模型接入）已落地并有可复现证据；主演示视频已发布至抖音：ESP32 音乐播放器 6 步组合改版口播优化版（提示词与经验分享）https://www.douyin.com/video/7725480787461688595 （2026-12-31 22:51 发布，1 分 19 秒，平台审核中），并已按第三次驳回意见用于活动页重新投稿（活动页显示「作品审核中」）；历史版本：1 分 58 秒无口播版 https://www.douyin.com/video/7725323344987295039 （第三次驳回留档）、Type-C 555 板单颗去耦实录 https://www.douyin.com/video/7724921502763650342 （2026-12-30 发布，1 分 13 秒）、早期数据证据演示 https://www.douyin.com/video/7723305761559907610 （2026-12-26 发布，2 分 23 秒）；GitHub 公开仓库已推送至 https://github.com/prism707/changepilot ；接口改版、整路电源改版与更多模型厂商实测仍在推进。未把未完成项写成已通过。

## 演示视频

### 主片 · ESP32 音乐播放器 6 步组合改版（口播优化版，2026-12-31）

- **本地成品**：`ChangePilot_演示视频_音乐播放器组合改版_口播优化版_1080p.mp4`（1 分 19 秒 / 约 17.4 MB；1920×1080，30fps，H.264 High / yuv420p，AAC 44.1kHz 立体声；9 段 AI 口播 + 原创程序化 BGM，口播音色 `zh-CN-YunxiNeural`）。
- **整改来源**：2026-12-31 第三次驳回意见（①优化节奏、减少等待；②分享提示词与经验；③增加 AI 口播；④带正确可点击话题 `#嘉立创EDAAI生态热身赛`）→ 基于原 1 分 58 秒真实界面版本重剪：剔除等待段与黑帧，较长录屏片段 1.5×~3× 倍速，新增「实际输入提示词」卡、两张实战经验卡（提示词五要素 / 每步回读 + 整组回滚；多单元电容阵列按 2 脚符号实测过滤 / ERC 基线残差吸收）与终态结果卡。
- **录制环境**：嘉立创 EDA 专业版 V4.1.148 桌面端真实窗口录屏（对象为开源工程 `iyangming/esp32-music-player` 的 `MusicPlayer`：6 页原理图 / 61 器件 / 51 网络 / 2 层 72×48 mm；仅做倍速、裁切旧字幕与关键落位标注，未伪造任何界面）。
- **内容结构**：① 一句自然语言请求原文（位号 + 目标值 + 封装 + LCSC 物料号 + 连接网络）；② R7 / R10 / R13 / R14 原理图改值与逐步回读、同步 PCB；③ C21 1μF 0603（C95843）接 VBAT_ADC–GND、C20 10μF 0805（C1713）接 U6 功放 3V3–GND 的原理图放置连线；④ PCB 140 个候选位 DRC 评估 → 选位 R13 / U6 旁 → 重建覆铜 → 官方自动布线；⑤ 两条实战经验（五要素 + 写后回读/整组回滚；多单元电容阵列按 2 脚符号实测过滤；ERC 基线告警集合收缩按残差吸收）；⑥ 终态结果：6/6 applied、725.52s、器件 61→63、网络 51 不变、ERC 新增 0、PCB DRC 0 违规、pytest 57 passed。完整数据见 `bench/results/v0.2-combo-musicplayer/REPORT.md`。
- **公开链接**：抖音 https://www.douyin.com/video/7725480787461688595 （2026-12-31 22:51 发布，1 分 19 秒，平台审核中；标题《AI用嘉立创EDA改开源音乐播放器：提示词经验》，简介中的 `#嘉立创EDAAI生态热身赛` 通过抖音联想官方话题点选生成，发布后话题可点击跳转；活动页已重新提交，显示「作品审核中」）。

### 历史版本 · 无口播 1:58 版（第三次驳回留档，2026-12-31）

- **本地成品**：`ChangePilot_演示视频_音乐播放器组合改版_1080p.mp4`（1 分 58 秒；1920×1200，30fps，H.264 / AAC，原创程序化 BGM，无口播）。
- **公开链接**：抖音 https://www.douyin.com/video/7725323344987295039 （2026-12-31 12:40 发布；第三次驳回原因：等待多、未分享提示词/经验、无 AI 口播、话题未点选官方联想；已由口播优化版替换）。

### 历史版本 · Type-C 555 板单颗去耦实录（2026-12-30）

- **本地成品**：`ChangePilot_演示视频_嘉立创EDA实录_1080p.mp4`（1 分 13 秒 / 约 7.3 MB；1920×1200，30fps，H.264 High / yuv420p，AAC 44.1kHz 立体声，含原创程序化 BGM）。
- **录制环境**：嘉立创 EDA 专业版 V4.1.148 桌面端真实窗口录屏；任务：给真实开源板 `typec-555-breath-led` 加一颗 100nF 去耦电容。
- **内容结构**：打开真实工程 → 设计基线 → AI 规划 → 原理图放置 C3 并连线到 VBUS5V / GND → 局部放大检查 → 切 PCB 布局布线 → 覆铜 → 3D 预览；10 → 11 个器件、8 网络不变。该版因二审「案例过于简单，无法呈现 AI 画板能力」被驳回，已由主片替换投稿。
- **公开链接**：抖音 https://www.douyin.com/video/7724921502763650342 （2026-12-30 10:40 发布，1 分 13 秒；标题与简介保留 `#嘉立创EDA AI生态热身赛`）。

### 早期 · 数据证据演示（2026-12-26）

- **本地成品**：`ChangePilot_演示视频_1080p.mp4`（2 分 23 秒 / 约 36.0 MB；1920×1080，24fps，H.264 High / yuv420p，AAC 44.1kHz 立体声，含原创程序化 BGM）。
- **内容结构**：① 定位与六条不予立项差异；② 受约束改版流水线（请求解析→基线/影响面→约束锁→快照+真实写入→回读验证→ECO/回滚）；③ 基线修复（两个 fixture 基线 ERC 0 / PCB DRC 0，`repair-baseline` 全流程）；④ 官方示例 7/7 PASS（0/0 基线，总耗时 887.06s）；⑤ MIT 真实开源板 3/3 PASS（0/0 基线，总耗时 266.74s，含 primitive id 轮换与 30 条 legacy ATTR 定向修复）；⑥ 写前拦截与两条写后回滚证据；⑦ 模型接入实测（本地 Qwen2.5-0.5B-Instruct、知乎直答 `zhida-fast-1p5`、阿里云百炼 `qwen-plus`）与真实 EDA 端到端结果。
- **数据来源**：视频内所有耗时、状态、原始 JSON 与判定均来自 `bench/results/` 的真实运行证据文件，未使用预设或伪造结果；画面为基于证据文件渲染的 9 段动态图文，背景音乐为本地程序化合成的原创轻电子配乐（无第三方采样/素材）。
- **公开链接**：抖音 https://www.douyin.com/video/7723305761559907610 （2026-12-26 02:11 发布，2 分 23 秒，公开可访问；标题与简介保留 `#嘉立创EDA AI生态热身赛`）。

## 仓库结构

```text
changepilot/
├─ changepilot/
│  ├─ cli.py          # 命令行入口：doctor/inspect/plan/run/combo/diff/models/bench/repair-baseline
│  ├─ eda_cli.py      # 官方 lceda-pro CLI 封装（doctor/session/invoke/format validate）
│  ├─ eprj3.py        # .eprj3 解包、快照与文件级读取
│  ├─ state.py        # 工程状态采集（原理图/PCB/ERC/DRC）
│  ├─ compare.py      # 前后状态 diff、严格等价与违规检查
│  ├─ combo.py        # 组合改版：分号分句 → 多子计划按序执行 → 逐步复验 → 任一失败整组回滚 → ChangeSet ECO
│  ├─ locks.py        # 约束锁解析与哈希/区域/网络成员校验
│  ├─ intent.py       # 自然语言 → ChangeRequest（规则解析 + 语义校验）
│  ├─ llm.py          # OpenAI 兼容多厂商客户端与结构化输出
│  ├─ library.py      # 官方器件库搜索、选型、封装/引脚兼容、值等价
│  ├─ planner.py      # 类型化计划 + 影响面 + 写前锁检查
│  ├─ executor.py     # 真实写入：改值/换料/删除/去耦（符号+连线+PCB）
│  ├─ baseline_repair.py # 基线修复：供应商覆写清理 + 网表同步 + 官方自动布线
│  ├─ repair.py       # 官方 validator 指导的 PCB legacy 悬挂 ATTR 定向清理
│  ├─ verifier.py     # 验证闸门（锁/网络/ERC/DRC/格式）
│  ├─ runner.py       # 编排：快照→计划→写入→读回→修复→验证→ECO/回滚
│  ├─ eco.py          # ECO 工程变更单生成
│  └─ bench.py        # ChangeBench 执行、断言与报告
├─ bench/
│  ├─ cases.yaml              # 官方示例工程 7 例
│  ├─ cases-real-board.yaml   # MIT 真实开源板 3 例
│  ├─ fixtures/               # 两个测试工程（0/0 基线；原文件备份在 baseline-repair/）
│  └─ results/                # 证据与报告（v0.1-official-example / v0.1-real-board / v0.2-combo-musicplayer / baseline-repair / models）
├─ examples/locks/            # 约束锁 YAML 与说明
├─ tests/                     # pytest 单元测试（57 passed）
├─ models.example.yaml        # 多厂商模型配置模板（不含密钥）
├─ pyproject.toml
└─ README.md
```

---

## 已知限制与下一步

1. **接口改版 / 针脚数量变更**：尚未实现；下一步将增加连接器引脚映射表与多引脚网络重连计划器。
2. **整路电源改版**：先做单器件去耦与稳压器替换，再扩展到多器件协同的电源树变更。
3. **更多厂商模型实测**：已实测本地 Qwen2.5-0.5B-Instruct、知乎直答 `zhida-fast-1p5`、阿里云百炼 `qwen-plus`（云端 2 家）；接入层与配置模板可继续实测 DeepSeek、智谱、Kimi、火山方舟等，同一组样例与同一版本代码。
4. **演示视频**：主片为 ESP32 音乐播放器 6 步组合改版口播优化版（1 分 19 秒），已发布至抖音：https://www.douyin.com/video/7725480787461688595 （2026-12-31 22:51 发布，平台审核中），并用于活动页重新投稿；历史版本：1 分 58 秒无口播版（第三次驳回留档）https://www.douyin.com/video/7725323344987295039 、Type-C 555 板单颗去耦实录（1 分 13 秒）https://www.douyin.com/video/7724921502763650342 、早期数据证据演示（动态图文）https://www.douyin.com/video/7723305761559907610 。
5. **GitHub 公开仓库**：已创建并推送至 https://github.com/prism707/changepilot （Public，`main` 分支，保留连续提交记录）。
6. **基线修复的边界**：两个正式 fixture 的 ERC / PCB DRC 均为 0/0；`repair-baseline` 只处理“无设备库元数据支撑的供应商覆写 + 网表未同步 + 未布线”，不是任意 DRC 违规的万能修复器。无法自动收敛的违规仍会保留在报告里，验证闸门按 0 新增（或明确允许项）判定，不会隐藏失败。

---

## 许可与数据来源

- 本项目代码：MIT License（见仓库 LICENSE）。
- `bench/fixtures/eprj3-example`：嘉立创 EDA 官方示例工程（`eprj3-intro.md` 保留原始说明）。
- `bench/fixtures/typec-555-breath-led`：来自 `linxi27667/agent-eda-flow`（MIT），原始 `LICENSE`、`NOTICE.md` 保留在 fixture 目录；仅用于测试，不声称为本项目原创。
- v0.2 组合改版实测对象：开源工程 `iyangming/esp32-music-player` 的 `MusicPlayer`（<https://github.com/iyangming/esp32-music-player>）；该上游仓库 README 的 License 标注为 TBD，本项目只记录对其公开工程的实测结果，仓库与报告均不重新分发其工程文件。
- 第三方模型 `Qwen2.5-0.5B-Instruct` 权重版权归原作者所有，仓库不包含权重文件。

---

`#嘉立创EDA AI生态热身赛`（赛事统一话题）｜ 抖音官方可点击话题 `#嘉立创EDAAI生态热身赛` · ChangePilot · 2026