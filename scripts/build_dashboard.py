#!/usr/bin/env python3
"""Bundle a replenishment JSON payload and local UI assets into one offline HTML."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS_DIR = ROOT / "assets"

HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__PAGE_TITLE__</title>
<style>
__INLINE_CSS__
</style>
</head>
<body>
<header id="inv-header">
  <div class="inv-head-main">
    <div class="inv-brand-line">
      <h1 id="invTitle">库存与补货诊断</h1>
      <span class="inv-demo-pill" id="invDemoBadge" hidden>脱敏示例数据</span>
    </div>
    <p id="invSourceLine" class="inv-source-text"></p>
  </div>
  <div class="inv-head-actions">
    <button type="button" class="inv-btn" id="btnImportCsv" title="导入本地 CSV（纯浏览器解析，不上传）">导入 CSV</button>
    <button type="button" class="inv-btn" id="btnExportCsv" title="导出当前筛选明细为 CSV">导出 CSV</button>
    <button type="button" class="inv-btn" id="btnDownloadTpl" title="下载兼容的 CSV 导入模板">下载模板</button>
    <button type="button" class="inv-btn inv-btn-ghost" id="btnResetDemo" hidden>恢复示例</button>
    <button type="button" class="inv-btn inv-btn-primary" id="btnOpenGuide">使用教程 &amp; 接口</button>
    <input type="file" id="csvFileInput" accept=".csv,text/csv" hidden>
  </div>
</header>

<main class="stock-ready">
  <section class="stock-board" id="stock-overview" aria-label="库存核心概览">
    <div class="stock-kpis">
      <div class="stock-kpi available">
        <span>可售库存 / 平台在途<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 9 4.5v9L12 21l-9-4.5v-9L12 3Zm0 18v-9L3 7.5m9 4.5 9-4.5M7.5 5.25l9 4.5"/></svg></span>
        <span class="stock-values"></span><small></small>
      </div>
      <button type="button" class="stock-kpi urgent" aria-controls="inventoryRows">
        <span>本地急需补货<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m10.3 4-8 14a2 2 0 0 0 1.7 3h16a2 2 0 0 0 1.7-3l-8-14a2 2 0 0 0-3.4 0ZM12 9v5m0 3v.1"/></svg></span>
        <span class="stock-values"></span><small></small>
      </button>
      <div class="stock-kpi warning">
        <span>FBA 缺货与低库存 / 建议发货<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="2" width="6" height="5" rx="1.5"/><path d="M9 4H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-3m-6 10 2 2 4-5"/></svg></span>
        <span class="stock-values"></span><small></small>
      </div>
      <div class="stock-kpi excess">
        <span>预估冗余 / 90 天最低售出率<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m3 17 6-6 4 4 8-9m-7 0h7v7"/></svg></span>
        <span class="stock-values"></span><small></small>
      </div>
    </div>
    <div class="stock-rates" id="stockRates"></div>
    <div class="stock-graphs">
      <section>
        <div class="stock-heading">
          <h2>可售库存预测 <small class="stock-end"></small></h2>
          <div class="stock-legend"><span>预计可售</span><span>安全库存线</span></div>
          <select id="forecastDays" aria-label="预测天数">
            <option value="14">未来 14 天</option>
            <option selected value="30">未来 30 天</option>
            <option value="60">未来 60 天</option>
          </select>
        </div>
        <p class="stock-assumption">按各 SKU 近 30 天日均销量推算，未计入在途到货</p>
        <div class="stock-trend"><canvas class="stock-plot" role="img"></canvas></div>
      </section>
      <section>
        <div class="stock-heading">
          <h2>FBA 库存健康分布</h2>
          <small class="stock-report-date"></small>
        </div>
        <div class="stock-mix">
          <div class="stock-ring"><canvas class="stock-plot" aria-hidden="true"></canvas><span></span></div>
          <div class="stock-key"></div>
        </div>
      </section>
    </div>
  </section>

  <section class="filters" aria-label="高级筛选">
    <div class="filter-field"><label for="categoryFilter">品类</label>
      <select id="categoryFilter"><option value="">全部品类</option><option value="main">主推品</option><option value="accessory">配件</option></select>
    </div>
    <div class="filter-field model"><label for="modelFilter">产品型号</label>
      <select id="modelFilter"><option value="">全部型号</option></select>
    </div>
    <div class="filter-field search"><label for="searchFilter">搜索 SKU / ASIN / FNSKU / 商品名</label>
      <input id="searchFilter" type="search" placeholder="输入关键词实时筛选">
    </div>
    <div class="filter-field"><label for="statusFilter">诊断状态</label>
      <select id="statusFilter"><option value="">全部状态</option></select>
    </div>
    <div class="filter-field"><label for="orderFilter">补货建议</label>
      <select id="orderFilter"><option value="">全部</option><option value="yes">建议新增补货</option><option value="no">无需新增补货</option></select>
    </div>
    <div class="filter-field"><label for="inventoryFilter">库存特征</label>
      <select id="inventoryFilter">
        <option value="">全部</option>
        <option value="inbound">有在途库存</option>
        <option value="no-inbound">无在途库存</option>
        <option value="untracked">总表新发未入账</option>
        <option value="gap">存在断档空窗期</option>
        <option value="replenished">已有在途覆盖</option>
        <option value="overdue">最晚补货日已过</option>
      </select>
    </div>
    <div class="filter-field"><label for="ageFilter">库龄风险</label>
      <select id="ageFilter">
        <option value="">全部库龄</option>
        <option value="aged181">181天+ 超龄预警</option>
        <option value="aged271">271天+ 高危超龄</option>
        <option value="aged91">91天+ 需关注</option>
        <option value="ais">存在预估超龄附加费</option>
        <option value="fresh">全量 ≤90天 正常</option>
      </select>
    </div>
    <div class="filter-actions-row">
      <label class="check-field" for="abnormalFilter"><input id="abnormalFilter" type="checkbox">只看异常</label>
      <label class="check-field" for="includeResale"><input id="includeResale" type="checkbox" aria-controls="resaleDetails">展开二手重售</label>
      <label class="check-field" for="includeInactive"><input id="includeInactive" type="checkbox">含全零归档</label>
      <button class="reset" id="resetFilters" type="button">重置筛选</button>
    </div>
  </section>

  <div class="stock-tools">
    <div class="stock-heading">
      <h2>商品库存明细 <span><span id="filterScope" class="filter-scope"></span><span id="filterSummary" aria-live="polite">显示 0 个 SKU</span></span></h2>
      <div>
        <button type="button" data-incoming>有在途库存</button>
        <button type="button" data-only-abnormal>只看异常</button>
        <button type="button" data-expand aria-controls="inventoryRows">展开全部详情</button>
        <button type="button" data-layout aria-pressed="false">完整横表</button>
        <button type="button" data-fold aria-expanded="true" aria-controls="stock-overview">收起概览</button>
      </div>
    </div>
    <div class="stock-grouping">
      <div class="stock-tabs" role="group" aria-label="按补货状态筛选"></div>
      <div class="stock-sort">
        <label>排序：<select id="sortFilter" aria-label="明细排序字段">
          <option value="priority">风险优先级</option>
          <option value="sku">SKU</option>
          <option value="sales">30天销量</option>
          <option value="daily">日均销量</option>
          <option value="fulfillable">可售库存</option>
          <option value="inboundQty">在途库存</option>
          <option value="reserved">预留库存</option>
          <option value="total">总库存</option>
          <option value="age181">181天+超龄件数</option>
          <option value="age91">91天+库龄件数</option>
          <option value="ageAis">预估超龄附加费</option>
          <option value="ageStorage">下月预估仓储费</option>
          <option value="cover">可售覆盖天数</option>
          <option value="recommended">建议补货量</option>
          <option value="stockout">预计断货日</option>
          <option value="latest">最晚补货日</option>
        </select></label>
        <button id="sortDirection" type="button" data-direction="asc" aria-label="切换明细排序方向">↑ 升序</button>
      </div>
    </div>
    <div class="stock-chips" aria-label="当前筛选"></div>
  </div>

  <div class="filter-result" id="filterResult" role="status">
    <span class="highlight-nav" id="highlightNav" hidden>
      <span class="highlight-nav-pos" id="highlightPos"></span>
      <button type="button" class="highlight-nav-btn" id="highlightPrev" aria-label="定位上一条高亮 SKU">↑ 上一条</button>
      <button type="button" class="highlight-nav-btn" id="highlightNext" aria-label="定位下一条高亮 SKU">↓ 下一条</button>
      <button type="button" class="highlight-nav-btn" id="highlightOnly" aria-pressed="false">只看高亮</button>
    </span>
  </div>

  <div class="table-wrap stock-compact" tabindex="0" role="region" aria-label="库存补货明细">
    <table class="inventory-table">
      <colgroup>
        <col class="sku-col"><col class="status-col"><col class="sales-col"><col class="stock-col">
        <col class="inbound-col"><col class="total-col"><col class="age-col"><col class="cover-col">
        <col class="dates-col"><col class="stock-report-col"><col><col class="order-col">
      </colgroup>
      <thead>
        <tr>
          <th scope="col"><span class="stock-wide">SKU / ASIN</span><span class="stock-brief">SKU / 颜色 / 型号</span></th>
          <th scope="col">本地诊断</th>
          <th scope="col" class="num group-start"><span class="stock-wide">30天/日均</span><span class="stock-brief">30天/日均</span></th>
          <th scope="col" class="num"><span class="stock-wide">可售</span><span class="stock-brief">可售 / 在途</span></th>
          <th scope="col">在途与批次</th>
          <th scope="col" class="num">总库存</th>
          <th scope="col" class="group-start">库龄分布 / 仓储费</th>
          <th scope="col"><span class="stock-wide">覆盖天/补货线</span><span class="stock-brief">可售覆盖天</span></th>
          <th scope="col">断货/最晚补货</th>
          <th scope="col" class="stock-amazon"><span class="stock-wide">亚马逊 FBA</span><span class="stock-brief">亚马逊 FBA 状态</span></th>
          <th scope="col" class="group-start">本地建议与国内库存</th>
          <th scope="col" class="num wb-replenish">建议备货</th>
          <th scope="col" class="stock-actions stock-brief">详情 / 备货</th>
        </tr>
      </thead>
      <tbody id="inventoryRows"></tbody>
    </table>
  </div>

  <div class="empty" id="emptyState">
    <div id="emptyDefault"><p>没有符合当前筛选条件的 SKU</p><button class="reset" id="clearEmptyFilters" type="button">清空筛选</button></div>
    <div class="scope-unlock" id="categoryUnlock" hidden><p id="categoryUnlockMessage"></p><button class="reset" id="clearCategoryScope" type="button">切换为全部品类</button></div>
  </div>

  <details class="shipment-progress" id="dispatchDetails" hidden>
    <summary id="dispatchSummary">近期出货批次</summary>
    <p class="muted">示例展示出货数量表与 SP-API 在途余额对账后的批次 ETA（实际使用时通过 <code>--dispatch</code> 接入本地 CSV）。</p>
    <div class="table-wrap" tabindex="0" role="region" aria-label="近期出货批次">
      <table class="dispatch-table">
        <colgroup><col class="dispatch-date"><col class="dispatch-total"><col class="dispatch-eta"><col></colgroup>
        <thead><tr><th scope="col">出货日期</th><th scope="col">总件数</th><th scope="col">预计到港（船期估算）</th><th scope="col">SKU 明细与在途快照</th></tr></thead>
        <tbody id="dispatchRows"></tbody>
      </table>
    </div>
  </details>

  <details class="resale-details" id="resaleDetails" hidden>
    <summary>FBA 二手翻新在售 / 清仓摘要（不参与工厂补货）</summary>
    <p class="resale-totals" id="resaleTotals"></p>
    <div class="table-wrap resale-table" tabindex="0" role="region" aria-label="二手重售实物库存">
      <table>
        <colgroup><col><col span="4"></colgroup>
        <thead><tr><th scope="col">SKU / ASIN / FNSKU</th><th scope="col" class="num">可售</th><th scope="col" class="num">在途</th><th scope="col" class="num">预留</th><th scope="col" class="num">不可售</th></tr></thead>
        <tbody id="resaleRows"></tbody>
      </table>
    </div>
  </details>

  <details class="stock-method">
    <summary>库存与补货计算说明</summary>
    <p class="note">总库存 = SP-API 可售 + 在途 + 预留。补货判断使用可售、SP-API 在途和发货表近期未入账差额（有效在途）。库龄与「月仓储」来自 SP-API 官方 FBA 库存规划报告（<code>GET_FBA_INVENTORY_PLANNING_DATA</code>，含 0-90 / 91-180 / 181-270 / 271-365 / 365+ 天、预估超龄附加费 AIS 及下月预估总仓储费）；「单件 淡/旺」按报表实测单件体积与美国站 FBA 基础月仓储费率估算满月单件费用（大件 1-9月 $0.56 / 10-12月 $1.40，标准件 1-9月 $0.78 / 10-12月 $2.40，每立方英尺，不含仓储利用率附加费与超龄费）。</p>
    <p class="note">可售覆盖天数的色条以 120 天为满格。红色表示不足 30 天，橙色表示 30 至不足 45 天，蓝色表示超过 180 天，其余为绿色。色条仅用于横向比较，备货建议按各 SKU 的头程天数、安全库存、起订量（MOQ）与装箱数（Case Pack）独立测算。</p>
  </details>
</main>

<dialog class="stock-breakdown" id="rateDialog" aria-labelledby="stock-rate-title">
  <div class="stock-heading"><h2 id="stock-rate-title"></h2><button type="button" id="rateDialogClose" autofocus>关闭</button></div>
  <div class="stock-compare" role="group" aria-label="切换指标口径">
    <button type="button">亚马逊官方口径</button><button type="button">本地测算口径</button>
  </div>
  <p id="rateDialogFormula"></p>
  <div class="stock-breakdown-note" id="rateDialogNote"></div>
  <div class="stock-breakdown-list" id="rateDialogList" tabindex="0" role="region" aria-label="指标计算明细"></div>
</dialog>

<dialog class="inv-guide-dialog" id="guideDialog" aria-labelledby="inv-guide-title">
  <div class="stock-heading">
    <h2 id="inv-guide-title">使用教程 · 接口清单 · 核心公式</h2>
    <button type="button" id="guideClose" autofocus>关闭</button>
  </div>
  <div class="inv-guide-tabs" role="tablist">
    <button type="button" role="tab" aria-selected="true" data-tab="start">快速上手</button>
    <button type="button" role="tab" aria-selected="false" data-tab="api">所需接口 (SP-API)</button>
    <button type="button" role="tab" aria-selected="false" data-tab="formula">算法与 11 种状态</button>
    <button type="button" role="tab" aria-selected="false" data-tab="skill">GitHub / Skill 用法</button>
  </div>
  <div class="inv-guide-body">
    <section data-panel="start">
      <h3>三种使用方式（无需服务器）</h3>
      <ol>
        <li><strong>纯浏览器零代码体验</strong>：双击本 HTML 即可离线查看完整脱敏示例。点击右上角<strong>「下载模板」</strong>填好自己的库存/销量，再点<strong>「导入 CSV」</strong>即可在本地浏览器实时重算（文件不会上传到任何服务器）。</li>
        <li><strong>本地 Python 脚本批量生成</strong>：在配套仓库执行 <code>python scripts/replenishment_engine.py demo --html output/demo.html</code>，或接入 CSV / SP-API 自动输出 CSV + JSON + 单文件离线 HTML。</li>
        <li><strong>对接亚马逊 SP-API 自动同步</strong>：复制 <code>.env.example</code> 为 <code>.env</code>，填入自己的 LWA 与 Refresh Token（只读权限），运行 <code>python scripts/replenishment_engine.py sync --html output/report.html</code>。</li>
      </ol>
      <p>无需供应链模块。国内现货、现货明细、工厂待交量和交期均可省略。仅在需要按发货表对账时，才给 Python 的 csv 或 sync 命令加上 <code>--dispatch</code>。</p>
      <div class="inv-callout">隐私提示：所有示例 SKU、ASIN、FNSKU、仓库与销量均为虚构脱敏数据。上传 GitHub 前请勿提交 <code>.env</code>、<code>data/</code> 或 <code>output/</code> 目录（仓库 <code>.gitignore</code> 已默认忽略）。</div>
    </section>
    <section data-panel="api" hidden>
      <h3>最小只读 SP-API 接口清单</h3>
      <table class="inv-mini-table">
        <thead><tr><th>用途</th><th>方法与路径</th><th>关键参数 / 权限</th></tr></thead>
        <tbody>
          <tr><td>换取访问令牌</td><td><code>POST /auth/o2/token</code></td><td>LWA OAuth2 (<code>grant_type=refresh_token</code>)</td></tr>
          <tr><td>连通性检查（可选）</td><td><code>GET /sellers/v1/marketplaceParticipations</code></td><td>确认站点 ID 与区域匹配</td></tr>
          <tr><td>FBA 库存汇总（必选）</td><td><code>GET /fba/inventory/v1/summaries</code></td><td><code>details=true</code>, <code>granularityType=Marketplace</code>, 分页 <code>nextToken</code></td></tr>
          <tr><td>近 30 天日销（必选）</td><td><code>GET /sales/v1/orderMetrics</code></td><td><code>granularity=Day</code>, <code>granularityTimeZone</code>, 按 SKU <code>interval</code></td></tr>
          <tr><td>库龄/冗余/仓储费（强烈推荐）</td><td><code>POST/GET /reports/2021-06-30/reports</code><br><code>GET /reports/2021-06-30/documents/{id}</code></td><td>报表类型 <code>GET_FBA_INVENTORY_PLANNING_DATA</code>，支持 GZIP 解压</td></tr>
          <tr><td>货件明细核对（可选）</td><td><code>GET /fba/inbound/v0/shipments/{shipmentId}/items</code></td><td>核对单个 FBA 入库货件的已发与已收数量</td></tr>
        </tbody>
      </table>
      <p class="inv-guide-note">限流建议：<code>/sales/v1/orderMetrics</code> 单 SKU 循环建议间隔 ≥ 0.55 秒；遇 HTTP 429 / 5xx 执行指数退避（1s → 2s → … → 30s）；按完整站点自然日缓存销量，避免同一天重复请求。</p>
      <p class="inv-guide-note">无 SP-API？也可将 ERP 或卖家后台导出的 CSV 按模板字段整理后导入。</p>
    </section>
    <section data-panel="formula" hidden>
      <h3>补货核心公式</h3>
      <pre class="inv-code">安全库存 SS = ceil( max( z × σ × √L , 日均销量 × safety_stock_days ) )
补货点 ROP  = ceil( 日均销量 × L + SS )
目标库存位  = 日均销量 × (L + target_cover_days) + SS
建议补货量  = 按 MOQ 与 Case Pack 向上取整( 目标库存位 - 有效库存位 )
有效库存位  = 可售 + max(SP-API 在途, 近期发货表数量)</pre>
      <p class="inv-guide-note">其中 <code>L</code> 为头程+生产周期天数，<code>σ</code> 为近 30 天日销总体标准差，<code>z</code> 为服务水平对应分位数（95% → 1.645，90% → 1.282，99% → 2.326）。</p>
      <h3>11 种诊断状态（按严重度排序）</h3>
      <div class="inv-status-grid">
        <span><b>已断货·待补货</b> 有销量，可售=0 且无在途</span>
        <span><b>紧急补货</b> 无在途，可售覆盖 ≤ L</span>
        <span><b>部分已补·需追补</b> 有在途但仍需补货</span>
        <span><b>需要补货</b> 有效库存位 ≤ ROP</span>
        <span><b>已补货·待入库</b> 可售=0，在途已达目标</span>
        <span><b>已补货·在途充足</b> 可售 ≤ L，在途已达目标</span>
        <span><b>滞销清仓</b> 近 30 天 0 销但有库存</span>
        <span><b>库存积压</b> 覆盖天数 ≥ overstock_days</span>
        <span><b>库存健康</b> 有效库存位高于 ROP</span>
        <span><b>二手重售</b> <code>AMZN.GR.*</code> 单独隔离</span>
        <span><b>无库存归档</b> 库存与 30 天销量全为 0</span>
      </div>
    </section>
    <section data-panel="skill" hidden>
      <h3>作为 AI Agent Skill 使用</h3>
      <p>配套目录包含标准 <code>SKILL.md</code>、<code>references/</code> 文档、<code>templates/</code> 模板、<code>scripts/</code> 零依赖 Python 引擎与 <code>tests/verify_offline.py</code> 脱敏自检脚本，可直接复制到：</p>
      <ul>
        <li><strong>Codex / 通用 Agent</strong>：<code>~/.agents/skills/amazon-inventory-replenishment/</code></li>
        <li><strong>Claude Code</strong>：<code>~/.claude/skills/amazon-inventory-replenishment/</code></li>
        <li><strong>GitHub Pages</strong>：只将脱敏演示页复制到 <code>docs/index.html</code>，自检通过后用 main 分支的 /docs 目录发布。</li>
      </ul>
      <p class="inv-guide-note">注意：本工具不包含任何后端或云服务，所有计算均在本地 Python 或浏览器中完成。</p>
    </section>
  </div>
</dialog>

<script type="application/json" id="inventory-data">__INLINE_DATA__</script>
<script>
__INLINE_JS__
</script>
</body>
</html>
"""


