# ChangePilot · 硬件工程改版 Agent

> **受约束、可验证、可回滚的嘉立创 EDA 工程 ECO 引擎**  
> `#嘉立创EDA AI生态热身赛` ｜ 赛道：AI Agent ｜ 对应官方方向 2「AI 辅助工程改版」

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
| ① | 只换界面或加按钮 | 无 UI，做的是 CLI + 受约束 Agent 工作流；新增能力是变更影响面分析、约束锁、ECO 补丁、写后等价性复验与回滚 |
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
        │  若官方 importChanges 在旧版 epcb2 上遗留悬空 legacy ATTR：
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

### 两个已在真实工程上踩到并修掉的问题

这两处分是本次工程实现里最值得评审关注的部分：

1. **`importChanges(schUuid, true)` 全量导入导致 PCB primitive id 轮换**  
   真实板的 PCB 旧对象 id 全部重建，按对象 key 对比 DRC 会误报大量「消失/新增」。`verifier.py` 检测到 id 轮换后自动切换为**规则计数回退比较**：按 `rule/severity` 计算 delta，新增仅允许 `add_decoupling` 的 `No Connection` 正向增加且总量 ≤2，其余规则正向 delta 一律失败；证据中记录 `comparison_mode`、`primitive_ids_rotated`、`rule_deltas`、`new_allowed`、`new_forbidden`、`removed`。没有隐藏失败或放松阈值。
2. **旧版 `.epcb2` 的 legacy 独立 ATTR 在器件重建后悬挂**  
   官方 `format validate --lenient true` 报 30 个 `REF_DANGLING`。新增 `repair.py`：只解析官方 validator 明确指出的缺失 `parentId`，只扫描 PCB 文档块中 body 非空的 `COMPONENT` header id，只删除 `parentId` 既在官方缺失集合、又不在当前 component id 中的独立 `ATTR` 记录；保留全部 COMPONENT/PAD_NET/内嵌 SYMBOL 文档。删除后重跑官方 validator，错误 30 → 0，并在 `format_repair.json` 记录每条删除明细。真实板新增去耦 C3 最终 `applied`，11 器件、ERC 1 warning（与基线一致）、PCB DRC 27（与基线一致）。

### 约束与边界（诚实声明）

- 当前支持 1 页原理图与常规 PCB 改版；跨页层次原理图、连接器针脚数量变更、整路电源方案替换（多器件协同）尚未实现。
- `replace_part` 依赖官方器件库搜索与同封装/同引脚校验；找不到匹配料号时计划被拒绝，不会硬改。
- `set_value` 保留原符号/封装/Device 绑定，但本工具不负责重新做 3D 模型或结构配合。
- 没有 GUI；对象是 CLI 与可被 Agent 调用的确定性引擎。
- 多模型当前只完成了 Qwen2.5-0.5B-Instruct（本地 llama.cpp，OpenAI 兼容接口）实测；本机没有其他厂商 API key，未伪造云端记录。

---

## ChangeBench：可复现的改版评测集

所有用例在 `bench/cases*.yaml` 中公开，运行前把 fixture 复制到 `runs/` 下独立工作目录，真实打开 EDA、真实写入、真实读回。

### 官方示例工程 `eprj3-example`（7 例）

| 用例 | 请求 | 期望 | 结果 |
| --- | --- | --- | --- |
| `set-value-r1-10k` | 把 R1 改成 10kΩ | applied，12 器件，R1=10kΩ | ✅ PASS，applied，70.30s |
| `replace-r1-c144833` | 把 R1 换成 C144833 | applied，12 器件，R1=10kΩ | ✅ PASS，applied，69.89s |
| `remove-l1` | 删除 L1 | applied，11 器件，L1 不存在 | ✅ PASS，applied，76.72s |
| `add-decoupling-c4-r1` | 给 R1 加一颗 100nF 0402 去耦电容 | applied，13 器件，C4 接 VCC/GND | ✅ PASS，applied，123.42s |
| `reject-remove-locked-l1` | 锁定 L1 时删除 L1 | rejected_plan，不写入 | ✅ PASS，rejected_plan，21.17s |
| `rollback-add-decoupling-exact-lock` | strict-vcc 锁下加去耦 | rolled_back，constraint_locks 失败，逐文件恢复 | ✅ PASS，rolled_back，120.67s |
| `rollback-injected-verification` | 改值 + `--fault verify` | rolled_back，injected_fault 失败，逐文件恢复 | ✅ PASS，rolled_back，75.18s |

