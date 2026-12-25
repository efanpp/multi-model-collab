# multi-model-collab

一套已在真实项目中跑通的**多模型异步协作流水线**：把 WorkBuddy（总控）、Codex CLI（实现方）和豆包（独立评审方）通过「共享契约 + 文件总线 + 可编程桥」串起来，而不是依赖不稳定的三方实时群聊。

每个环节都可复现、可审计、可回放：评审结论与工单留痕、Codex 改动受文件白名单约束、回归测试自动验收、会话可查看与恢复。

## 角色分工

| 角色 | 职责 | 禁止 |
|---|---|---|
| WorkBuddy（总控） | 定红线、汇总评审、校准用例、拆五段式工单、派发、审计 diff、拍板合并或打回 | 不绕过验收直接合并 |
| Codex CLI（实现方） | 仅按工单在白名单内实现并自测 | 不越界改文件、不新增无关文档 |
| 豆包（独立评审方） | 需求挑刺、生成回归用例、改后独立复核 | 不直接改代码；结论须由总控核实后采纳 |

## 安装

作为 WorkBuddy 用户级技能安装（任选一种）：

```bash
# 方式 A：直接 clone 到技能目录
git clone https://github.com/efanpp/multi-model-collab.git ~/.workbuddy/skills/multi-model-collab

# 方式 B：下载仓库 ZIP，解压到 ~/.workbuddy/skills/multi-model-collab/
```

安装后在对话里说「用多模型协作跑这个需求」或「让 Codex 和豆包一起评审」即可触发；也可以直接调用本目录下的 `scripts/*.py`。

## 环境依赖

- Python 3.8+（零第三方依赖即可运行派发、验收与会话查看；豆包 CDP 桥需要 `pip install playwright`，不装浏览器，接管本机客户端内核）
- [Codex CLI](https://github.com/openai/codex) 0.179+，已完成登录
- 豆包客户端（CDP 模式，需重启一次开启 `127.0.0.1:9333`）**或**火山引擎 Ark API Key（Ark 模式，设环境变量 `ARK_API_KEY`）
- Node.js（若项目回归测试是 `tests/core.test.js`）；Python/pytest 项目亦可

## 快速开始

所有脚本从**目标项目根目录**运行（或设置 `COLLAB_PROJECT_ROOT` 指向它）：

```bash
SK=~/.workbuddy/skills/multi-model-collab/scripts

# 1) 初始化项目总线：复制 assets/AGENTS.template.md → AGENTS.md，
#    assets/contract.template.md → .collab/contract.md，建 .collab/{tasks,reviews,runs}/

# 2) 打通豆包通道
python $SK/doubao_bridge.py --ensure-cdp     # 重启豆包客户端并开 CDP 9333
python $SK/doubao_bridge.py --health

# 3) 豆包独立评审
python $SK/doubao_bridge.py --ask-file .collab/reviews/R1.prompt.md --out .collab/reviews/R1.md --timeout 300

# 4) 总控校准评审结论，写五段式工单 .collab/tasks/TASK-001.md

# 5) 派发 Codex（headless 或桌面 App 实时可见，二选一）
python $SK/dispatch_codex.py .collab/tasks/TASK-001.md
python $SK/dispatch_codex.py --queue <APP_THREAD_ID> .collab/tasks/TASK-001.md

# 6) 验收：文件白名单 + 回归测试 + 可选单文件红线
python $SK/verify.py .collab/tasks/TASK-001.md

# 7) 豆包复核，总控核实结论
python $SK/doubao_bridge.py --ask-file .collab/reviews/R2.prompt.md --out .collab/reviews/R2.md --timeout 300
```

## 两种 Codex 派发模式

- **headless `exec`（默认）**：`codex exec --skip-git-repo-check -C <ROOT> -s workspace-write --json -`，stdin 喂工单全文，适合无人值守。会话落盘为 `source=exec`，桌面 App 列表默认不显示，可用 `show_session.py` 回看或恢复。
- **实时队列 `--queue <APP_THREAD_ID>`**：`codex queue --thread <ID> --message <工单>`。Codex 桌面 App 自带的 app-server 持有会话 writer 并自动消费队列，工单与 Codex 每一步实时滚动在 App 界面里，无需另起 daemon。前提：目标会话已在 App 中发过至少一条消息（空会话尚未落盘 UUID）；可从 `~/.codex/state_5.sqlite` 的 `threads` 表按 `source='vscode'` 与创建时间查最新 UUID。单条消息受 Windows 命令行长度限制，工单建议控制在 7000 字符内。

## 会话查看与恢复

```bash
python $SK/show_session.py                      # 列出全部工单会话与 session_id
python $SK/show_session.py TASK-001             # 查看工单输入 + Codex 消息 + 执行轨迹
python $SK/show_session.py TASK-001 --only messages
python $SK/show_session.py TASK-001 --full
python $SK/show_session.py --resume TASK-001    # 恢复交互 TUI
python $SK/show_session.py --resume TASK-001 --command  # 只打印恢复命令
```

## 六道验收门

1. **白名单零越界**：执行前后全目录 SHA256 快照比对，只允许工单 `## 允许文件` 列出的文件变动
2. **回归测试**：自动探测 `tests/core.test.js` / `npm test` / `pytest -q`，或显式 `--test-cmd`
3. **项目红线**：如单文件无外部依赖，检查根目录 `.html` 不含 `<script src=` / `<link rel="stylesheet"`（`--skip-single-file` 可跳过）
4. **评审校准**：总控必须核实评审方给出的用例与缺陷结论，不得直接照抄
5. **调用链核实**：对「漏统计 / 漏调用」类指控，先查真实调用链再决定是否打回
6. **打回复用会话**：不通过时在同一会话继续，避免重新交底与上下文丢失

## 文件结构

```
SKILL.md                      触发场景、角色边界、快速开始、质量门
references/workflow.md        完整数据流、文件总线、DOM 锚点、Windows 踩坑与排错速查
references/templates.md       五段式工单、评审 / 复核 prompt 模板
assets/AGENTS.template.md     复制到目标项目的红线模板
assets/contract.template.md   复制到目标项目的协作契约模板
scripts/doubao_bridge.py      豆包 CDP / Ark 桥（HTTP + CLI）
scripts/dispatch_codex.py     工单派发器（exec / queue-live 双模式 + 快照）
scripts/verify.py             白名单审计 + 回归测试 + 项目红线
scripts/show_session.py       会话查看与一键恢复
```

## 已知边界

- 豆包 CDP 模式依赖客户端当前 DOM 结构，客户端改版后需用 `--inspect` / `--probe` 重新校准选择器；也可改用 `--backend ark` 走官方 API
- Windows 上启动豆包客户端必须使用 `DETACHED_PROCESS`，否则 CDP 进程会随父进程回收
- 项目若非 git 仓库，越界审计依赖全目录快照而非 `git diff`

## 许可

未指定开源许可证，仅供学习交流；如需在商业项目中使用，请自行评估并补充相应许可声明。
