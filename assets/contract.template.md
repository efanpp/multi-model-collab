# 三方协作契约（WorkBuddy × Codex × 豆包）

详细工作流与排错见 `multi-model-collab` 技能的 `references/workflow.md`。

## 角色分工

| 角色 | 职责 | 入口 |
|---|---|---|
| WorkBuddy（总控/验收） | 拆需求、写工单、审计改动、跑回归、拍板合并或打回 | 本会话 |
| Codex（实现方） | 按工单在白名单内实现并自测 | `python $SK/dispatch_codex.py .collab/tasks/TASK-xxx.md` |
| 豆包（独立评审方） | 需求挑刺、回归用例生成、改后复核；不直接改代码 | `python $SK/doubao_bridge.py --ask-file <prompt> --out <result>` |

`$SK` 为 `multi-model-collab` 技能的 `scripts/` 目录；从本项目根目录运行，或设置 `COLLAB_PROJECT_ROOT`。

## 文件总线

```
.collab/
  contract.md          本契约
  tasks/TASK-xxx.md    工单（五段式，派发给 Codex）
  reviews/             豆包评审与复核输入/输出
  runs/                Codex 原始 JSONL、摘要、文件快照与验收结论
scripts/               可选：项目自有辅助脚本
tests/                 核心逻辑回归测试（无额外依赖）
```

## 状态机

`DRAFT → REVIEWED → DISPATCHED → AUDITED → RECHECKED → DONE | REJECTED（退回 Codex 同会话重做）`

## 工单五段式（缺一不可）

1. **允许文件**：精确文件白名单，白名单外禁止触碰
2. **明确不做**：禁止顺手文档、抽象、依赖、功能扩张
3. **规格与指定测试**：可验收的行为与 2–5 个核心测试，禁止 mock 凑数
4. **实现风格与规模**：精简、Fail Fast、不静默吞错、保持红线约束
5. **Git / 卫生**：遵守版本控制约定、不产生无关文件、不回滚他人改动

## 六道验收门

1. 无多余文档/注释噪音
2. 无防御性冗余与静默兜底
3. 无过度抽象
4. 测试覆盖核心行为与边界，而非静态配置
5. 未触碰 `AGENTS.md` 产品红线
6. 文件快照比对：改动严格落在白名单内

## 常用命令

```bash
python $SK/doubao_bridge.py --ensure-cdp          # 启用豆包客户端 CDP（会重启一次客户端）
python $SK/doubao_bridge.py --health              # 检查豆包桥
python $SK/doubao_bridge.py --ask-file .collab/reviews/xxx.prompt.md --out .collab/reviews/xxx.md
python $SK/dispatch_codex.py .collab/tasks/TASK-001.md
python $SK/dispatch_codex.py --queue <APP_THREAD_ID> .collab/tasks/TASK-001.md
python $SK/verify.py .collab/tasks/TASK-001.md
python $SK/show_session.py --list
```
