---
name: multi-model-collab
display_name: 多模型协作流水线
display_name_en: Multi-Model Collaboration Pipeline
version: 1.0.0
description: Orchestrate an asynchronous, file-bus collaboration pipeline between WorkBuddy (controller), Codex CLI (implementer), and Doubao (independent reviewer) for software development tasks. This skill should be used when the user asks to set up or run multi-model collaboration, 三方协作/多模型协作/协作链路, have Codex and Doubao review or implement code together, dispatch work orders to Codex, or replay/audit Codex sessions. Includes CDP/Ark bridge for Doubao, headless and desktop-App real-time queue dispatchers, snapshot-based whitelist auditing, and session viewer.
description_zh: 用「共享契约 + 文件总线 + 可编程桥」把 WorkBuddy（总控）、Codex CLI（实现）、豆包（独立评审）组成异步协作流水线，支持豆包 CDP/Ark 桥、Codex headless 与桌面 App 实时队列派发、白名单快照审计、回归测试与会话回放。
description_en: Asynchronous file-bus pipeline connecting WorkBuddy (controller), Codex CLI (implementer) and Doubao (reviewer), with CDP/Ark bridges, headless and desktop-App live queue dispatch, whitelist snapshot auditing, regression gates and session replay.
agent_created: true
---

# 多模型协作流水线（WorkBuddy × Codex × 豆包）

## 目的

用「共享契约 + 文件总线 + 可编程桥」把三个模型组成异步流水线，替代不稳定的三方实时群聊：WorkBuddy 担任总控与验收，Codex CLI 负责实现与重构，豆包负责独立评审、用例设计与改后复核。每个环节都可复现、可审计、可回放。

## 何时使用

- 用户要求搭建或运行「多模型协作 / 三方协作 / 协作链路」，让 WorkBuddy、Codex、豆包协同开发
- 需要把五段式工单派发给 Codex 并做白名单审计、回归测试
- 需要让豆包作为独立评审方输出挑刺、测试用例或复核结论
- 需要查看或恢复 Codex 的历史会话（含 headless `exec` 与桌面 App 实时队列两种）

## 角色边界

| 角色 | 职责 | 禁止 |
|---|---|---|
| WorkBuddy（总控） | 定红线、评审汇总、校准用例、拆五段式工单、派发、审计 diff、拍板合并或打回 | 不绕过验收直接合并 |
| Codex（实现方） | 仅按工单在白名单内实现并自测 | 不越界改文件、不新增无关文档 |
| 豆包（独立评审方） | 需求挑刺、生成回归用例、改后独立复核 | 不直接改代码；评审结论须由总控核实后采纳 |

## 快速开始

所有脚本位于本技能目录的 `scripts/`，**从目标项目根目录运行**（或设置环境变量 `COLLAB_PROJECT_ROOT` 指向目标项目）：

```bash
SK=<本技能目录>/scripts
```

### 1. 初始化项目总线（首次）

在目标项目根目录创建 `.collab/{tasks,reviews,runs}/` 与 `scripts/`、`tests/`，把 `assets/AGENTS.template.md` 复制为 `AGENTS.md`（按项目红线调整），把 `assets/contract.template.md` 复制为 `.collab/contract.md`，并按需补充项目专属回归测试。

### 2. 打通豆包通道（按需）

```bash
python $SK/doubao_bridge.py --ensure-cdp     # 重启豆包客户端并开启 CDP 9333（会短暂关闭窗口）
python $SK/doubao_bridge.py --health
python $SK/doubao_bridge.py --ask-file .collab/reviews/R1.prompt.md --out .collab/reviews/R1.md --timeout 300
```

默认走 CDP 接管已登录客户端；无人值守场景可切 `--backend ark`，用环境变量 `ARK_API_KEY` 走火山引擎 Ark OpenAI 兼容接口（密钥只存环境变量，不落文件）。

### 3. 跑完整一轮闭环