**官方示例套件实测：7/7 通过，总耗时 557.36 秒**（`bench/results/v0.1-official-example/REPORT.md`、`bench_report.json`）。

### 真实开源板 `typec-555-breath-led`（3 例）

Fixture 来源：`linxi27667/agent-eda-flow` revision `fb441236815e7c0d1c26ed79307064250c25a8cc`，子目录 `examples/case1-555-typec-breath-led/board_eprj3`，MIT 许可；`NOTICE.md` 与 `LICENSE` 随 fixture 保留。真实板基线 10 器件、8 网络、ERC 1 warning（`ATTRMATCHCODE`）、PCB DRC 27（`No Connection` 26 + `Import Changes:Netlist Error` 1）。

| 用例 | 请求 | 期望 | 结果 |
| --- | --- | --- | --- |
| `real-set-value-r1-4k7` | 把 R1 改成 4.7kΩ 0603 | applied，10 器件，R1=4.7kΩ，锁通过 | ✅ PASS，applied，62.83s |
| `real-add-decoupling-c3-u1` | 给 U1 加一颗 100nF 0603 去耦电容 | applied，11 器件，C3=100nF，锁通过 | ✅ PASS，applied，124.80s |
| `real-reject-remove-locked-u1` | 锁定 U1 时删除 U1 | rejected_plan，不写入 | ✅ PASS，rejected_plan，28.98s |

**真实板套件实测：3/3 通过，总耗时 216.63 秒**（`bench/results/v0.1-real-board/REPORT.md`、`bench_report.json`）。

> 注：真实板 ERC 基线的 1 个 warning 与 PCB DRC 基线的 27 个条目在改版前后保持一致，测试判定要求「不新增错误/不恶化」，不是把所有历史问题清成 0。

---

## 模型接入与实测（至少 1 家厂商）

ChangePilot 把模型放在「自然语言 → ChangeRequest」这一层，通过 OpenAI 兼容的 `chat/completions` 接入：

- 内置提供方配置：DeepSeek、通义千问 DashScope、智谱 GLM、Kimi、SiliconFlow、OpenRouter、火山方舟 Ark、OpenAI、Ollama 与本地 OpenAI 兼容服务等；
- 支持任意本地 OpenAI 兼容服务（llama.cpp / Ollama / vLLM 等）；
- API key 只从环境变量或模型配置文件读取，不写入证据文件，不随仓库分发（`.gitignore` 已忽略 `models.yaml` 与 `runs/`）；
- **LLM 输出必须通过 schema + 语义校验**，否则自动退回确定性规则解析（可用 `--strict-llm` 禁止回退做纯模型测试）。

### 本次实测：Qwen2.5-0.5B-Instruct（本地 llama.cpp，Q4_K_M）

- 模型文件：`qwen2.5-0.5b-instruct-q4_k_m.gguf`（ModelScope 公开权重，468.6 MB）
- 推理引擎：llama.cpp `b13710`，`llama-server` 监听 `127.0.0.1:8080`，OpenAI 兼容接口
- 模型名：`qwen2.5-0.5b-instruct`
- 同版本代码、同一组自然语言样例的实测记录位于 `bench/results/models/`：

| 记录 | 输入 | 模型原始输出 | 结果 |
| --- | --- | --- | --- |
| `models_local_set_value_r1_10k.json` | 把 R1 改成 10kΩ | `{"intent":"set_value","target":"R1","value":"10kΩ"}` | accepted，0.45s |
| `models_local_remove_d1.json` | 删除 D1 | `{"intent":"remove_component","target":"D1"}` | accepted，0.75s |
| `models_local_set_value_r2_4k7.json` | 把 R2 从 10kΩ 改为 4.7kΩ | `{"intent":"set_value","target":"R2","value":"4.7kΩ"}` | accepted，0.62s |
| `models_local_add_decoupling_guardrail.json` | 在 VCC 和 GND 之间给 U1 加一颗 100nF 0603 去耦电容 | `... "designator":"0603" ...` | rejected：语义校验拒绝（位号不能是 0603），实际运行改由规则解析回退 |

