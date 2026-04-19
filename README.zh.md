# cc-monitor

实时监控 Claude Code 的 token 消耗与费用估算，以**项目维度**聚合数据。

[English](README.md)

## 特性

- **项目级聚合** — 同时监控多个项目的 token 消耗与费用
- **实时 TUI** — 基于 `rich` 的终端界面，每 2 秒自动刷新
- **自动滚动 operations** — 最近的操作记录自动轮播，无需手动翻页
- **费用 spike 告警** — 检测 5 分钟内费用突增 ≥$0.50，视觉横幅 + 终端 bell 提醒
- **会话结束自动总结** — 检测到会话结束后自动写入 `~/.claude/cc-monitor-sessions.jsonl`，并在 stderr 打印一行总结
- **双数据源** — JSONL 日志（精确）+ PostToolUse Hook（实时时序）
- **费用估算** — 按模型定价自动估算，支持 Sonnet / Opus / Haiku
- **Compact 检测** — 自动识别上下文压缩事件，显示节省的 token
- **零侵入** — 通过 Claude Code 官方 Hook 机制采集，无需修改 Claude Code 本身

## 架构

```
~/.claude/projects/          JSONL 日志（精确 token 数）
        │
        ▼
  cc_monitor.monitor ──────── HTTP :7723/state
  (daemon)          ▲
        │           │
  hook events    cc_monitor.tui
  (PostToolUse)  (terminal UI)
```