def build_html(bundle: dict, output_path: Path) -> Path:
    css = (ASSETS_DIR / "inventory-board.css").read_text(encoding="utf-8")
    # Omit homepage URLs from the offline copy, retaining copyright and MIT notices.
    chart = (ASSETS_DIR / "chart.umd.min.js").read_text(encoding="utf-8")
    js_parts = [
        re.sub(r"^ \* https?://\S+\n", "", chart, flags=re.MULTILINE),
        (ASSETS_DIR / "stock-visuals.js").read_text(encoding="utf-8"),
        (ASSETS_DIR / "inventory-board.js").read_text(encoding="utf-8"),
    ]
    js_bundle = "\n".join(js_parts)
    if "</script" in js_bundle.lower():
        raise ValueError("Bundled JavaScript unexpectedly contains </script>.")

    payload = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace(
        "<", r"\u003c"
    )
    title = str((bundle.get("meta") or {}).get("title") or "亚马逊库存与补货诊断")
    page = (
        HTML_TEMPLATE.replace("__PAGE_TITLE__", title)
        .replace("__INLINE_CSS__", css)
        .replace("__INLINE_DATA__", payload)
        .replace("__INLINE_JS__", js_bundle)
    )
    if re.search(r'<script[^>]+src=|<link[^>]+stylesheet', page, re.IGNORECASE):
        raise ValueError("Output HTML still contains an external script or stylesheet reference.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp.write_text(page, encoding="utf-8")
    tmp.replace(output_path)
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="JSON bundle produced by replenishment_engine.py")
    parser.add_argument("--output", type=Path, required=True, help="Output standalone HTML path")
    args = parser.parse_args()
    bundle = json.loads(args.input.read_text(encoding="utf-8"))
    out = build_html(bundle, args.output)
    print(f"Built standalone HTML: {out} ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
