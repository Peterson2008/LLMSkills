---
name: immich-to-obsidian
description: 将 Immich 家庭健康/病历相册中的新增照片增量同步到 Obsidian 家庭机器人知识库。当用户要求同步 Immich 相册到 Obsidian、更新家庭健康档案或整理新拍病历/用药照片时使用。
---

# Immich → Obsidian 增量同步

把 Immich 指定相册中的新增照片，按「8 位资产 ID 前缀差量比对 → 压缩归档原图 → 多页合并写病历 → 更新总览与索引」同步到 Obsidian `家庭机器人知识库/健康档案/`。

## 环境说明（MB / macmini 共用）

- **如果是 MB（MacBook）**：从 `/Users/jw/projects/chatgpt-bot/.env` 读取 `IMMICH_URL`（`http://100.67.48.50:2283`）与 `IMMICH_API_KEY`，直连 Tailscale 内网时必须禁用环境代理（`ProxyHandler({})` / `trust_env=False`）；写入本机 iCloud Obsidian。
- **如果是 macmini**：Immich 运行在本机 `http://127.0.0.1:2283`（可从本机 `.env` 或 `~/macmini/projects/librechat/runtime/personal-data/private/service.json` 读取 `immich_key`）；直接写入本机 iCloud Obsidian 并按需触发 `127.0.0.1:18950` 重新索引。两台机器共用本份 Skill。

## 1. 读取配置与相册映射

1. **相册 ↔ 成员映射**：先读 `~/Library/Mobile Documents/iCloud~md~obsidian/Documents/家庭机器人知识库/README.md` 中的 Immich 相册映射表（如 `林素英-健康 → 林素英`、`林建伟-健康 → 林建伟`、`林恩祺-健康 → 林恩祺`、`其他人-健康`）。
2. **只读凭据位置**：从 MacBook `/Users/jw/projects/chatgpt-bot/.env` 读取 `IMMICH_URL`（`http://100.67.48.50:2283`）与 `IMMICH_API_KEY`。禁止把真实 Key 写入任何文档或打印到输出。
3. **绕过代理**：直连 `100.67.48.50` / 局域网时必须禁用环境代理（`ProxyHandler({})` 或 `httpx.Client(trust_env=False)`），避免误走本地 Clash `127.0.0.1:7897`。

## 2. 增量差量比对（不重复导入）

1. 扫描 `家庭机器人知识库/assets/` 文件名中的 8 位资产 ID 前缀（`_<8位hex>_`）。
2. 调 Immich API 获取目标相册全部资产（注意 Immich v3 分页或复用 `chatgpt-bot` 的 `tools.document_digest.album.list_assets`），筛选出 `asset["id"][:8]` 尚不在 `assets/` 中的条目。
3. 下载新增原图到临时 scratch 目录；若为 `.heic`/`.heif`/`.png`，用 `sips -s format jpeg` 转为 JPEG 以便读取识别。

## 3. 识别与防重复原则

1. 逐张查看新增图片并结合 `exifInfo.description`（Immich 用户备注）。
2. **识别同报告重复截图**：若某张新图与 Obsidian 已有报告（如同日血常规/生化截图与裁切版）内容完全一致，不重复建档。
3. **多页报告不截断**：同一天、同一就诊/同一份多页报告（第 1、2、3 页）及同次关联的药盒/预约条，按时间与页码顺序合并写入同一份 `.md` 文件。

## 4. 压缩归档与更新 Obsidian

1. **压缩附件**：用 `sips -Z 1600 -s format jpeg -s formatOptions 82` 将最终需要归档的新图写入 `家庭机器人知识库/assets/YYYY-MM-DD_<8位ID>_<简短中文名>.jpg`（长边 ≤ 1600px）。
2. **写入报告与总览**：沿用 `obsidian-note` 规范，在 `家庭机器人知识库/健康档案/<姓名>/报告/` 下新建或补充 `.md`（含 YAML frontmatter、`## 原件附件` 相对双链 `[[../../../assets/...]]`），并更新 `<姓名> - 病历总览.md` 的记录数、附件数与分类列表。
3. **刷新索引与校验**：更新 `家庭机器人知识库/README.md` 中对应成员的 `病历(N)`、文件大小（KB）与 `~Tokens`，并用脚本校验目标目录下所有 `[[...]]` 双链与附件路径 0 缺失。
