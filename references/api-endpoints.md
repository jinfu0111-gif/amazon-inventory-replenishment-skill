# Amazon SP-API 接口清单与字段映射

本模块采用**最小只读权限原则**，不调用任何写入、修改价格、修改库存或创建货件接口。所有请求均通过标准 HTTPS + LWA OAuth2 访问令牌（`x-amz-access-token`）完成。

## 1. 区域端点与常用站点 ID

| 区域代码 (`SP_API_REGION`) | API Host | 常用站点 | `marketplaceId` | 推荐统计时区 (`--time-zone`) |
| --- | --- | --- | --- | --- |
| `NA` | `https://sellingpartnerapi-na.amazon.com` | 美国 US | `ATVPDKIKX0DER` | `America/Los_Angeles` |
| `NA` | `https://sellingpartnerapi-na.amazon.com` | 加拿大 CA | `A2EUQ1WTGCTBG2` | `America/Toronto` |
| `NA` | `https://sellingpartnerapi-na.amazon.com` | 墨西哥 MX | `A1AM78C64UM0Y8` | `America/Mexico_City` |
| `EU` | `https://sellingpartnerapi-eu.amazon.com` | 英国 UK | `A1F83G8C2ARO7P` | `Europe/London` |
| `EU` | `https://sellingpartnerapi-eu.amazon.com` | 德国 DE | `A1PA6795UKMFR9` | `Europe/Berlin` |
| `EU` | `https://sellingpartnerapi-eu.amazon.com` | 法国 FR | `A13V1IB3VIYZZH` | `Europe/Paris` |
| `FE` | `https://sellingpartnerapi-fe.amazon.com` | 日本 JP | `A1VC38T7YXB528` | `Asia/Tokyo` |
| `FE` | `https://sellingpartnerapi-fe.amazon.com` | 澳洲 AU | `A39IBJ37TRP1C6` | `Australia/Sydney` |

## 2. 接口总览

| 序号 | 用途 | 必要性 | 方法与路径 | SP-API 权限角色 |
| --- | --- | --- | --- | --- |
| 1 | 换取 LWA Access Token | 必选 | `POST https://api.amazon.com/auth/o2/token` | LWA 应用基础授权 |
| 2 | 连通性与站点核验 | 可选 | `GET /sellers/v1/marketplaceParticipations` | 基础卖家信息 |
| 3 | FBA 实时库存汇总 | 必选 | `GET /fba/inventory/v1/summaries` | Amazon Fulfillment / Inventory |
| 4 | 按 SKU 拉取近 30 天日销 | 必选 | `GET /sales/v1/orderMetrics` | Finance / Sales / Order Tracking |
| 5 | 官方库龄/冗余/仓储费报告 | 强烈推荐 | `GET/POST /reports/2021-06-30/reports` + `GET /reports/2021-06-30/documents/{id}` | Inventory / Reports |
| 6 | 单个货件装箱收货核对 | 可选 | `GET /fba/inbound/v0/shipments/{shipmentId}/items` | Amazon Fulfillment |

## 3. 各接口请求与字段提取细节

### 3.1 换取 Access Token (LWA)

- **请求**：`POST https://api.amazon.com/auth/o2/token`
- **Content-Type**：`application/x-www-form-urlencoded`
- **表单参数**：
  - `grant_type=refresh_token`
  - `refresh_token=<SP_API_<REGION>_REFRESH_TOKEN>`
  - `client_id=<SP_API_CLIENT_ID>`
  - `client_secret=<SP_API_CLIENT_SECRET>`
- **响应提取**：`access_token`（后续放入请求头 `x-amz-access-token`）。

### 3.2 FBA 实时库存汇总

- **请求**：`GET /fba/inventory/v1/summaries`
- **查询参数**：
  - `details=true`（**必传**，否则没有 `inventoryDetails` 细分字段）
  - `granularityType=Marketplace`
  - `granularityId=<marketplaceId>`
  - `marketplaceIds=<marketplaceId>`
  - `nextToken=<pagination.nextToken>`（循环拉取直到无 `nextToken`）
- **提取字段**（`payload.inventorySummaries[]`）：
  - `sellerSku` → `seller_sku`
  - `asin` → `asin`
  - `fnSku` → `fn_sku`
  - `productName` → `product_name`
  - `inventoryDetails.fulfillableQuantity` → 可售库存 `fulfillable`
  - `inventoryDetails.reservedQuantity.totalReservedQuantity` → 预留库存 `reserved`
  - `inventoryDetails.inboundWorkingQuantity` → 计划中在途
  - `inventoryDetails.inboundShippedQuantity` → 已发货在途
  - `inventoryDetails.inboundReceivingQuantity` → 接收中在途
  - `inventoryDetails.unfulfillableQuantity.totalUnfulfillableQuantity` → 不可售库存
- **衍生汇总**：
  - `inbound = inboundWorking + inboundShipped + inboundReceiving`
  - `total = fulfillable + inbound + reserved`（看板“总库存”展示口径）
  - `inventory_position = fulfillable + inbound`（补货计算口径，不含预留/不可售）

### 3.3 近 30 天按日销量