**边界说明**：0.5B 小模型能稳定解析简单句式，复杂句式会把封装值写进位号或把位号写进网络列表；这正是保留语义校验与规则回退的原因。我们如实记录这次拦截证据，没有把 `accepted:false` 的样本算作模型成功解析；端到端运行中由规则回退兜底。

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
changepilot models test `
  --provider local `
  --base-url http://127.0.0.1:8080/v1 `
  --model qwen2.5-0.5b-instruct `
  --text "把 R1 改成 10kΩ"
```

`plan` / `run` / `bench` 都可附加 `--provider local --base-url http://127.0.0.1:8080/v1 --model qwen2.5-0.5b-instruct`，让 LLM 先解析、语义校验失败后再走规则回退。

> 说明：当前没有云端厂商 API key，因此「多厂商兼容加分」尚未计入；已实现的接入层与配置模板支持后续在不改核心代码的情况下补测其他厂商。

---

## 快速开始

### 环境要求

- Windows 10/11（当前验证环境 Windows 本地）
- Python ≥ 3.11
- 嘉立创 EDA 专业版 ≥ 4.1.70（本次实测 4.1.140；需要已登录并能在桌面打开主窗口）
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

检查与官方 CLI 的连接：

```powershell
changepilot doctor
```

看到 `connected: true`、`resultChannel: true` 和版本号即可。

### 跑测试套件（不依赖 EDA）

```powershell
pytest -q
```

当前为 **32 passed**，覆盖请求解析、模型输出语义校验、器件值等价、约束锁/区域封锁/diff、LLM 配置与密钥不落盘、legacy ATTR 定向清理等纯逻辑。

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

### 04 · 运行真实板示例（3 例）

```powershell
changepilot bench run --cases bench/cases-real-board.yaml `
  --out bench/results/v0.1-real-board
```

> 运行前请关闭正在编辑同一工程的窗口或会话；`bench` 会串行打开工程，避免多个 session 冲突。单次完整 bench 建议留足 10 分钟，后台运行更稳妥。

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
| 9 | 多模型实测（目标 ≥6 家） | `bench/results/models/`；`changepilot models test` | 写清模型名+版本、样例、预期、命令 | 🟡 已完成 1 家（Qwen2.5-0.5B-Instruct 本地）；无其他厂商 key，未补测 |
| 10 | ≥3 个可运行测试案例 + ChangeBench | `pytest -q`；两份 bench 套件 | README 写明安装、运行命令、预期结果 | ✅ 10 个真实工程用例 + 32 个纯逻辑测试 |

**当前加权完成度自评**：核心闭环（语义图、四类改版、约束锁、等价复验、回滚、ChangeBench、真实板、单元测试）已落地并有可复现证据；演示视频字幕演示版已生成（1920×1080 / 24fps / 2 分 19 秒 / H.264），待上传公开平台；接口改版、整路电源改版、多厂商扩展与 GitHub 公开推送仍在推进。未把未完成项写成已通过。

## 演示视频

- **本地成品**：`ChangePilot_演示视频_1080p.mp4`（1920×1080，24fps，H.264，2 分 19 秒，约 5.2 MB，字幕演示版）。
- **内容结构**：① 定位与六条不予立项差异；② 受约束改版流水线（请求解析→基线/影响面→约束锁→快照+真实写入→回读验证→ECO/回滚）；③ 官方示例 7/7 PASS（总耗时 557.36s）；④ MIT 真实开源板 3/3 PASS（总耗时 216.63s，含 primitive id 轮换与 30 条 legacy ATTR 定向修复）；⑤ 写前拦截与两条写后回滚证据；⑥ Qwen2.5-0.5B-Instruct 本地 4 条实测与语义护栏。
- **数据来源**：视频内所有耗时、状态、原始 JSON 与判定均来自 `bench/results/` 的真实运行证据文件，未使用预设或伪造结果；画面为基于证据文件渲染的字幕演示版。
- **待办**：上传至公开视频平台（B 站 / 抖音 / 小红书 / 知乎视频等），视频标题或简介保留 `#嘉立创EDA AI生态热身赛`，并将链接补到本 README 与报名表。

