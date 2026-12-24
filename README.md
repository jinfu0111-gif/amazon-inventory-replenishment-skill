# Amazon Inventory Replenishment Dashboard & Skill

**开源试水版 · 无需供应链模块。** 用亚马逊物流（FBA）库存和近 30 天销量，判断何时可能断货、建议补多少、哪些商品需要清仓复核。打开单文件看板即可离线试算，使用 CSV 无需卖家 API（SP-API）或任何凭据。

[离线演示](demo/inventory-replenishment-demo.html) · [GitHub Pages 入口文件](docs/index.html) · [四道手算题与六条 AI 提问](references/examples-and-prompts.md) · [使用教程](references/tutorial.md)

**在线预览**　发布者在 GitHub Pages 选择 `main` 分支的 `/docs` 后，站点首页即为 `docs/index.html`。仓库内链接指向文件，实际在线地址以 Pages 部署结果为准。两份 HTML 字节一致，下载任一份都能离线打开。

**可选扩展**　`domestic_stock`（国内现货）、`domestic_breakdown`（现货明细）、`factory_pending`（工厂待交量）、`factory_due_date`（预计交期）仅供展示。`--dispatch` 是 Python 的可选发货表参数，用来补计未入账差额并估算到货日期。五项全部省略仍可正常计算安全库存、补货点、建议量和诊断状态。

> 声明：仓库内所有 SKU、ASIN、FNSKU、商品名、仓库名与销量曲线均为**100% 虚构脱敏示例数据**，不包含任何真实店铺信息或密钥。

## 功能亮点

- **双击即开的离线 HTML 看板**（内嵌 Chart.js v4，MIT 许可，无外部 CDN）
  - 4 张核心 KPI 卡：可售/在途、本地急需补货（可点击筛选）、FBA 缺货预警/建议发货、预估冗余/90 天最低售出率
  - 3 项指标对比条：点击弹出原生对话框，一键切换 **「亚马逊官方口径」 vs 「本地测算口径」**，并支持点击 SKU 直接定位展开
  - 2 张交互式图表：**可售库存预测折线图**（14 / 30 / 60 天 + 安全库存线）与 **FBA 库存健康分布环形图**
  - 双视图切换：**精简卡片表**（点击行展开「库龄仓储 / 断货与在途 / 本地建议」三联卡）↔ **完整横表**（固定左侧 SKU 与右侧建议备货列）
  - 全维度筛选与高亮导航：品类、型号、关键词搜索、11 种诊断状态、补货建议、库存特征、库龄风险、只看异常、二手重售隔离、全零归档、16 个排序字段 + 升降序
  - 纯浏览器端 **导入 CSV / 导出 CSV / 下载模板 / 恢复示例**（文件仅在本地浏览器解析，不会上传任何服务器）
  - 内置 **「使用教程 & 接口」** 弹窗，把单文件 HTML 单独发给朋友也不缺说明
- **零依赖 Python 引擎（仅标准库）**：`demo`、`csv`、`sync`（只读 Amazon SP-API）三种模式
- **完整文档体系**：SP-API 接口与限流说明、补货数学公式与 11 种状态判定表、新手零代码到自动化上手教程

## 30 秒体验

### 方式一：直接打开演示版 HTML（推荐发给朋友）

下载或克隆仓库后，直接双击打开：

```text
demo/inventory-replenishment-demo.html
```

无需安装 Python、Node.js 或任何依赖。

### 方式二：用 Python 本地重新生成 / 接入自己的 CSV

要求：Python 3.10+（**无需 `pip install` 任何第三方包**）。

```bash
# 重新构建脱敏演示版
python scripts/replenishment_engine.py demo --out-dir output --html output/demo.html

# 使用自己的 CSV 生成离线看板
python scripts/replenishment_engine.py csv --input templates/inventory_input.example.csv --out-dir output --html output/my_report.html
```

### 方式三：对接 Amazon SP-API 自动采集（只读）

