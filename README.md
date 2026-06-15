# zcode-cdp-ctl

通过 Chrome DevTools Protocol 程序化控制 ZCode 桌面应用，实现 GLM-5.2 的命令行调用。

## 背景

[ZCode](https://zcode.z.ai) 是智谱推出的 AI 编码 IDE（Electron 应用），内置 GLM-5.2 模型和 Coding Plan 计费。本工具通过 CDP 协议从命令行发送 prompt、读取响应，让 ZCode 可以被 Paseo、脚本、CI/CD 等外部系统驱动。

## 安装

### pip 安装（推荐）

```bash
pip install .
# 之后可直接使用 zcode-ctl 命令
```

### 手动使用

```bash
pip install websockets
python3 zcode_ctl.py <command>
```

### 作为 Claude Code / OpenCode skill

```bash
# Claude Code
ln -sf /path/to/zcode-cdp-ctl ~/.claude/skills/zcode-cdp-ctl

# OpenCode
ln -sf /path/to/zcode-cdp-ctl ~/.agents/skills/zcode-cdp-ctl
```

安装后，agent 会话中提到 `zcode`、`GLM-5.2`、`智谱` 时自动触发 skill。

## 快速开始

```bash
# 1. 启动 ZCode（自动带 CDP 端口）
zcode-ctl start

# 2. 一问一答
zcode-ctl ask "用 Python 写一个快排" --timeout 60

# 3. 指定工作目录（ZCode 会在该目录下创建文件）
zcode-ctl ask "创建 hello.py" --cwd ~/my-project

# 4. 查看状态
zcode-ctl status
```

## 命令参考

| 命令 | 说明 |
|------|------|
| `start [--cwd DIR]` | 启动 ZCode，开启 CDP |
| `send "prompt" [--cwd DIR]` | 发送 prompt（不等待响应） |
| `ask "prompt" [--cwd DIR] [--timeout 180]` | 发送 + 等待完成 + 输出响应 |
| `read [--wait] [--timeout 120]` | 读取最新响应 |
| `status` | JSON 输出：模型、生成状态、端口 |
| `stop` | 关闭 ZCode |

## 输出策略（三级降级）

```
ask --cwd /path "prompt"
  │
  ├── tier 1: DOM 纯文本段落          ← 总是输出（解释说明）
  │
  ├── tier 2: 文件系统 diff            ← 有 --cwd 且 ZCode 创建了文件时
  │
  └── tier 3: Shadow DOM 代码块提取    ← 仅当无文件变更时 fallback
```

- ZCode 在"完全访问"模式下是 agent，会直接创建/修改文件 → tier 2 最可靠
- 纯文本问答或 ZCode 只在聊天里贴代码 → tier 3 自动降级

## 工作原理

```
CLI → CDP WebSocket → ZCode Electron Renderer
         ↓
    1. 聚焦 contenteditable 输入框
    2. Input.insertText 注入文字
    3. 点击发送按钮
    4. 轮询停止按钮判断生成状态
    5. 读取 assistant 消息 + 扫描文件变更
```

## 注意事项

- ZCode 版本升级可能导致 DOM 选择器变化，选择器集中定义在 `zcode_ctl.py` 顶部便于更新
- CDP 端口默认 9225（避免与 Chrome 9222 / Codex 9224 冲突）
- 同一时间只能有一个 ZCode 实例运行 CDP
- `--cwd` 通过 prompt 指令实现（告知 ZCode cd 到指定目录），不依赖 ZCode 内部工作区 API
- 需要 macOS（ZCode 桌面版），Windows 理论可行但未测试

## License

MIT