- **src/cc_monitor/** — 模块化 Python 包
  - `monitor.py` — 协调 watcher + server 线程
  - `watcher.py` — tail JSONL 文件并聚合数据
  - `server.py` — HTTP hook 服务器（`/state` 端点）
  - `tui.py` — 终端 UI，从 monitor 拉取状态并渲染
  - `models.py` — `Session`、`Project`、`ToolStats` 等数据模型
  - `pricing.py` — 模型定价表和费用估算
  - `parser.py` — JSONL 解析和工具描述辅助函数
- **post_tool_use.sh** — Claude Code 的 PostToolUse hook 脚本（安装时会复制到 `~/.claude/`）

## 安装

### 依赖

- Python >= 3.10
- [rich](https://github.com/Textualize/rich) >= 13.0（TUI 渲染）

### 快速开始

```bash
# 1. 克隆项目
git clone ... cc-monitor
cd cc-monitor

# 2. 安装项目（推荐开发模式）
python -m pip install -e .

# 3. 一键安装 hook
#    - 自动复制脚本到 ~/.claude/cc-monitor-post_tool_use.sh
#    - 自动合并 ~/.claude/settings.json 的 PostToolUse 配置
cc-monitor-install

# 4. 启动 monitor 守护进程（后台）
cc-monitor &

# 5. 启动 TUI（新开终端）
cc-monitor-tui
```

如果你不想安装到环境里，也可以直接运行：

```bash
python -m cc_monitor          # 启动守护进程
python -m cc_monitor.tui      # 启动 TUI
```

如果你希望手动配置 hook，可参考 [settings.json.template](/settings.json.template)。

### 卸载

```bash
# 1. 卸载包
python -m pip uninstall cc-monitor

# 2. 删除 hook 脚本和 settings.json 中的 PostToolUse 配置
rm ~/.claude/cc-monitor-post_tool_use.sh
```

然后手动编辑 `~/.claude/settings.json`，删除 `hooks.PostToolUse` 中指向 `cc-monitor-post_tool_use.sh` 的条目。

## 命令

安装后会提供这 3 个标准命令：

- `cc-monitor-install`：安装 hook 到 `~/.claude/`
- `cc-monitor`：启动后台 monitor
- `cc-monitor-tui`：启动终端 UI

安装器还支持：

- `cc-monitor-install --help`
- `cc-monitor-install --dry-run`
- `cc-monitor-install --claude-dir /path/to/.claude`

## UI 说明

```
┌─────────────────────────────────────────────────────────────────┐
│ cc-monitor  ● hook  ● jsonl  refreshed 14:38:42  total: $7.72   │
├─────────────────────────────────────────────────────────────────┤
│ ⚠ my-startup +$0.82                                            │
├───────────────────┬─────────────────────────────────────────────┤
│ PROJECTS          │  my-startup                                  │
│                   │  ┌──────────────────────────────────────┐   │
│ ● my-startup $4.21│  │ 1.24M tokens  $4.21  12 sessions  8× │   │
│   api-gateway$1.87│  ├──────────────────────────────────────┤   │
│   data-pipeli$0.94│  │ current session  #a3f2               │   │
│   infra-scrip$0.52│  │ ┌────────┐ ┌────────┐ ┌──────────┐ │   │
│   docs-site  $0.18│  │ │ 134k   │ │ $0.43  │ │ 2.1k     │ │   │
│                   │  │ │input   │ │session │ │cache hit │ │   │
│                   │  │ │tokens  │ │cost    │ │tokens    │ │   │
│                   │  │ └────────┘ └────────┘ └──────────┘ │   │
│                   │  ├──────────────────────────────────────┤   │
│                   │  │ bash      ████████████  769k  $2.18  │   │
│                   │  │ file_read ████░░░░░░░░  298k  $0.95  │   │
│                   │  │ compact   ───────────  -842k  saved  │   │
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

## 会话结束自动总结

当 Claude Code 会话结束（JSONL 5 分钟无更新）时，`cc-monitor` 会自动：

1. 将总结记录追加到 `~/.claude/cc-monitor-sessions.jsonl`
2. 在 stderr 打印一行总结：
   ```
   cc-monitor: session ended  #a3f2d1e9  2.0k tokens  $0.43  (compaction saved 96k tokens)
   ```

你可以用这个文件做历史分析：
```bash
cat ~/.claude/cc-monitor-sessions.jsonl | jq -s 'group_by(.project)[] | {project: .[0].project, sessions: length, total_cost: map(.total_cost) | add}'
```

## 开发

```bash
# 安装开发依赖
python -m pip install -e ".[dev]"

# 运行测试
pytest

# 运行特定模块测试
pytest tests/test_parser.py
pytest tests/test_state.py
pytest tests/test_tui.py
```

## 数据来源

| 数据 | 来源 | 精度 |
|------|------|------|
| token 数 | JSONL tail | 精确（官方计数） |
| 操作归因 | JSONL tool_use blocks | 高 |
| 操作时序 | Hook PostToolUse | 实时 |
| compact 检测 | JSONL system message | 高 |
| 费用 | 按模型 pricing 估算 | ~99% |

## 故障排查

### TUI 显示 "monitor not responding"

- 确认 monitor 已启动：`cc-monitor &` 或 `python -m cc_monitor`
- 检查 7723 端口是否被占用：`lsof -i :7723`
- 查看 monitor 日志是否有异常

### Hook 已安装但操作列表不实时更新

- 某些 Claude Code 版本存在 Hook 漏触发的情况，token 和费用仍会通过 JSONL 准确统计，只是时序列表会稍有延迟
- 检查 `~/.claude/settings.json` 中 `hooks.PostToolUse` 是否正确指向 `cc-monitor-post_tool_use.sh`
- 确认脚本有执行权限：`chmod +x ~/.claude/cc-monitor-post_tool_use.sh`

### 项目名显示异常

cc-monitor 会自动解析 Claude Code 编码的路径前缀。如果你发现项目名被截断或保留了过多路径段，可以检查 `~/.claude/projects/` 下的目录名格式。

## 已知限制

- Hook 在某些 Claude Code 版本可能漏触发，但 JSONL 数据仍然准确
- Context window 用量用 `input_tokens` 近似，非精确值
- Compact 检测依赖 JSONL message 内容，极少数情况可能漏检
