---
name: opsvrp-map-routing
description: 计算两坐标或点集之间的真实路网距离、行驶时间、N×N 矩阵、高德导航真值、GCJ-02/WGS-84 坐标纠偏及离线 OD 缓存导出。当任务涉及门店/点位距离矩阵、路线耗时核验、高德/OSRM 算路或地理坐标转换时使用。严禁重复手写高德 API 请求或自建临时缓存，直接复用本机常驻的 mcp-map-routing SDK 与离线库。
---

# 地图距离与时间服务（opsvrp-map-routing）

复用独立部署的 **`mcp-map-routing`**（`/Users/jw/macmini/projects/_infra/mcp-map-routing/`），统一提供**离线优先、零重复计费**的距离与时间计算能力。

## 环境说明（MB / macmini 共用）

- **如果是 MB（MacBook）**：本机没有 `/Users/jw/macmini/projects/_infra/mcp-map-routing/`，需通过 `ssh macmini` 在对端运行 SDK；跨机器传输入输出文件时只复制任务所需文件。
- **如果是 macmini**：直接调用本机常驻 `/Users/jw/macmini/projects/_infra/mcp-map-routing/`（`.venv/bin/python`、离线缓存库与 `127.0.0.1:5000` OSRM 容器）。两台机器共用本份 Skill。

## 何时用 SDK vs 何时用 MCP
- **本地开发 / 批跑大矩阵（首选）**：直接用 Python SDK（数据走本地文件，不把几万个矩阵数字塞进上下文）；
- **对外三方接入 / 无终端环境**：调用同名 MCP Server（`mcp-map-routing`），对外隐藏本地路径与高德 Key。

## 关键路径（Mac mini 常驻）
- 包目录：`/Users/jw/macmini/projects/_infra/mcp-map-routing/`
- 虚拟环境：`/Users/jw/macmini/projects/_infra/mcp-map-routing/.venv/bin/python`
- 离线缓存库（含 179 万+ 条历史高德 OD）：`/Users/jw/macmini/projects/_infra/mcp-map-routing/var/map_offline/cache.sqlite`
- 高德密钥配置：`/Users/jw/macmini/projects/.env`（通过环境变量 `AMAP_ENV_FILE` 读取，**严禁打印或写入日志/报告**）
- 本地 OSRM 容器：常驻 Docker（`127.0.0.1:5000`），全量 $115 \times 115$ 矩阵耗时 ~100ms、零费用。

## 选型原则
1. **求解阶段需要 $N \times N$ 全矩阵**：优先用 `provider="osrm"`（免费、毫秒级，自动处理 `GCJ-02 → WGS-84` 转换；配送货车口径默认 `duration_scale=1.25`）。
2. **结果展示 / 最终线路核验**：仅提取最终线路的实际行驶边（约 $N+K$ 条），调用 `provider="amap"`（自动查 SQLite 缓存，未命中按终点聚合走 `/v3/distance` N→1 批量，最多 100:1，并自带多 Key 轮换与死码剔除）。
3. **透明兜底**：遇到断路或配额耗尽自动回退 `haversine × road_factor` 并在 `source` / `source_mask` 中标为 `fallback`，绝不静默伪造真值。

## 标准 Python SDK 调用范例

```python
import os, sys
sys.path.insert(0, "/Users/jw/macmini/projects/_infra/mcp-map-routing/src")
os.environ.setdefault("AMAP_ENV_FILE", "/Users/jw/macmini/projects/.env")

from map_routing import Coordinate, MapRoutingService, SQLiteStore
from map_routing.types import OdPair

store = SQLiteStore("/Users/jw/macmini/projects/_infra/mcp-map-routing/var/map_offline/cache.sqlite")
svc = MapRoutingService(store)

# 1) N×N 免费 OSRM 路网距离(米)与时间(秒)矩阵
points = [Coordinate(lat=39.2431, lon=117.3254, crs="GCJ02"), ...]
mat = svc.compute_matrix(points, provider="osrm", duration_scale=1.25)
# mat.distance_m[i][j] (米), mat.duration_s[i][j] (秒), mat.source_mask[i][j]

# 2) 按需查指定 OD 对的真实高德距离(米)与时间(秒)（自动 N→1 批量 + 落缓存）
pairs = [OdPair(orig=points[0], dest=points[1])]
ods = svc.query_od_pairs(pairs, provider="amap", duration_scale=1.0)
# ods.items[k].distance_m, ods.items[k].duration_s, ods.items[k].source
store.close()
```

## 硬约束提醒
- **统一单位**：距离一律为**米（`m`）**，时间一律为**秒（`s`）**；
- **有向缓存注意**：若需严格区分去程 `A→B` 与回程 `B→A`（例如单行道/高架），避免依赖反向回退；
- **零密钥泄露**：任何日志、验收文档、导出 JSON 中严禁包含高德 Key 明文。
