---
name: zcode-cdp-ctl
description: Control ZCode desktop (GLM-5.2) via CDP. Triggers on "zcode", "ZCode", "GLM-5.2", "智谱", "zcode-ctl", "用 ZCode", "delegate to ZCode", "ZCode 写代码". Use when Claude/OpenAI quota is low, when 1M context is needed, when user asks to use ZCode or GLM-5.2, or for multi-model cross-verification.
---

# zcode-cdp-ctl — 通过 CDP 控制 ZCode 桌面应用

将任务委派给 ZCode（智谱 GLM-5.2），通过 Chrome DevTools Protocol 实现命令行控制。

## 前置条件

- ZCode 桌面版已安装（`/Applications/ZCode.app`）
- Python 3.10+ 且已安装 websockets：`pip3 install websockets`
- 脚本位置：`~/Projects/skills/zcode-cdp-ctl/zcode_ctl.py`

## 核心流程

### 1. 启动 ZCode

```bash
python3 ~/Projects/skills/zcode-cdp-ctl/zcode_ctl.py start
```

如果 ZCode 已在运行（status 返回 running: true），跳过此步。

### 2. 切换工作目录（如需要）

ZCode 内部通过 `window.zcode.activateOrSetWorkspace(path)` 切换工作区。
start 后调用一次即可，页面会导航到新工作区（page ID 会变，后续命令自动重新发现）。

当前限制：ZCode 在"完全访问"模式下是 agent，会在工作目录下直接创建/修改文件。
确保 `--cwd` 指向合理的项目目录，不要指向根目录或敏感目录。

### 3. 发送任务

```bash
# 一条龙：发送 + 等完成 + 输出响应
python3 ~/Projects/skills/zcode-cdp-ctl/zcode_ctl.py ask "你的 prompt" --timeout 180

# 或分步
python3 ~/Projects/skills/zcode-cdp-ctl/zcode_ctl.py send "你的 prompt"
python3 ~/Projects/skills/zcode-cdp-ctl/zcode_ctl.py read --wait --timeout 180
```

### 4. 读取结果（重要！）

ZCode 的输出分两种，**必须同时检查**：

**A. 文件产物（最可靠）**
ZCode 在"完全访问"模式下会直接在工作目录创建/修改文件。发送任务前后对比工作目录：

```bash
# 发送前：记录文件状态
find <cwd> -type f -newer /tmp/zcode-marker -name '*.py' -o -name '*.ts' -o -name '*.go' ...

# 发送后：读取新增/修改的文件
# 这些文件内容是 ZCode 的代码产物，直接 Read 即可
```

**B. 文本响应（DOM 抓取）**
`ask` 和 `read` 命令会输出 ZCode 的文本回答，包括解释说明和内联代码块。
代码块通过 Shadow DOM 穿透提取，格式为 markdown fenced code blocks。

### 5. 查询状态

```bash
python3 ~/Projects/skills/zcode-cdp-ctl/zcode_ctl.py status
# 返回 JSON: {"model": "GLM-5.2", "generating": false, "running": true, ...}
```

### 6. 关闭

```bash
python3 ~/Projects/skills/zcode-cdp-ctl/zcode_ctl.py stop
```

## 注意事项

- ZCode 默认处于"完全访问"模式，会执行命令、创建文件、跑测试——行为类似 Claude Code agent
- 复杂任务（如创建项目+编译+测试）可能超过默认 120s timeout，用 `--timeout 300` 加长
- 同一时间只能有一个活跃的 ZCode CDP 会话
- CDP 端口默认 9225（避免与 Chrome 9222 / Codex 9224 冲突）
- DOM 选择器绑定 ZCode 3.0.x 版本，升级后可能需要更新

## Prompt 技巧

- 纯问答（不创建文件）：prompt 前加"不要执行任何命令或创建文件，只用文本回答"
- 指定工作目录：prompt 里写"请在 /path/to/dir 目录下工作"
- 代码审查：把文件内容传给 ZCode 做异构模型交叉审查

## 给其他 agent 会话的说明

如果你是一个新的 Claude Code / OpenCode 会话，加载了这个 skill：

1. 你可以通过 `zcode_ctl.py` 把任务委派给 ZCode（GLM-5.2 模型）
2. 先 `status` 检查 ZCode 是否在运行，没运行就 `start`
3. 用 `ask` 发送任务，像调用一个子 agent 一样
4. 读取 `ask` 的 stdout 获取文本响应
5. 如果任务涉及创建文件，还要检查工作目录下的新增文件
6. ZCode 的响应质量接近 Claude Opus 级别（GLM-5.2 SWE-Bench Pro 全球第一），可用于交叉验证
