---
name: amazon-inventory-replenishment
description: 亚马逊 FBA 库存与补货诊断工具箱（脱敏开源版）。提供离线单文件交互式 HTML 看板、零第三方依赖的 Python 计算引擎、最小只读 Amazon SP-API 接口客户端、CSV 模板与完整公式/教程文档。当用户需要搭建或运行亚马逊库存补货诊断、计算安全库存/补货点/建议备货量、核对在途与发货表差额、分析库龄与预估超龄费/仓储费、或将库存数据打包成离线 HTML 看板时使用。
---

# Amazon Inventory Replenishment Skill

将亚马逊 FBA 库存、近 30 天日销、官方库存规划报告（库龄/冗余/售出率/仓储费）与可选发货表整合为统一的**补货诊断与单文件离线 HTML 看板**。

**试水版无需供应链模块。** 默认用 `demo` 或 `csv` 离线运行。`domestic_stock`（国内现货）、`domestic_breakdown`（现货明细）、`factory_pending`（工厂待交量）、`factory_due_date`（预计交期）是可选展示列，不计入有效库存位。`--dispatch` 是 `csv` 和 `sync` 的可选发货表参数。缺少这些扩展时直接以平台在途计算，照常返回诊断状态和建议量。没有批次日期时，不要把空窗期字段的默认值 0 解读为一定不会断货。

## 核心能力

- **离线单文件看板**：`demo/inventory-replenishment-demo.html` 双击即可在浏览器运行，内嵌 Chart.js v4，无任何 CDN 或后端依赖；内置「导入 CSV / 导出 CSV / 下载模板 / 恢复示例 / 使用教程 & 接口」弹窗。
- **11 种诊断状态**：`OUT_OF_STOCK`、`CRITICAL`、`PARTIAL_REORDER`、`REORDER`、`REPLENISHED_OOS`、`REPLENISHED`、`DEAD_STOCK`、`OVERSTOCK`、`HEALTHY`、`RESALE`（`AMZN.GR.*` 单独隔离）、`INACTIVE`。
- **零依赖 Python 引擎**：仅使用 Python 3.10+ 标准库，支持 `demo`（脱敏示例）、`csv`（免 API 导入）与 `sync`（只读 Amazon SP-API 自动采集）。
- **只读最小权限**：SP-API 客户端仅调用查询接口，不包含任何修改库存、定价、Listing 或创建货件的写操作。

## 目录导航

- 看板演示文件：[demo/inventory-replenishment-demo.html](demo/inventory-replenishment-demo.html)
- 补货计算引擎：[scripts/replenishment_engine.py](scripts/replenishment_engine.py)
- SP-API 只读客户端：[scripts/sp_api_client.py](scripts/sp_api_client.py)
- 单文件 HTML 打包器：[scripts/build_dashboard.py](scripts/build_dashboard.py)
- 模板文件：[templates/inventory_input.example.csv](templates/inventory_input.example.csv)、[templates/replenishment_settings.example.csv](templates/replenishment_settings.example.csv)、[templates/shipping_sku_mapping.example.csv](templates/shipping_sku_mapping.example.csv)
- 完整教程：[references/tutorial.md](references/tutorial.md)
- 四道计算题与六条对话示例：[references/examples-and-prompts.md](references/examples-and-prompts.md)
- 接口与权限清单：[references/api-endpoints.md](references/api-endpoints.md)
- 公式与判定规则：[references/formulas-and-rules.md](references/formulas-and-rules.md)
- 自检与脱敏扫描：[tests/verify_offline.py](tests/verify_offline.py)

## 常用工作流

### 1. 生成脱敏演示版 HTML

```bash
python scripts/replenishment_engine.py demo --out-dir output --html output/demo.html
```

### 2. 免 SP-API，使用本地 CSV 生成看板

先参考 `templates/inventory_input.example.csv` 准备数据，然后执行：

```bash
python scripts/replenishment_engine.py csv --input templates/inventory_input.example.csv --out-dir output --html output/replenishment_report.html
```

> 用自己的数据时，将 `--input` 换成 `data/inventory.csv`。也可直接打开 `demo/inventory-replenishment-demo.html`，点击「导入 CSV」在浏览器本地计算。真实报告只保存在本地，禁止覆盖 `demo/` 和 `docs/`。

### 3. 连接 Amazon SP-API 自动同步（只读）

1. 复制 `.env.example` 为 `.env` 并填写自有卖家应用的 LWA 凭据（严禁提交 `.env`）。
2. 先做只读连通性测试：
   ```bash
   python scripts/sp_api_client.py test --env .env
   ```
3. 执行全量采集并生成离线 HTML：
   ```bash
   python scripts/replenishment_engine.py sync \
     --marketplace US \
     --env .env \
     --settings your_settings.csv \
     --lookback-days 30 \
     --time-zone America/Los_Angeles \
     --out-dir output \
     --html output/replenishment_latest.html
   ```

## 安全与约束

- 绝不向仓库或对话输出提交 `.env`、真实 Refresh Token、真实 Client Secret、卖家 ID 或业务原始导出文件。
- 对接 `GET /sales/v1/orderMetrics` 时保留 SKU 间节流（默认 ≥ 0.55s）与按站点完整日缓存，避免触发 HTTP 429。
- `AMZN.GR.*`（Grade & Resell 二手重售）必须始终与工厂补货池隔离。
- 分享生成的 HTML 前，如使用过真实数据，请确认不要把真实报表直接公开上传至 GitHub。
