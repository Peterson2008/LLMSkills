---
name: opsvrp-vrp-viz
description: 生成 solver 无关的 VRP 排线对比交互地图、逐车装载与双源工时明细表、离线 ZIP 包及浏览器健康检查。当任务需要可视化展示排线结果、并排对比两个方案、在地图上勾选核查线路分组或发布 8447 预览页时使用。严禁手写 Leaflet HTML 或重写 report.py，直接将数据转成标准 PlanComparisonPayload 后调用 mcp-vrp-viz。
---

# VRP 排线可视化服务（opsvrp-vrp-viz · v0.1.0）

复用独立部署的 **`mcp-vrp-viz`**（`/Users/jw/macmini/projects/mcp-vrp-viz/`），把任意排线结果（无论来自何种算法、Excel 或线上系统）一键渲染为统一标准的交互式对比页面。

以下服务路径位于 Mac mini。若本机没有 `/Users/jw/macmini/projects/mcp-vrp-viz/`，通过 `ssh macmini` 在该机运行 SDK。跨机器传输入输出文件时只复制任务所需文件。

## 关键路径（Mac mini 常驻）
- 包目录：`/Users/jw/macmini/projects/mcp-vrp-viz/`
- 虚拟环境：`/Users/jw/macmini/projects/mcp-vrp-viz/.venv/bin/python`
- 在线预览发布目录（对应 `https://macmini.taila25b1e.ts.net:8447/<slug>/`）：`/Users/jw/macmini/projects/OpsVRP/var/viz/cost_v1_tianjin_7days/`
- 现成参考适配脚本：
  - `scripts/convert_v3.py`（业务结果 → 标准 `PlanComparisonPayload`）
  - `scripts/enrich_tianjin.py`（联动 `opsvrp-map-routing` 补齐 OSRM 货车 + 高德小汽车双源 `Open (Close)` 指标）
  - `scripts/publish_tianjin.py`（渲染 + 发布 + 离线 ZIP + Playwright 健康检查）

## 复用 3 步固定套路（任何新场景通用）
1. **写轻量转换**：把新场景数据转成标准 `PlanComparisonPayload` JSON（仓库 + 门店 + 任意 2 个对比方案，**不强制 `system` 键**）；
2. **可选补齐双源路网指标**：如需展示真实路网距离与工时，调用 `opsvrp-map-routing`（见 `opsvrp-map-routing` skill）为每条线填入 `osrm_truck`（开源货车）和 `amap_car`（高德小汽车）的 `open_km / close_km / open_min / close_min`（时间 = 行驶时间 + `门店数 × 单店服务时间`）；未提供的源留空即可，页面自动显示 `—`；
3. **一行渲染与验收**：调用 `vrp_viz.service.render_plan_report` → `package_report_zip` → `check_report_health`。

## 标准 Python SDK 调用范例

```python
import sys
sys.path.insert(0, "/Users/jw/macmini/projects/mcp-vrp-viz/src")

from vrp_viz.service import render_plan_report, package_report_zip
from vrp_viz.health import check_report_health

out = render_plan_report(
    payload_path="path/to/payload.json",
    slug="my-scene-demo",
    base_map="amap",
)
zip_info = package_report_zip(slug="my-scene-demo")
health = check_report_health(slug="my-scene-demo")
print(out["preview_url"], health["ok"])
```

## 已定版的界面与交互规范（v0.1.0，勿随意破坏）
- **保持纯粹**：传什么展示什么，顶部只留简洁纯文本总览（车辆数、总里程、平均综合利用率），**不要加长段算法口径免责声明**；
- **地图清爽不连线**：默认不画 TSP 连线，仅按线路着色渲染紧凑圆点 Marker（`18~20px`、`10px` 字体），虚拟长途线极简编号 `V1, V2...`，普通线 `1, 2...`；
- **双维度默认排序**：逐车表先按 **是否带 `V`（虚拟线置顶）**，再在各自组内按 **总工作时间（Close-End）降序**；
- **核心列**：综合利用率 `max(重量%, 体积%, 门店数%)` + 4 列双源紧凑括号指标 `Open (Close)`（保留 1 位小数）；
- **勾选与底图**：保留逐车多选勾选框（checkbox + 全选 / 清空）与点击高亮；国内默认「高德标准 / 高德极简」双底图切换（OSM 瓦片作可选配置）。
