# cc-monitor

实时监控 Claude Code 的 token 消耗，以项目为维度聚合数据。

## 架构

```
~/.claude/projects/          JSONL 日志（精确 token 数）
        │
        ▼
  monitor.py ──────────────── HTTP :7723/state
  (daemon)          ▲
        │           │
  hook events    tui.py
  (PostToolUse)  (terminal UI)
```

- **monitor.py** — 后台守护进程，tail JSONL + 接收 hook 事件，聚合数据
- **tui.py** — 终端 UI，每 2s 从 monitor 拉取状态渲染
- **hooks/** — 注入到 Claude Code 的 PostToolUse shell script

## 安装

```bash
# 1. 安装依赖
pip install rich

# 2. 克隆 / 复制 cc-monitor 到本地
git clone ... cc-monitor
cd cc-monitor

# 3. 配置 hook（在你的项目目录或全局）
# 编辑 ~/.claude/settings.json，加入：
```

```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": ".*",
        "hooks": [
          {
            "type": "command",
            "command": "bash /absolute/path/to/cc-monitor/hooks/post_tool_use.sh"
          }
        ]
      }
    ]
  }
}
```

```bash
# 4. 启动 monitor 守护进程（后台）
python src/monitor.py &

# 5. 启动 TUI（新开终端）
python src/tui.py
```

## UI 说明

```
┌─────────────────────────────────────────────────────────────────┐
│ cc-monitor  ● hook  ● jsonl  refreshed 14:38:42  today: $7.72   │
├───────────────────┬─────────────────────────────────────────────┤
│ PROJECTS          │  my-startup                                  │
│                   │  ┌──────────────────────────────────────┐   │
│ ● my-startup $4.21│  │ 1.24M tokens  $4.21  12 sessions  8× │   │
│   api-gateway$1.87│  ├──────────────────────────────────────┤   │
│   data-pipeli$0.94│  │ context: ████████░░░░  134k/200k 67% │   │
│   infra-scrip$0.52│  ├──────────────────────────────────────┤   │
│   docs-site  $0.18│  │ bash      ████████████  769k  $2.18  │   │
│                   │  │ file_read ████░░░░░░░░  298k  $0.95  │   │
│                   │  │ compact   ───────────  -842k  saved  │   │
│                   │  ├──────────────────────────────────────┤   │
│                   │  │ #a3f2 ● 14:21  134k  $0.43  1× bash41│   │
│                   │  │ #9d1b   10:05  312k  $0.98  3× bash89│   │
│                   │  ├──────────────────────────────────────┤   │
│                   │  │ 14:38  bash      pytest tests/  +2.3k│   │
│                   │  │ 14:37  bash      find . -name   +8.9k│   │
│                   │  │ 14:32  compact   230k → 134k    -96k │   │
└───────────────────┴─────────────────────────────────────────────┘
│ ↑↓ select project  ·  q quit  ·  refreshes every 2s            │
└─────────────────────────────────────────────────────────────────┘
```

## 数据来源

| 数据 | 来源 | 精度 |
|------|------|------|
| token 数 | JSONL tail | 精确（官方计数） |
| 操作归因 | JSONL tool_use blocks | 高 |
| 操作时序 | Hook PostToolUse | 实时 |
| compact 检测 | JSONL system message | 高 |
| 费用 | 按模型 pricing 估算 | ~99% |

## 已知限制

- Hook 在某些 Claude Code 版本可能漏触发，但 JSONL 数据仍然准确
- Context window 用量用 input_tokens 近似，非精确值
- Compact 检测依赖 JSONL message 内容，极少数情况可能漏检
