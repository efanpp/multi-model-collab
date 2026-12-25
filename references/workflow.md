# 工作流参考：架构、接口与排错

## 1. 数据流与文件总线

```
需求 → 豆包评审(R1) → 总控校准 → 五段式工单(TASK-xxx.md)
     → Codex 实现(exec / queue-live) → 快照审计 + 回归(verify.py)
     → 豆包复核(R2) → 总控核实并拍板
```

目标项目内的文件总线：

```
AGENTS.md                 产品红线 + 协作红线
.collab/
  contract.md             角色分工、状态机、六道验收门
  tasks/TASK-xxx.md       五段式工单
  reviews/R*.md           豆包评审/复核输入与输出
  runs/
    TASK-xxx.before.json  派发前全目录 SHA256 快照
    TASK-xxx.after.json   派发后立即快照
    TASK-xxx.jsonl        Codex 原始事件流
    TASK-xxx.summary.md   摘要（session_id、mode、exit_code、elapsed、回复）
    TASK-xxx.audit.md     验收结论
```

状态机：`DRAFT → REVIEWED → DISPATCHED → AUDITED → VERIFIED → MERGED`（打回则回到 `DISPATCHED`，复用同一 session）。

## 2. 五段式工单结构

固定五段，缺一不可：

1. `## 目标`：一句话说清要解决的问题
2. `## 允许文件`：反引号列出白名单路径，每行一项
3. `## 明确不做`：禁止改动的范围、依赖、文件类型
4. `## 功能规格` / `## 实现规格`：可验收的行为、数据结构、边界条件、测试要求
5. `## 验收`：命令与通过标准、完成后简要汇报项

`parse_allowed()` 只解析 `## 允许文件` 段内以 `- ` 开头的行，并只取首个反引号内容；行尾中文说明不会污染白名单。

## 3. 豆包桥 `doubao_bridge.py`

### 后端

- **CDP（默认）**：通过本地 9333 端口接管已登录的豆包桌面客户端，零 API 费用。首次需 `--ensure-cdp` 重启客户端一次（会关闭未保存对话），并强制 `DETACHED_PROCESS` + `CREATE_NEW_PROCESS_GROUP` 启动，否则 Windows 会在父进程退出时回收子进程。
- **Ark**：`--backend ark`，走火山引擎 Ark OpenAI 兼容接口，读取 `ARK_API_KEY`（可选 `ARK_MODEL_ID` / `ARK_BASE_URL`），不落盘密钥。

### 命令

```bash
python doubao_bridge.py --ensure-cdp
python doubao_bridge.py --health
python doubao_bridge.py --inspect     # 列出页面、输入框、发送按钮
python doubao_bridge.py --probe       # 发测试消息并 dump 回复 DOM（校准用）
python doubao_bridge.py --ask-file <prompt.md> --out <result.md> [--timeout 300]
python doubao_bridge.py --serve --port 15733   # HTTP: GET /health, POST /ask
```

### 实测 DOM 锚点（客户端改版后需重新校准）

- 聊天页：`doubao.com` 且不含 `agent-explore`
- 输入框：`[data-testid="chat_input"] [contenteditable="true"]` / `.tiptap.ProseMirror`
- 回复正文：`[data-testid="message_text_content"]`（取最后一条可见节点）
- 生成状态：只认可见的「停止生成 / 正在生成 / 正在回复」字样，忽略正文里出现的「思考中」等词
- 发送：优先专用发送按钮，否则 Enter；插入文本后校验消息节点数增加，最多重试 3 次

## 4. Codex 派发器 `dispatch_codex.py`

### Windows 可执行文件解析

不要直接用 `codex.cmd`（`subprocess` 调用会报 WinError 2）。`resolve_codex()` 优先定位 vendor 目录里的 `codex.exe`：

```
~/AppData/Roaming/npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe
```

找不到时回退 `shutil.which("codex.exe")`，若命中 `.cmd` 则包装为 `["cmd", "/c", path]`。

### 两种模式