```bash
cp .env.example .env
# 编辑 .env，填入你自己的 LWA Client ID / Secret / Refresh Token / Marketplace ID

# 测试只读连通性
python scripts/sp_api_client.py test --env .env

# 拉取实时库存、近 30 天日销、官方库存规划报告（库龄/冗余/仓储费）并生成 HTML
python scripts/replenishment_engine.py sync \
  --marketplace US \
  --env .env \
  --settings templates/replenishment_settings.example.csv \
  --out-dir output \
  --html output/replenishment_latest.html
```

详细步骤见：
- [使用教程（从零上手）](references/tutorial.md)
- [SP-API 接口清单、字段映射与限流规范](references/api-endpoints.md)
- [补货公式、在途对账与 11 种状态判定规则](references/formulas-and-rules.md)

## 目录结构

```text
amazon-inventory-replenishment-skill/
├── SKILL.md                              # AI Agent Skill 入口说明
├── README.md                             # 项目说明
├── LICENSE                               # MIT 许可（含 Chart.js 声明）
├── .gitignore                            # 默认忽略 .env / data / output 等敏感文件
├── .env.example                          # 脱敏 SP-API 配置模板
├── demo/
│   └── inventory-replenishment-demo.html # 单文件离线演示看板（直接分享这个即可）
├── docs/
│   └── index.html                        # GitHub Pages 首页，与演示看板一致
├── assets/
│   ├── chart.umd.min.js                  # Chart.js v4.6.3 (MIT)
│   ├── stock-visuals.js                  # 折线图与环形图封装
│   ├── inventory-board.css               # 响应式看板与双视图表格样式
│   └── inventory-board.js                # 交互逻辑与纯浏览器 CSV 导入/导出重算
├── scripts/
│   ├── replenishment_engine.py           # 零依赖核心计算引擎 (demo/csv/sync)
│   ├── sp_api_client.py                  # 零依赖最小只读 SP-API 客户端
│   └── build_dashboard.py                # 单文件离线 HTML 打包器
├── templates/
│   ├── inventory_input.example.csv       # 本地 CSV 导入模板
│   ├── replenishment_settings.example.csv# 补货参数（头程/安全库存/MOQ/装箱）模板
│   └── shipping_sku_mapping.example.csv  # 发货表代码映射模板（可选）
├── references/
│   ├── tutorial.md                       # 完整使用教程
│   ├── examples-and-prompts.md           # 四道计算题、可复跑输入和 AI 提问
│   ├── api-endpoints.md                  # 接口与字段清单
│   └── formulas-and-rules.md             # 算法公式与状态规则
└── tests/
    └── verify_offline.py                 # 公式单测 + 脱敏扫描 + 无外链校验
```

## 自检与脱敏扫描

在仓库根目录使用 Python 3.10+ 和 Node.js 运行自检。Node.js 仅用于检查 JavaScript 语法，打开页面和运行补货引擎都不需要它。

```bash
python tests/verify_offline.py
```

自检覆盖 11 种状态、四道示例题、JavaScript 语法、两份 HTML 的字节一致性与离线性，以及已知敏感模式。发布前仍需人工核对待提交文件，详见[发布清单](references/tutorial.md#上传-github-前的检查清单)。

## GitHub 仓库信息建议

- **仓库名**　`amazon-inventory-replenishment-skill`
- **Description**　Offline Amazon FBA replenishment dashboard and AI skill with CSV import, stockout alerts, and optional read-only SP-API sync.
- **Topics**　`amazon-fba` `sp-api` `inventory-management` `replenishment` `offline-html` `ai-skill`

## 作为 AI Skill 安装

将整个文件夹复制到你的 Agent 技能目录并重命名为 `amazon-inventory-replenishment` 即可：

- **Codex / 通用规范**：`~/.agents/skills/amazon-inventory-replenishment/`
- **Claude Code**：`~/.claude/skills/amazon-inventory-replenishment/`

## 安全提醒

- **切勿将 `.env`、真实 Refresh Token、真实卖家数据或含有真实 SKU/ASINS 的 `output/` 提交到公开 GitHub 仓库。**
- 建议使用单独的只读 SP-API 应用角色（Inventory and Order Tracking + Reports），无需授予价格/库存修改权限。

## License

MIT License. Bundled `assets/chart.umd.min.js` is Chart.js v4.6.3 under MIT License.
