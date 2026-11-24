# 连接与故障说明

## 位置

- 共用入口：`/Users/jw/PycharmProjects/LLMSkills/joplin-notes/scripts/joplin_notes.py`。
- MacBook SSH 别名：`macmini`。连接失败时按执行环境的网络权限流程处理，不改用另一客户端重复写入。
- Mac mini CLI：`/opt/homebrew/bin/joplin`，独立 profile：`~/.config/joplin`。
- 同步服务：`https://joplin.enqi.work`。该 URL 是 Joplin Server 的入口，不是 Web Clipper Data API。
- MacBook 桌面版仍供用户日常编辑；模型不再使用它的 Web Clipper 作为另一个写入口。

## 安全检查

`probe` 不同步、不修改笔记，核对机器、CLI profile、同步目标、编辑器配置和密码可读性；返回 `authentication_verified: false`，不能据此宣称认证成功。脚本识别系统 ComputerName `macmini`；其他机器经 SSH 转发。不要将客户端 profile 或运行中的 SQLite 数据库通过 rsync 对拷。

CLI 若设置了自己的 `editor`，会覆盖脚本的 `EDITOR`；工具会停止，而不是静默启动其他编辑器或修改用户配置。

同步既检查退出码和错误输出，也要求本次日志有同步结束记录。DNS 诊断应结合 `scutil --dns` 和系统／Node.js 解析；未手动设置 DNS 不等于没有有效 DNS。

## 密码与 403：先解决认证

同步路径、用户名配置在 CLI profile 的 `settings.json`；密码由 Joplin 自己的安全设置存储管理，不应凭 settings.json 中没有密码就认定未配置。当前 CLI 用 `config sync.9.password` 显示掩码，工具只检查掩码是否存在，不导出配置或输出密码。

macOS Keychain 可用时，当前 CLI 的密码服务名为 `net.cozic.joplin-cli.setting.sync.9.password`，账号为 `<clientId>@joplin`。SSH 会话可能访问不到钥匙串；同一机器的桌面版和 CLI 也是独立 profile，不共享登录状态。不要复制桌面版数据库或批量导出钥匙串。

用户在 MacBook 或 mini 的终端运行：

```bash
python3 /Users/jw/PycharmProjects/LLMSkills/joplin-notes/scripts/joplin_notes.py login
```

输入的是现有 Joplin Server 账号密码，不是 Mac 登录密码、SSH 密码或端到端加密主密码。工具通过 stdin（远程时经 SSH）把单项密码交给 CLI `config --import`，不放入命令参数或操作记录，不改服务器地址和用户名；存储由 Joplin 管理。随后重查可读性并执行完整同步。

`AUTH_MISSING` 表示该运行环境中 CLI 没加载到密码；`AUTH_REJECTED` 表示本次同步收到 401/403，还可能涉及账号或权限。重新保存后仍失败时，检查同一账号的服务端认证日志／权限；不要反复改密码、DNS 或重建 profile。日志：mini `~/.config/joplin/log.txt`。只读取故障相关片段并脱敏。

2026-11-16 本次故障：先是 CLI 没加载密码；重新保存后曾返回账号密码错误并触发短暂登录限流。18:01 起认证及同步已成功，但工具把部分数据待解密的提示误判为同步失败，已修正。Server 登录密码和端到端加密密码是不同用途；只豁免已知的解密提示并在结果中返回 warnings，不忽略其他警告、同步错误或目标的 encryption_applied 状态。

随后确认：旧正文已解密不代表当前进程能加密新修改。18:04 本文写后上传遇到 `Master key is not loaded`，保留 written 操作记录。工具现在允许带解密提示的读取，但会在新写入前停止；用户用交互式 `e2ee decrypt` 解锁后再写／resume。不得把该错误解释为 Server 密码错误，也不要关闭加密或重建密钥。

## 写入记录与重试

操作锁和记录在 Mac mini 的 `~/.local/share/joplin-agent/`。目录权限为 700，操作记录为 600，包含恢复所需的旧内容和待写正文，不能提交仓库或贴出私人正文。

- `prepared`／`created`：结果未完全确认，可能已新建空笔记或已写入；先读目标、检查记录，不能换操作编号重建。
- `written`：本地写入已回读确认，服务器同步尚待确认；相同请求、相同 `operation-id` 重试只核对与同步，不再次追加。
- `complete`：该请求已经完成；相同请求重试返回原结果。

工作日志脚本会重新读取并生成正文，所以在部分成功后直接重跑会因请求变化被拒绝。此时执行 `python3 scripts/joplin_notes.py resume --operation-id "原编号"` 核对并同步，不换编号重复追加。

两端不同步时比较同一笔记 ID、标题、删除状态和更新时间。标题相同但 ID 不同可能是重复新建，不等于同一笔记被恢复。不得自动恢复回收站笔记或清理冲突副本。