| 模式 | 命令 | 适用场景 |
|---|---|---|
| `exec` | `codex exec --skip-git-repo-check -C <ROOT> -s workspace-write --json -` | 无人值守、批量 |
| `queue-live` | `--queue <APP_THREAD_ID>` → `codex queue --thread <ID> --message <工单>` | 需在 Codex 桌面 App 实时看到过程 |

`queue-live` 的等待逻辑：记录 rollout 当前字节偏移 → 入队 → 每 2s 按完整行增量读取新增事件 → 先匹配工单首行确认自己的消息已被消费 → 再等 `task_complete` → 落盘 `*.jsonl` 与 `*.summary.md`（`mode: queue-live`）。超时默认 600s，可用 `--timeout` 调整。

### 会话 ID 定位

- headless 会话：`*.summary.md` 的 `session_id`；原生 rollout 在 `~/.codex/sessions/YYYY/MM/DD/rollout-...-<id>.jsonl`
- 桌面 App 会话：`~/.codex/state_5.sqlite` 的 `threads` 表，筛选 `source='vscode'`，按 `created_at_ms` 倒序取最新；空会话未落盘，须先发一条消息才会出现 UUID。只读查询：

```python
import sqlite3
c = sqlite3.connect('file:' + os.path.expanduser('~/.codex/state_5.sqlite') + '?mode=ro', uri=True)
for r in c.execute("select created_at_ms, id, source, title from threads where source='vscode' order by created_at_ms desc limit 5"):
    print(r)
```

App 的列表默认只显示 `source='vscode'` 的交互会话，`source='exec'`（元数据 `originator='codex_exec'`）的 headless 线程虽已入库但被 UI 过滤，需 `codex resume <session_id>` 或 `show_session.py --resume` 查看。

## 5. 验收器 `verify.py`

- 比对 `before/after` 快照，输出 `CHANGED` 与 `GATE-6 FAIL（越界改动）`
- 回归命令探测顺序：`tests/core.test.js` → `package.json#scripts.test` → `pytest -q`；可用 `--test-cmd` 覆盖
- 单文件红线：默认检查根目录所有 `*.html` 是否含 `<script src=` / `<link rel="stylesheet"`；`--single-file <path>` 可指定单个目标
- 输出 `*.audit.md` 与 `VERDICT: PASS|FAIL`

## 6. 排错速查

| 现象 | 原因 | 处理 |
|---|---|---|
| `codex.cmd` 报 WinError 2 | Windows 下 `subprocess` 不能直接执行 `.cmd` | 用 `resolve_codex()` 定位 vendor `codex.exe` |
| 豆包 CDP 端口很快消失 | 客户端子进程随父进程回收 | `DETACHED_PROCESS \| CREATE_NEW_PROCESS_GROUP` 启动 |
| 长 prompt 未发出 | 富文本编辑器未提交 | 发送前确认消息节点增加，失败重试最多 3 次 |
| 豆包回复超时但已生成完毕 | 正文含「思考中」被误判生成中 | 生成状态只认可见停止/生成按钮文案；已有稳定文本则超时返回文本并 WARN |
| 会话列表看不到 exec 会话 | App 过滤 `source='exec'` | `codex resume <session_id>` 或 `show_session.py --resume` |
| `queue --resume` 报 `already has an active writer` | App 自身持有会话写锁，属正常 | 去掉 `--resume`，仅 `codex queue` 入队即可 |
| `queue --resume` 报 `start a local daemon` | 没有本地 daemon 且未指定 `--remote` | 同上，App 会话无需 `--resume` 即可自动消费队列 |
| 验收误报历史维护脚本越界 | 使用了当前快照而非执行后快照 | 以 `*.after.json` 为基线；后续更新快照仅在确认无污染时做 |
| 白名单解析把行尾说明当文件名 | 直接取了整行文本 | 只取首个反引号内容 |
| 客户端改版找不到 DOM 锚点 | 类名/测试 ID 变更 | `--inspect` + `--probe` 重新校准选择器 |