```bash
# 1) 豆包独立评审（prompt 中附 README、AGENTS.md 与核心代码片段）
python $SK/doubao_bridge.py --ask-file .collab/reviews/R1.prompt.md --out .collab/reviews/R1.md --timeout 300

# 2) 总控校准评审结论，写五段式工单 .collab/tasks/TASK-001.md（模板见 references/templates.md）

# 3) 派发 Codex（二选一）
python $SK/dispatch_codex.py .collab/tasks/TASK-001.md                       # headless exec
python $SK/dispatch_codex.py --queue <APP_THREAD_ID> .collab/tasks/TASK-001.md  # 桌面 App 实时可见

# 4) 验收：文件白名单 + 回归测试 + 可选单文件红线
python $SK/verify.py .collab/tasks/TASK-001.md

# 5) 豆包复核（附评审、工单、验收结论、测试源码），总控核实后落盘结论
python $SK/doubao_bridge.py --ask-file .collab/reviews/R2.prompt.md --out .collab/reviews/R2.md --timeout 300
```

### 4. 会话查看与恢复

```bash
python $SK/show_session.py                      # 列出全部工单会话与 session_id
python $SK/show_session.py TASK-001             # 查看工单输入 + Codex 消息 + 执行轨迹
python $SK/show_session.py TASK-001 --only messages
python $SK/show_session.py TASK-001 --full
python $SK/show_session.py --resume TASK-001    # 恢复交互 TUI
python $SK/show_session.py --resume TASK-001 --command  # 只打印恢复命令
```

## 两种 Codex 派发模式

- **headless `exec`（默认）**：`codex exec --skip-git-repo-check -C <ROOT> -s workspace-write --json -`，stdin 喂工单全文，适合无人值守；会话会落盘为 `source=exec`，桌面 App 列表默认不显示，需用 `show_session.py --resume` 或 `codex resume <session_id>` 回看。
- **实时队列 `--queue <APP_THREAD_ID>`（推荐需要实时可见时使用）**：`codex queue --thread <ID> --message <工单>`。App 自带 app-server 持有该会话的 writer 并自动消费队列，**无需 `--resume` 或额外 daemon**；工单与 Codex 每一步实时滚动在 Codex 桌面 App 里。前置条件：目标会话已在 App 中发过至少一条消息（空会话尚未落盘 UUID），可从 `~/.codex/state_5.sqlite` 的 `threads` 表按 `source='vscode'` 与创建时间查最新 UUID。单条消息受 Windows 命令行长度限制，工单控制在 7000 字符内。

## 六道质量门（验收必查）

1. **白名单零越界**：`before/after` 全目录 SHA256 快照比对，仅允许工单 `## 允许文件` 列出的文件变动（读取「执行后即刻快照」，避免后续维护脚本污染历史验收）
2. **回归测试**：`verify.py` 自动探测 `tests/core.test.js` / `npm test` / `pytest -q`，或显式 `--test-cmd`
3. **项目红线**：如单文件无外部依赖，`verify.py` 检查根目录 `.html` 不含 `<script src=` / `<link rel="stylesheet"`（`--single-file` 可指定目标，多文件项目用 `--skip-single-file` 跳过）
4. **评审校准**：总控必须核实评审方给出的测试用例与缺陷结论，不得直接照抄（评审方构造的棋盘/数据可能有误）
5. **调用链核实**：对「漏统计 / 漏调用」类指控，先查真实调用链再决定是否打回
6. **打回复用会话**：不通过时用同一会话继续（`codex exec resume <session_id>` 或 `codex queue --thread <ID> --message <打回意见>`），避免重新交底

## 关键约束

- 所有脚本从 `COLLAB_PROJECT_ROOT`（默认 cwd）定位目标项目，不硬编码业务文件名
- 豆包桥在 Windows 上必须用 `DETACHED_PROCESS` 启动客户端，否则 CDP 进程会随父进程被回收
- 生成状态判定只认可见的「停止生成 / 正在生成 / 正在回复」，避免正文出现「思考中」等词造成误判
- 长 prompt 需发送确认 + 最多 3 次重试；工单白名单解析只取首个反引号路径，避免行尾说明被误判越界

## 资源

- `references/workflow.md`：完整数据流、契约细节、DOM 锚点、Windows 踩坑与排错速查
- `references/templates.md`：五段式工单、评审 prompt、复核 prompt 模板
- `assets/AGENTS.template.md`、`assets/contract.template.md`：可复制到目标项目的红线与契约模板
- `scripts/`：`doubao_bridge.py`、`dispatch_codex.py`、`verify.py`、`show_session.py`