- **请求**：`GET /sales/v1/orderMetrics`
- **查询参数**：
  - `marketplaceIds=<marketplaceId>`
  - `interval=<startISO>--<endISO>`（取最近 30 个**完整站点自然日**，不含当天进行中的时段）
  - `granularity=Day`
  - `granularityTimeZone=<timeZone>`（如 `America/Los_Angeles`）
  - `buyerType=All`
  - `sku=<sellerSku>`
- **提取字段**（`payload[]`）：
  - `interval`（拆取 `--` 左侧日期作为 `YYYY-MM-DD`）
  - `unitCount`（该日售出件数，缺日补 `0`）
- **缓存与限流**：
  - 跳过 `AMZN.GR.*` 二手重售 SKU（不参与工厂补货）。
  - 单 SKU 串行间隔建议 **≥ 0.55s**，并将结果按 `<marketplaceId>_<asOf>_<lookback>.json` 缓存到本地，当天二次刷新库存时无需重拉全部日销。

### 3.4 FBA 库存规划报告（库龄 / 冗余 / 售出率 / 仓储费）

- **报表类型**：`GET_FBA_INVENTORY_PLANNING_DATA`（TSV 制表符分隔，下载链接通常带 `GZIP` 压缩）
- **推荐流程**：
  1. 先查 `GET /reports/2021-06-30/reports?reportTypes=GET_FBA_INVENTORY_PLANNING_DATA&processingStatuses=DONE&pageSize=3`，若 6 小时内已有 `DONE` 报告则直接复用 `reportDocumentId`，节省配额。
  2. 否则 `POST /reports/2021-06-30/reports`，Body：`{"reportType": "GET_FBA_INVENTORY_PLANNING_DATA", "marketplaceIds": ["<id>"]}`。
  3. 每 5 秒轮询 `GET /reports/2021-06-30/reports/{reportId}`，直到 `processingStatus == "DONE"`（遇 `CANCELLED` / `FATAL` 终止并回退本地缓存）。
  4. 调用 `GET /reports/2021-06-30/documents/{reportDocumentId}` 获取预签名 `url` 与 `compressionAlgorithm`，下载后按需 `gzip.decompress`。
- **解析的 TSV 列**：

| 原始 TSV 列名 | 含义 / 映射用途 |
| --- | --- |
| `sku` / `fnsku` / `asin` / `condition` | 匹配键（优先按 SKU，其次 FNSKU） |
| `snapshot-date` / `Inventory age snapshot date` | 报告日期与库龄快照日期 |
| `inv-age-0-to-90-days` | 0–90 天库龄件数 |
| `inv-age-0-to-30-days`, `inv-age-31-to-60-days`, `inv-age-61-to-90-days` | 细分子段（校验三者之和等于 0–90 后提取 `age_61_90`，用于“>60 天占比”） |
| `inv-age-91-to-180-days` | 91–180 天库龄件数 |
| `inv-age-181-to-270-days` | 181–270 天库龄件数 |
| `inv-age-271-to-365-days` | 271–365 天库龄件数 |
| `inv-age-366-to-455-days` + `inv-age-456-plus-days`（兼容旧列 `inv-age-365-plus-days`） | 365+ 天库龄件数 |
| 所有以 `estimated-ais-` 开头的列 | 求和得到预估超龄附加费 `estimated_ais_usd` |
| `estimated-storage-cost-next-month` | 下月预估总仓储费 |
| `estimated-excess-quantity` | 官方预估冗余件数 |
| `fba-inventory-level-health-status` | 官方健康评级（`Healthy` / `Low stock` / `Out of stock` / `Excess`） |
| `sell-through` | 官方 90 天售出率 |
| `Recommended ship-in quantity` / `Recommended ship-in date` | 官方建议发货量与建议发货日期 |
| `units-shipped-t90` | 近 90 天已发货件数 |
| `item-volume` / `volume-unit-measurement` / `storage-type` | 单件体积（自动转换 `m³`→`ft³`）与尺寸类型，用于估算单件淡/旺季月基础仓储费 |

### 3.5 可选：入库货件明细核对

- **请求**：`GET /fba/inbound/v0/shipments/{shipmentId}/items`（支持 `NextToken` 分页）
- **返回字段**（`payload.ItemData[]`）：`SellerSKU`、`FulfillmentNetworkSKU`、`QuantityShipped`、`QuantityReceived`、`QuantityInCase`。

## 4. 退避重试与错误处理

- 对 `HTTP 429`、`500`、`502`、`503`、`504` 与临时网络错误执行**指数退避**（`1s → 2s → 4s → ... → 30s`，最多 10 次），且尊重响应头 `Retry-After`。
- 异常信息中**严禁**打印 `client_secret`、`refresh_token`、`access_token` 或完整错误响应体（参考 `scripts/sp_api_client.py` 的 `AmazonRequestError` 实现）。
- 报告采集失败时优雅回退到最近一次有效本地快照，不阻断主库存诊断输出。

## 5. 没有 SP-API 权限时的替代数据源

你也可以从以下任意渠道导出数据，按 [templates/inventory_input.example.csv](../templates/inventory_input.example.csv) 的列名整理后直接运行 `csv` 模式或在浏览器中点击「导入 CSV」：

- **卖家后台 Seller Central**：管理所有库存报表 + 业务报告（按子 ASIN 30 天销量）+ FBA 库存规划报告
- **领星 / 积加 / 赛狐 / 易仓等 ERP**：导出 FBA 库存明细、近 30 天销量与在途数量
