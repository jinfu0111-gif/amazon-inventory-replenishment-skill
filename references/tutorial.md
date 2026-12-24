# 从零上手教程

**试水版无需供应链模块。** 只看示例或手动导入选路径 A，批量计算、复跑历史日期或发货对账选路径 B。只有路径 C 需要 Amazon 卖家 API（SP-API）凭据。先看[四道手算题与六条 AI 提问](examples-and-prompts.md)也能了解各项结果的含义。

## 路径 A：零代码纯浏览器体验（适合发给朋友）

1. 下载并双击[单文件演示页](../demo/inventory-replenishment-demo.html)。若仓库已启用 Pages，也可从站点首页体验相同的[预览文件](../docs/index.html)。
2. 先浏览脱敏示例：
   - 点击 KPI 卡中的 **「本地急需补货」** 可一键高亮并筛选紧急 SKU。
   - 点击中间三条指标卡（如 **「清库存 · 预估冗余」**），在弹窗中切换 **「亚马逊官方口径 / 本地测算口径」**，再点击任意 SKU 即可直接跳转定位并展开。
   - 点击 **「完整横表 / 精简卡片表」** 切换视图；在精简模式下点击任意行可展开「库龄仓储 / 断货与在途 / 本地建议」三联卡。
   - 点击任意 SKU 名称可直接复制到剪贴板。
3. 换成自己的数据：
   - 点击右上角 **「下载模板」**，得到 `inventory_import_template.csv`。
   - 用 Excel 或 WPS 打开，填入你的 SKU、可售、在途、预留、近 30 天销量及可选库龄字段，保存为 **UTF-8 CSV**。
   - 回到浏览器点击 **「导入 CSV」**，看板将在本地浏览器瞬间重算（文件不离开你的电脑）。
   - 需要随时存档或发给同事，点击 **「导出 CSV」** 即可导出当前筛选结果。

## 路径 B：Python 本地脚本 + CSV（适合定期出离线报告）

要求：Python 3.10+（无任何第三方包依赖）。

```bash
# 1) 测试演示数据生成
python scripts/replenishment_engine.py demo --out-dir output --html output/demo.html

# 2) 使用仓库自带的 CSV，不需要配置文件或发货表
python scripts/replenishment_engine.py csv --input templates/inventory_input.example.csv --out-dir output --html output/replenishment_report.html
```

打开 `output/replenishment_report.html` 查看结果。换用自己的数据时，新建 `data` 文件夹，将库存表存为 `data/inventory.csv`，替换命令中的 `--input` 文件名。最简 UTF-8 CSV 可按下面填写。

```csv
seller_sku,fulfillable,inbound_working,inbound_shipped,inbound_receiving,sales_30d
EX-02,40,0,40,0,120
```

每行一个商品编号，依次填写可售、处理中在途、已发运在途、接收中在途和近 30 天销量。三段在途分别填写，避免重复计入。没有逐日销量时，默认日均销量为总销量除以 30，日销标准差默认为 0。若提供 `daily_sales_30d`，请用双引号包住逗号分隔的 30 个日销量，程序会优先从中计算销量和波动。

可按[参数模板](../templates/replenishment_settings.example.csv)准备 `--settings data/settings.csv`。库存表内填写的参数优先于设置文件，设置文件按商品编号或 `*` 默认行读取。具体公式见[计算规则](formulas-and-rules.md)。

### 可选扩展与发货对账

| 可选项 | 用途 | 省略时 |
| --- | --- | --- |
| `domestic_stock` | 国内现货件数 | 默认 0 |
| `domestic_breakdown` | 现货分布说明 | 留空 |
| `factory_pending` | 工厂待交件数 | 默认 0 |
| `factory_due_date` | 预计交期 | 留空 |
| `--dispatch` | 给 Python 的 `csv` 或 `sync` 命令附加发货记录 | 直接采用平台在途 |

前四列仅供展示，均不抵扣建议量。五项全部省略也可正常运行。默认值不代表实际盘点结果。需要对账时，才将下列 UTF-8 CSV 保存为 `data/dispatch.csv`。

```csv
ship_date,seller_sku,quantity
2026-11-26,EX-02,100
```

