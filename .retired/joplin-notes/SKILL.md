---
name: joplin-notes
description: 通过统一的 Mac mini 客户端查找、读取、新建、修改或同步 Joplin 笔记；MacBook 自动经 SSH 调用同一工具。用户提到 Joplin 笔记或要求读写其中内容时使用。
---

# Joplin Notes

两台机器使用同一套规则和脚本。Joplin Server／数据库继续运行在 Mac mini，阿里云只转发；模型操作的是 Mac mini 的独立 CLI 客户端，不直接写 Server 数据库，也不切换到 MacBook Web Clipper 写另一份副本。Mac mini 可以新增和修改，不再采用“只新增”的旧规则。

## 唯一操作入口

从本 skill 目录解析 `scripts/joplin_notes.py`。在 Mac mini 本机执行；在 MacBook 执行相同命令时自动通过 SSH 主机 `macmini` 调用。正文由 stdin 传入，不放进命令行参数。输出是 JSON。

```bash
python3 scripts/joplin_notes.py probe
python3 scripts/joplin_notes.py list --title '笔记标题'
python3 scripts/joplin_notes.py read --title '笔记标题' --note-id '已核对的ID'
```

- `probe` 检查配置和 CLI 是否加载同步密码，不验证服务端认证。常规读写无需额外运行 probe，已内置同样预检和写前同步；`list` 返回笔记本及笔记元数据，包括删除、冲突状态。
- `read` 返回正文和 `revision`。标题精确匹配；同名时必须指定 ID，指定 ID 仍校验标题。
- 找不到、在回收站、属于冲突副本或尚未解密时停止，不把“更新”变成“新建”或“恢复”。

## 认证失败时

- `AUTH_MISSING`：Mac mini CLI 没有加载同步密码。请用户在自己的终端运行 `python3 /Users/jw/PycharmProjects/LLMSkills/joplin-notes/scripts/joplin_notes.py login`，隐藏输入当前 Joplin Server 账号密码；命令自动经 SSH 保存到 mini 的 CLI，再验证同步。不要让用户把密码发进聊天，不在命令参数、skill 或草稿中存密码。
- `AUTH_REJECTED`：服务端返回 401/403，核对账号、凭据和服务端权限；403 本身不能证明密码缺失。不要重复排查 DNS，也不要切换客户端绕过失败。
- `/api/ping` 正常只说明服务可达；probe 成功只说明本地配置和密码可读，只有完整同步成功才可以继续写入。
- `AUTH_RATE_LIMITED` 表示登录限流，按服务端提示等待，不连续运行 login。同步成功但提示部分数据待解密时，报告 `warnings`，不要让用户重输 Server 密码；目标笔记仍须通过未解密状态检查。
- `ENCRYPTION_LOCKED`：读取可用，但编辑后可能无法加密上传，所以先解锁再写。用户在 MacBook 终端执行 `ssh -t macmini 'PATH=/opt/homebrew/bin:/usr/bin:/bin /opt/homebrew/bin/joplin --profile /Users/jw/.config/joplin e2ee decrypt'`，按提示输入端到端加密主密码。不要关闭加密或生成新密钥；若原操作已经是 written，解锁后用 resume，不重复编辑。
- 普通文档更新遇到此类阻塞时，一次定位后报告具体阻塞。已有成稿保存到 `~/.local/share/joplin-agent/drafts/`（目录 700、文件 600），说明尚未写入，不反复重做诊断。恢复后重新读取目标与 revision，再合并成稿；不能直接覆盖可能已变化的笔记。凭据存放和更多诊断见下方连接说明。

## 修改和新增

用户要求修改时，先读最新正文，在保留原有事实的基础上编辑；不明确的内容标为待核实。只有用户要求预览或目标、写入意图不明确时，先展示草稿。明确授权的写入直接执行，不重复索取确认。

```bash
python3 scripts/joplin_notes.py update --title '笔记标题' --note-id '已核对的ID' --revision 'read返回的revision' --operation-id '本次操作唯一编号' < 修改稿.md
python3 scripts/joplin_notes.py append --title '笔记标题' --note-id '已核对的ID' --revision 'read返回的revision' --operation-id '本次操作唯一编号' < 追加稿.md
python3 scripts/joplin_notes.py create --title '新笔记标题' --parent-id '已核对的笔记本ID' --operation-id '本次操作唯一编号' < 正文.md
```

`operation-id` 使用 UUID 或其他 8–80 位字母、数字、下划线、短横线标识；同一次请求的重试沿用原值及原输入，不能换号重建。支持 `--dry-run`，会同步和核对，但不改笔记。

脚本将操作串行执行，写入前检查版本，写后核对标题、正文、笔记本，再同步并核对。版本变化时重新读取、合并，不直接重放旧正文；只有确认旧请求未执行才改用新的操作编号。已写入但同步失败时，执行 `python3 scripts/joplin_notes.py resume --operation-id "原编号"` 核对并同步，不能重复追加或创建。结果不明时停止并查看操作记录。

创建只用于用户明确要求的新笔记，必须选已有笔记本；存在同名笔记（包括回收站）时先核对，不重复导入。普通正文更新不会修改标题或笔记本。

需要直接可见的图片时，使用 `update --image-file /绝对路径/图片.png`，并在正文放一个 `{{JOPLIN_IMAGE}}`。工具通过同一 mini CLI 添加附件、替换为 Joplin 图片链接并同步，支持单张不超过 8 MiB 的 PNG；不使用仅本机可访问的文件路径。附件阶段结果不明时停止核对，不换操作编号重复添加。

## 两台机器交接顺序

- MacBook 人工修改或删除后，先点击同步并等待完成，再交给模型处理同一篇笔记。
- 模型通过本工具处理完、服务器同步成功后，MacBook 再同步并确认内容，然后继续人工编辑。
- 同一篇笔记处理期间不在另一端同时动笔。模型任务也等上一项完成后再发下一项；失败时先解决原操作。
- 本地锁只串行化共用工具的操作，不是跨客户端锁，也不承诺按两台机器的点击时间全局排序。未同步的远端编辑无法被版本校验提前发现。

## 边界与结果

- 所有 Joplin skill 共用此工具；工作日志的日期编号由 `../work-journal/scripts/prepend_worklog.py` 处理，再调用本入口。
- 不绕过脚本直接执行 CLI `edit`、`import`、`restore`、`rmnote`，不修改 SQLite 文件。工具仅以只读方式读取 CLI 本地数据库，写入全部走 Joplin CLI。
- 重命名、移动、删除、恢复暂不向模型工具开放。用户明确要求此类操作时，说明当前工具限制，先定位 ID 和状态；不要改成新建或擅自执行其他动作。
- 不输出 token、密码或无关笔记正文。故障排查及操作记录见 [连接与故障说明](references/joplin-setup.md)。
- `server_synced: true` 表示 Mac mini 已与服务器同步；不等于 MacBook 已下载。只有在 MacBook 实际同步并核对后，才报告“MacBook 已收到”。报告标题和 `[:/note_id]` 链接。
- 人工在 MacBook 编辑同一篇笔记时，先完成同步再交给模型；脚本的本地锁不能阻止远端同时编辑，发生冲突时保留双方内容，不自动覆盖。
