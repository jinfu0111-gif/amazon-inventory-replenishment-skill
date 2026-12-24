# 补货核心公式、在途对账与 11 种状态判定规则

## 1. 参数配置（`replenishment_settings.csv`）

通过通配行 `*` 设置全局默认参数，也可按 `seller_sku` 单独覆盖：

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `lead_time_days` ($L$) | `45` | 总补货提前期（天）= 工厂备货 + 头程运输 + FBA 接收缓冲 |
| `target_cover_days` ($T$) | `60` | 补货到货后的目标可售天数 |
| `safety_stock_days` ($S_{\text{days}}$) | `7` | 按天数兜底的安全库存天数 |
| `service_level` | `0.95` | 服务水平（对应正态分布分位数 $z$，见下表） |
| `min_order_qty` (MOQ) | `1` | 工厂最小起订量 |
| `case_pack` | `1` | 装箱整箱数（大于 0 时向上取整到整箱倍数） |
| `overstock_days` | `180` | 库存积压判定阈值（天） |
| `recent_shipment_grace_days` | `21` | 近期发货对账宽限期（天） |

服务水平对应 $z$ 值（自动匹配最近档位）：

| 服务水平 | 0.80 | 0.85 | 0.90 | 0.95 | 0.97 | 0.98 | 0.99 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| $z$ 值 | 0.842 | 1.036 | 1.282 | 1.645 | 1.881 | 2.054 | 2.326 |

## 2. 发货表与在途对账（可选）

当货刚从工厂发出、亚马逊后台还未建单或尚未计入 `inbound` 时，可将本地发货表（`ship_date,seller_sku,quantity`）传入 `--dispatch`：

1. 取近 $\max(90, L + 30)$ 天内该 SKU 的发货记录，按日期倒序排列。
2. 计算宽限期 `recent_shipment_grace_days` 内累计发货件数 `recent`。
3. 估算**总表新发未入账差额**：
   `shipped_untracked = max(0, recent - inbound)`
4. 计算**有效在途与有效库存位**：
   - `effective_inbound = inbound + shipped_untracked`
   - `effective_position = fulfillable + effective_inbound`
5. 将 `effective_inbound` 按倒序分配给最近发货批次，每批预计到港日 `ETA = ship_date + L`。
6. 若存在在途且预计断货日早于最近有效到港日 `next_eta`，计算**断档空窗期**：
   `stockout_gap_days = max(0, next_eta - anchor)`（当前可售为 0 时 `anchor = as_of`，否则 `anchor = projected_stockout_date`）。

## 3. 核心数学公式

给定近 30 天日销序列 $d_1, \dots, d_{30}$：

- 日均销量：$\mu = \frac{1}{30}\sum d_i$
- 日销总体标准差：$\sigma = \text{pstdev}(d_1, \dots, d_{30})$
- 当前可售覆盖天数：`on_hand_cover = fulfillable / μ`（$\mu = 0$ 时为空）
- 有效库存位覆盖天数：`position_cover = effective_position / μ`
- 预计断货日：`projected_stockout_date = as_of + floor(on_hand_cover)`
- 最晚补货日：`latest_reorder_date = projected_stockout_date - L`
- **安全库存**：
  `safety_stock = ceil( max( z × σ × √L , μ × safety_stock_days ) )`
- **补货点 (ROP)**：
  `reorder_point = ceil( μ × L + safety_stock )`
- **目标库存位**：
  `target_inventory = μ × (L + target_cover_days) + safety_stock`
- **建议补货量**：
  `raw = target_inventory - effective_position`
  若 `raw ≤ 0`，建议补货量为 `0`；否则：
  `recommended_order_qty = ceil( max(raw, MOQ) / case_pack ) × case_pack`

## 4. 11 种诊断状态与优先级（自上而下依次判定）

| 优先级 | 状态码 | 中文标签 | 判定条件 | 典型动作 |
| --- | --- | --- | --- | --- |
| 10 | `INACTIVE` | 无库存归档 | 可售、在途、预留、不可售、30 天销量全为 0 | 默认隐藏，留档备查 |
| 9 | `RESALE` | 二手重售 | SKU 以 `AMZN.GR.` 开头（忽略大小写） | 与工厂补货池彻底隔离 |
| 0 | `OUT_OF_STOCK` | 已断货·待补货 | $\mu > 0$，可售 ≤ 0 且无有效在途 | 立即下单或发货 |
| 4 | `REPLENISHED_OOS` | 已补货·待入库 | $\mu > 0$，可售 ≤ 0，有在途且 `recommended == 0` | 无需再补，盯接收上架 |
| 2 | `PARTIAL_REORDER` | 部分已补·需追补 | $\mu > 0$，有在途，`recommended > 0`，且（`on_hand_cover ≤ L` 或 `position ≤ ROP`） | 追补差额并关注空窗期 |
| 1 | `CRITICAL` | 紧急补货 | $\mu > 0$，可售 > 0，`on_hand_cover ≤ L` 且无有效在途 | 立即下单并评估加急头程 |
| 3 | `REORDER` | 需要补货 | $\mu > 0$，`position ≤ ROP` | 按建议量安排常规备货 |
| 5 | `REPLENISHED` | 已补货·在途充足 | $\mu > 0$，有在途，`on_hand_cover ≤ L` 且 `recommended == 0` | 暂无需新下单，盯到港 |
| 6 | `DEAD_STOCK` | 滞销清仓 | $\mu == 0$ 且 `position > 0` | 排查状态/价格/广告，制定清仓移除计划 |
| 7 | `OVERSTOCK` | 库存积压 | $\mu > 0$ 且 `position_cover ≥ overstock_days` | 暂停补货，分阶段消化库存 |
| 8 | `HEALTHY` | 库存健康 | 其他情况 | 维持当前节奏，持续监控 |

> 注：前端状态分组中，「需要补货」聚合前 4 项紧急状态（`OUT_OF_STOCK`、`CRITICAL`、`PARTIAL_REORDER`、`REORDER`）；「已补货在途」聚合 `REPLENISHED_OOS` 与 `REPLENISHED`。

## 5. 单件满月基础仓储费估算（美国站参考）

基于 `GET_FBA_INVENTORY_PLANNING_DATA` 的 `item-volume`（若单位为立方米自动乘 `35.3146667` 换算为 ft³）与 `storage-type`：

- **标准件（Standard）**：淡季（1–9 月）`$0.78 / ft³ / 月`，旺季（10–12 月）`$2.40 / ft³ / 月`
- **大件（Oversize）**：淡季（1–9 月）`$0.56 / ft³ / 月`，旺季（10–12 月）`$1.40 / ft³ / 月`

该估算**不含**仓储利用率附加费（Storage Utilization Surcharge）、低量库存费及超龄附加费（AIS）；超龄附加费直接展示报告原值 `estimated-ais-*` 求和。

## 6. 看板预测曲线与对比指标口径

- **可售库存预测折线图**：每天汇总所有当前筛选正品 SKU 的 `max(0, fulfillable - i × avg_daily_sales)`，对比安全库存合计虚线（不计入在途到货，用于直观观察无新到货时的耗尽速度）。
- **对比弹窗（官方 vs 本地）**：
  - 官方：建议发货、预估冗余、90 天售出率（直接读取规划报告字段）
  - 本地：当前零可售 SKU 占比、库龄 > 60 天占比（需完整分段）、本地 30 天库存周转率（`30天销量 ÷ 30天日均可售均值`，缺任意一天快照则不强行补 0）