配合上面的最简库存表，在 `csv` 命令后加 `--dispatch data/dispatch.csv --as-of 2026-12-01`。引擎按相同的 `seller_sku` 对账。默认宽限期为 21 天，已发 100 件中平台已记 40 件，只补计 60 件。到货日期取决于提前期。要复现第二题的全部结果，请使用[题中给出的参数和数据](examples-and-prompts.md#复跑四题)。

## 路径 C：对接 Amazon SP-API 自动采集（适合日常巡检）

### 第 1 步：准备只读 SP-API 凭据

1. 在 Amazon Seller Central 的 **Develop Apps / 应用与服务** 中创建私有应用（或使用已有应用）。
2. 勾选最小只读角色：`Inventory and Order Tracking`、`Product Listing`（可选）、`Finance and Accounting`（含 Sales 指标）、`Amazon Fulfillment` 与 `Reports`。
3. 完成自授权，记录 `Client ID`、`Client Secret` 以及目标区域 `Refresh Token`。

### 第 2 步：配置 `.env`

```bash
cp .env.example .env
```

编辑 `.env`（**千万不要提交到 Git**）：

```dotenv
SP_API_CLIENT_ID=你的ClientID
SP_API_CLIENT_SECRET=你的ClientSecret
SP_API_REGION=NA
SP_API_MARKETPLACE_ID=ATVPDKIKX0DER
SP_API_NA_REFRESH_TOKEN=你的RefreshToken
```

### 第 3 步：验证连通性并运行同步

```bash
# 验证鉴权与站点列表
python scripts/sp_api_client.py test --env .env

# 建议首次加 --max-skus 5 验证接口与字段
python scripts/replenishment_engine.py sync \
  --marketplace US \
  --env .env \
  --max-skus 5 \
  --out-dir output \
  --html output/test.html

# 正式全量运行（输出 CSV + JSON + 单文件离线 HTML）
python scripts/replenishment_engine.py sync \
  --marketplace US \
  --env .env \
  --lookback-days 30 \
  --time-zone America/Los_Angeles \
  --out-dir output \
  --html output/replenishment_latest.html
```

### 常见问题排查

| 现象 | 原因 | 解决方案 |
| --- | --- | --- |
| `Amazon HTTP 401` / `invalid_grant` | Refresh Token 过期或区域不匹配 | 检查 `SP_API_REGION`（NA/EU/FE）与 Token 是否对应 |
| `Amazon HTTP 403` | 应用缺少接口角色或未完成重新授权 | 在开发者后台补勾权限后重新生成 Refresh Token |
| `Amazon HTTP 429` | 触发限流 | 程序已内置退避重试；尽量复用当天销量缓存，避免短时间反复全量跑 |
| 库龄列显示 `—` | 首次报告超时或无库龄数据 | 加 `--refresh-age` 重试；若无报告权限也可忽略，不影响主补货计算 |
| Excel 打开 CSV 中文乱码 | 编码未带 BOM | 本脚本导出已默认使用 `utf-8-sig`（带 BOM）；手动编辑保存时请选择 UTF-8 |

## 上传 GitHub 前的检查清单

1. 仓库已提供 `docs/index.html`。只有演示数据或前端更新时，才需要在仓库根目录运行下面两条命令。始终使用 `demo` 模式，避免将真实报表发布到 Pages。

   ```bash
   python scripts/replenishment_engine.py demo --as-of 2026-12-24 --out-dir output --html demo/inventory-replenishment-demo.html
   python -c "from shutil import copyfile; copyfile('demo/inventory-replenishment-demo.html', 'docs/index.html')"
   ```

2. 安装好 Python 3.10+ 与 Node.js 后，运行 `python tests/verify_offline.py`，确认结果为 `ALL CHECKS PASSED.`。
3. 用 `git status --short --untracked-files=all` 确认没有 `.env`、`data/`、`output/` 或真实报表。暂存后再用 `git diff --cached --name-only` 核对一次。
4. 首次推送后进入仓库 **Settings → Pages → Build and deployment**，选择 **Deploy from a branch**，指定 `main` 和 `/docs` 后保存。部署成功后打开 Pages 显示的站点地址，核对示例标识和筛选功能。公开预览只放虚构数据。