## 仓库结构

```text
changepilot/
├─ changepilot/
│  ├─ cli.py          # 命令行入口：doctor/inspect/plan/run/diff/models/bench
│  ├─ eda_cli.py      # 官方 lceda-pro CLI 封装（doctor/session/invoke/format validate）
│  ├─ eprj3.py        # .eprj3 解包、快照与文件级读取
│  ├─ state.py        # 工程状态采集（原理图/PCB/ERC/DRC）
│  ├─ compare.py      # 前后状态 diff、严格等价与违规检查
│  ├─ locks.py        # 约束锁解析与哈希/区域/网络成员校验
│  ├─ intent.py       # 自然语言 → ChangeRequest（规则解析 + 语义校验）
│  ├─ llm.py          # OpenAI 兼容多厂商客户端与结构化输出
│  ├─ library.py      # 官方器件库搜索、选型、封装/引脚兼容、值等价
│  ├─ planner.py      # 类型化计划 + 影响面 + 写前锁检查
│  ├─ executor.py     # 真实写入：改值/换料/删除/去耦（符号+连线+PCB）
│  ├─ repair.py       # 官方 validator 指导的 PCB legacy 悬挂 ATTR 定向清理
│  ├─ verifier.py     # 验证闸门（锁/网络/ERC/DRC/格式）
│  ├─ runner.py       # 编排：快照→计划→写入→读回→修复→验证→ECO/回滚
│  ├─ eco.py          # ECO 工程变更单生成
│  └─ bench.py        # ChangeBench 执行、断言与报告
├─ bench/
│  ├─ cases.yaml              # 官方示例工程 7 例
│  ├─ cases-real-board.yaml   # MIT 真实开源板 3 例
│  ├─ fixtures/               # 两个测试工程（原始文件，不手改）
│  └─ results/                # 证据与报告（v0.1-official-example / v0.1-real-board / models）
├─ examples/locks/            # 约束锁 YAML 与说明
├─ tests/                     # pytest 单元测试（32 passed）
├─ models.example.yaml        # 多厂商模型配置模板（不含密钥）
├─ pyproject.toml
└─ README.md
```

---

## 已知限制与下一步

1. **接口改版 / 针脚数量变更**：尚未实现；下一步将增加连接器引脚映射表与多引脚网络重连计划器。
2. **整路电源改版**：先做单器件去耦与稳压器替换，再扩展到多器件协同的电源树变更。
3. **多厂商模型实测**：接入层已完成，需在有 API key 后补测 DashScope、DeepSeek、智谱、Kimi、火山方舟等；同一测试样例与同一版本代码。
4. **演示视频**：字幕演示版已生成（2 分 19 秒，1080p，H.264），待上传公开平台并回填链接；若后续补录真实桌面操作，可作为第二版补充。
5. **GitHub 公开仓库**：本地 git 已初始化并完成首次提交准备，待老板登录 GitHub 新建公开仓库并授权推送。
6. **真实板 DRC 基线问题**：真实板自带 26 个 `No Connection` 与 1 个 `Netlist Error`，本工具验证口径是「不新增错误」，不会假装修复了历史问题。

---

## 许可与数据来源

- 本项目代码：MIT License（见仓库 LICENSE）。
- `bench/fixtures/eprj3-example`：嘉立创 EDA 官方示例工程（`eprj3-intro.md` 保留原始说明）。
- `bench/fixtures/typec-555-breath-led`：来自 `linxi27667/agent-eda-flow`（MIT），原始 `LICENSE`、`NOTICE.md` 保留在 fixture 目录；仅用于测试，不声称为本项目原创。
- 第三方模型 `Qwen2.5-0.5B-Instruct` 权重版权归原作者所有，仓库不包含权重文件。

---

`#嘉立创EDA AI生态热身赛` · ChangePilot · 2026