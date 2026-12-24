/* Standalone desensitized inventory & replenishment dashboard runtime. */
(() => {
  'use strict';

  const Z_SCORES = [
    [0.80, 0.842],
    [0.85, 1.036],
    [0.90, 1.282],
    [0.95, 1.645],
    [0.97, 1.881],
    [0.98, 2.054],
    [0.99, 2.326],
  ];
  const SEVERITY = {
    OUT_OF_STOCK: 0,
    CRITICAL: 1,
    PARTIAL_REORDER: 2,
    REORDER: 3,
    REPLENISHED_OOS: 4,
    REPLENISHED: 5,
    DEAD_STOCK: 6,
    OVERSTOCK: 7,
    HEALTHY: 8,
    RESALE: 9,
    INACTIVE: 10,
  };
  const STATUS_ZH = {
    OUT_OF_STOCK: '已断货·待补货',
    CRITICAL: '紧急补货',
    PARTIAL_REORDER: '部分已补·需追补',
    REORDER: '需要补货',
    REPLENISHED_OOS: '已补货·待入库',
    REPLENISHED: '已补货·在途充足',
    DEAD_STOCK: '滞销清仓',
    OVERSTOCK: '库存积压',
    HEALTHY: '库存健康',
    RESALE: '二手重售',
    INACTIVE: '无库存归档',
  };
  const HIGHLIGHT_STATUSES = {
    urgent: ['OUT_OF_STOCK', 'CRITICAL', 'PARTIAL_REORDER', 'REORDER'],
    replenished: ['REPLENISHED_OOS', 'REPLENISHED'],
    overstock: ['OVERSTOCK'],
    healthy: ['HEALTHY'],
    deadStock: ['DEAD_STOCK'],
  };
  const HIGHLIGHT_LABELS = {
    urgent: '需要补货',
    replenished: '已补货在途',
    overstock: '库存积压',
    healthy: '库存健康',
    deadStock: '滞销清仓',
  };
  const HEALTH_MAP = new Map([
    ['Healthy', '健康'],
    ['Out of stock', '缺货'],
    ['Low stock', '低库存'],
    ['Excess', '库存过量'],
  ]);
  const HEALTH_COLORS = ['#10b387', '#f44564', '#f6a21a', '#4285f4', '#bac6d4'];
  const HEALTH_NAMES = ['健康', '缺货', '低库存', '库存过量', '未评级'];
  const NUMERIC_SORTS = new Set([
    'priority', 'sales', 'daily', 'fulfillable', 'inboundQty', 'reserved',
    'total', 'age181', 'age91', 'ageAis', 'ageStorage', 'cover', 'recommended',
  ]);
  const US_RATES = { oversize: [0.56, 1.40], standard: [0.78, 2.40] };

  const initialBundle = JSON.parse(document.getElementById('inventory-data').textContent);
  let activeBundle = initialBundle;
  let inventoryRows = [];
  let skuNames = new Map();
  let rowsByName = new Map();
  let selectedHighlight = '';
  let highlightIndex = 0;
  let onlyHighlighted = false;
  let eligibleCount = 0;
  let lastBoardSignature = null;
  let toastTimer = null;

  // DOM Elements
  const main = document.querySelector('main');
  const board = document.getElementById('stock-overview');
  const invTitle = document.getElementById('invTitle');
  const invDemoBadge = document.getElementById('invDemoBadge');
  const invSourceLine = document.getElementById('invSourceLine');
  const btnImportCsv = document.getElementById('btnImportCsv');
  const btnExportCsv = document.getElementById('btnExportCsv');
  const btnDownloadTpl = document.getElementById('btnDownloadTpl');
  const btnResetDemo = document.getElementById('btnResetDemo');
  const btnOpenGuide = document.getElementById('btnOpenGuide');
  const csvFileInput = document.getElementById('csvFileInput');

  const categoryFilter = document.getElementById('categoryFilter');
  const modelFilter = document.getElementById('modelFilter');
  const searchFilter = document.getElementById('searchFilter');
  const statusFilter = document.getElementById('statusFilter');
  const orderFilter = document.getElementById('orderFilter');
  const inventoryFilter = document.getElementById('inventoryFilter');
  const ageFilter = document.getElementById('ageFilter');
  const sortFilter = document.getElementById('sortFilter');
  const sortDirection = document.getElementById('sortDirection');
  const abnormalFilter = document.getElementById('abnormalFilter');
  const includeResale = document.getElementById('includeResale');
  const includeInactive = document.getElementById('includeInactive');
  const resetFilters = document.getElementById('resetFilters');
  const clearEmptyFilters = document.getElementById('clearEmptyFilters');
  const clearCategoryScope = document.getElementById('clearCategoryScope');

  const filterScope = document.getElementById('filterScope');
  const filterSummary = document.getElementById('filterSummary');
  const highlightNav = document.getElementById('highlightNav');
  const highlightPos = document.getElementById('highlightPos');
  const highlightPrev = document.getElementById('highlightPrev');
  const highlightNext = document.getElementById('highlightNext');
  const highlightOnlyBtn = document.getElementById('highlightOnly');
  const emptyState = document.getElementById('emptyState');
  const emptyDefault = document.getElementById('emptyDefault');
  const categoryUnlock = document.getElementById('categoryUnlock');
  const categoryUnlockMessage = document.getElementById('categoryUnlockMessage');
  const tableWrap = document.querySelector('main > .table-wrap');
  const inventoryBody = document.getElementById('inventoryRows');
  const resaleDetails = document.getElementById('resaleDetails');
  const resaleTotals = document.getElementById('resaleTotals');
  const resaleRowsBody = document.getElementById('resaleRows');
  const dispatchDetails = document.getElementById('dispatchDetails');
  const dispatchSummary = document.getElementById('dispatchSummary');
  const dispatchRowsBody = document.getElementById('dispatchRows');

  const toolbar = document.querySelector('.stock-tools');
  const tabs = toolbar.querySelector('.stock-tabs');
  const chips = toolbar.querySelector('.stock-chips');
  const btnIncoming = toolbar.querySelector('[data-incoming]');
  const btnAbnormal = toolbar.querySelector('[data-only-abnormal]');
  const btnExpand = toolbar.querySelector('[data-expand]');
  const btnLayout = toolbar.querySelector('[data-layout]');
  const btnFold = toolbar.querySelector('[data-fold]');
  const forecastDays = document.getElementById('forecastDays');
  const urgentCard = board.querySelector('.stock-kpi.urgent');
  const ratesEl = document.getElementById('stockRates');

  const rateDialog = document.getElementById('rateDialog');
  const rateDialogClose = document.getElementById('rateDialogClose');
  const guideDialog = document.getElementById('guideDialog');
  const guideClose = document.getElementById('guideClose');

  // Helpers
  const fmt = (n) => Number(n).toLocaleString('zh-CN', { maximumFractionDigits: 2 });
  const sum = (rows, key) => rows.reduce((v, row) => v + Number(row[key] || 0), 0);
  const ratio = (a, b) => (b ? `${((100 * a) / b).toFixed(1)}%` : '—');
  const percent = (a, b) => (b ? `${((100 * a) / b).toFixed(2)}%` : '—');
  const turns = (sales, avg) => (avg > 0 ? `${(sales / avg).toFixed(2)} 次` : '—');
  const units = (value, suffix = '') => (value === '' || value == null ? '—' : `${fmt(+value)}${suffix}`);
  const sellRate = (r) => (r.fbaTurns === '' || r.fbaTurns == null ? '—' : Number(r.fbaTurns).toFixed(2));
  const healthLabel = (r) => HEALTH_MAP.get(r.fbaHealth) || '未评级';
  const fmtUsdUnit = (amount) => {
    const num = Number(amount || 0);
    if (num <= 0) return '$0.00';
    return num < 0.01 ? `$${num.toFixed(3)}` : `$${num.toFixed(2)}`;
  };
  const isResaleSku = (sku) => String(sku || '').trim().toLowerCase().startsWith('amzn.gr.');

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function showToast(msg) {
    let toast = document.querySelector('.inv-toast');
    if (!toast) {
      toast = el('div', 'inv-toast');
      toast.setAttribute('role', 'status');
      document.body.append(toast);
    }
    toast.textContent = msg;
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast.hidden = true; }, 2400);
  }

  function populateStatusFilter() {
    statusFilter.replaceChildren(new Option('全部状态', ''));
    for (const [code, label] of Object.entries(STATUS_ZH)) {
      if (code === 'RESALE') continue;
      statusFilter.append(new Option(label, code));
    }
  }

  function buildStatusTabs() {
    tabs.replaceChildren();
    const defs = [
      ['', '全部正品'],
      ['urgent', '需要补货'],
      ['replenished', '已补货在途'],
      ['overstock', '库存积压'],
      ['healthy', '库存健康'],
      ['deadStock', '滞销清仓'],
    ];
    for (const [group, label] of defs) {
      const btn = el('button');
      btn.type = 'button';
      btn.dataset.group = group;
      btn.append(document.createTextNode(label), el('b', '', '0'));
      btn.addEventListener('click', () => selectGroup(group));
      tabs.append(btn);
    }
  }

  function buildAgeCell(row) {
    if (!row.age_has_data) {
      return el('span', 'muted', '—');
    }
    const age271 = Number(row.age_271_365 || 0) + Number(row.age_365_plus || 0);
    const total = Number(row.age_0_90 || 0) + Number(row.age_91_180 || 0) + Number(row.age_181_270 || 0) + age271;
    if (total <= 0) return el('span', 'muted', '0件');

    let badgeCls = 'age-fresh';
    let badgeText = `≤90天 ${Number(row.age_0_90).toLocaleString()}件`;
    if (age271 > 0) {
      badgeCls = 'age-danger';
      badgeText = row.age_181_270 === 0
        ? `271天+ ${age271.toLocaleString()}件`
        : `181天+ ${Number(row.age_181_plus).toLocaleString()}件`;
    } else if (row.age_181_plus > 0) {
      badgeCls = 'age-warn';
      badgeText = `181天+ ${Number(row.age_181_plus).toLocaleString()}件`;
    } else if (row.age_91_180 > 0) {
      badgeCls = 'age-watch';
      badgeText = `91-180天 ${Number(row.age_91_180).toLocaleString()}件`;
    }

    const wrap = el('div', 'age-cell');
    const tip = [
      `库龄快照日期：${row.age_snapshot_date || '—'}`,
      `0-90天：${Number(row.age_0_90 || 0).toLocaleString()} 件`,
      `91-180天：${Number(row.age_91_180 || 0).toLocaleString()} 件`,
      `181-270天：${Number(row.age_181_270 || 0).toLocaleString()} 件`,
      `271-365天：${Number(row.age_271_365 || 0).toLocaleString()} 件`,
      `365天+：${Number(row.age_365_plus || 0).toLocaleString()} 件`,
    ];
    if (row.estimated_excess_qty > 0) tip.push(`官方冗余库存：${Number(row.estimated_excess_qty).toLocaleString()} 件`);
    if (row.estimated_ais_usd > 0) tip.push(`预估超龄附加费 (AIS)：$${Number(row.estimated_ais_usd).toFixed(2)}`);
    if (row.estimated_storage_cost_next_month > 0) tip.push(`下月预估总仓储费：$${Number(row.estimated_storage_cost_next_month).toFixed(2)}`);
    if (row.item_volume_cuft > 0) tip.push(`尺寸类型：${row.storage_type || '未知'} · 单件体积 ${row.item_volume_cuft} ft³`);
    if (row.unit_storage_offpeak_usd > 0 || row.unit_storage_peak_usd > 0) {
      tip.push(`单件满月基础仓储：淡季 ${fmtUsdUnit(row.unit_storage_offpeak_usd)} · 旺季 ${fmtUsdUnit(row.unit_storage_peak_usd)}`);
    }
    wrap.title = tip.join('\n');

    wrap.append(el('span', `age-badge ${badgeCls}`, badgeText));
    const bar = el('div', 'age-bar');
    bar.setAttribute('aria-hidden', 'true');
    for (const [cls, qty] of [
      ['age-seg-fresh', row.age_0_90],
      ['age-seg-watch', row.age_91_180],
      ['age-seg-warn', row.age_181_270],
      ['age-seg-danger', age271],
    ]) {
      if (qty > 0) {
        const seg = el('span', cls);
        seg.style.width = `${(qty / total) * 100}%`;
        bar.append(seg);
      }
    }
    wrap.append(bar);

    const parts = [];
    if (row.age_0_90 > 0) parts.push(`≤90:${Number(row.age_0_90).toLocaleString()}`);
    if (row.age_91_180 > 0) parts.push(`91-180:${Number(row.age_91_180).toLocaleString()}`);
    if (row.age_181_270 > 0) parts.push(`181-270:${Number(row.age_181_270).toLocaleString()}`);
    if (age271 > 0) parts.push(`271+:${age271.toLocaleString()}`);
    wrap.append(el('span', 'cell-sub age-breakdown', parts.join(' · ')));

    const fees = el('div', 'stock-fees');
    if (row.estimated_ais_usd > 0 || row.estimated_storage_cost_next_month > 0) {
      const feeLine = el('span', 'cell-sub age-fee');
      if (row.estimated_ais_usd > 0) {
        feeLine.append(el('strong', 'age-fee-warn', `超龄费 $${Number(row.estimated_ais_usd).toFixed(2)}`));
      }
      if (row.estimated_ais_usd > 0 && row.estimated_storage_cost_next_month > 0) {
        feeLine.append(document.createTextNode(' · '));
      }
      if (row.estimated_storage_cost_next_month > 0) {
        feeLine.append(document.createTextNode(`月仓储 $${Number(row.estimated_storage_cost_next_month).toFixed(2)}`));
      }
      fees.append(feeLine);
    }
    if (row.unit_storage_offpeak_usd > 0 || row.unit_storage_peak_usd > 0) {
      const unitLine = el('span', 'cell-sub age-unit-fee');
      unitLine.append(
        document.createTextNode(`单件 淡${fmtUsdUnit(row.unit_storage_offpeak_usd)} / `),
        el('span', 'age-peak', `旺${fmtUsdUnit(row.unit_storage_peak_usd)}`)
      );
      fees.append(unitLine);
    }
    if (fees.childElementCount) wrap.append(fees);
    return wrap;
  }

  function makeCopyButton(sku) {
    const btn = el('button', 'sku-name', sku);
    btn.type = 'button';
    btn.title = `点击复制 SKU ${sku}`;
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      try {
        await navigator.clipboard.writeText(sku);
        btn.dataset.copied = 'true';
        showToast(`已复制 SKU：${sku}`);
        setTimeout(() => { delete btn.dataset.copied; }, 1600);
      } catch {
        const range = document.createRange();
        range.selectNodeContents(btn);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        showToast('已选中 SKU，请按 Ctrl+C 复制');
      }
    });
    return btn;
  }

  function setRowOpen(row, on) {
    row.classList.toggle('stock-open', on);
    const toggle = row.querySelector('.stock-toggle');
    if (toggle) {
      toggle.setAttribute('aria-expanded', String(on));
      toggle.title = on ? '收起详情' : '展开详情';
    }
  }

  function syncExpandButton() {
    const shown = inventoryRows.filter((row) => !row.hidden);
    btnExpand.disabled = !shown.length;
    btnExpand.textContent = shown.length && shown.every((r) => r.classList.contains('stock-open'))
      ? '收起全部详情'
      : '展开全部详情';
  }

  function setCompact(on) {
    tableWrap.classList.toggle('stock-compact', on);
    tableWrap.classList.toggle('stock-full', !on);
    tableWrap.scrollLeft = 0;
    btnExpand.hidden = !on;
    btnLayout.textContent = on ? '完整横表' : '精简卡片表';
    btnLayout.setAttribute('aria-pressed', String(!on));
  }

  function renderBundle(bundle) {
    activeBundle = bundle;
    const meta = bundle.meta || {};
    const rows = bundle.rows || [];
    const asOf = meta.as_of || '';
    document.title = meta.title || '亚马逊库存与补货诊断';
    invTitle.textContent = meta.title || '亚马逊库存与补货诊断';
    invDemoBadge.hidden = !meta.is_demo;
    invSourceLine.textContent = `数据日期：${asOf} · 数据源：${meta.source || ''}`;
    btnResetDemo.hidden = bundle === initialBundle;

    const standardRows = rows.filter((r) => !isResaleSku(r.seller_sku));
    const resaleRows = rows.filter((r) => isResaleSku(r.seller_sku));
    const activeStandard = standardRows.filter((r) => r.status !== 'INACTIVE');

    // Model options
    const modelCounts = new Map();
    for (const r of activeStandard) {
      const key = r.model || r.seller_sku;
      modelCounts.set(key, (modelCounts.get(key) || 0) + 1);
    }
    const prevModel = modelFilter.value;
    modelFilter.replaceChildren(new Option('全部型号', ''));
    for (const [model, count] of [...modelCounts.entries()].sort((a, b) => a[0].localeCompare(b[0], 'zh-CN'))) {
      const opt = new Option(`${model} · ${count} 个 SKU`, model);
      opt.dataset.display = model;
      modelFilter.append(opt);
    }
    if (modelCounts.has(prevModel)) modelFilter.value = prevModel;

    // Main table body
    inventoryBody.dataset.asOf = asOf;
    inventoryBody.dataset.start = meta.sales_window_start || '';
    inventoryBody.dataset.end = meta.sales_window_end || '';
    inventoryBody.replaceChildren();

    standardRows.forEach((row, idx) => {
      const inactive = row.status === 'INACTIVE';
      const total = Number(row.fulfillable || 0) + Number(row.inbound || 0) + Number(row.reserved || 0);
      const age91 = Number(row.age_91_180 || 0) + Number(row.age_181_plus || 0);
      const age271 = Number(row.age_271_365 || 0) + Number(row.age_365_plus || 0);
      const isUrgent = HIGHLIGHT_STATUSES.urgent.includes(row.status);
      const isReplenished = HIGHLIGHT_STATUSES.replenished.includes(row.status);
      const model = row.model || row.seller_sku;
      const tr = el('tr');
      tr.tabIndex = -1;
      tr.hidden = inactive;
      Object.assign(tr.dataset, {
        status: row.status,
        zero: inactive ? '1' : '0',
        search: [model, row.seller_sku, row.asin, row.fn_sku, row.product_name, row.color].join(' ').toLowerCase(),
        model,
        category: row.category || 'main',
        priority: String(SEVERITY[row.status] ?? 99),
        sku: row.seller_sku.toLowerCase(),
        sales: String(row.sales_30d || 0),
        daily: String(row.avg_daily_sales || 0),
        fulfillable: String(row.fulfillable || 0),
        safety: String(row.safety_stock || 0),
        inboundQty: String(row.inbound || 0),
        reserved: String(row.reserved || 0),
        total: String(total),
        ageHas: String(row.age_has_data || 0),
        ageDate: row.age_snapshot_date || '',
        age91: String(age91),
        age181: String(row.age_181_plus || 0),
        age271: String(age271),
        ageAis: Number(row.estimated_ais_usd || 0).toFixed(2),
        ageStorage: Number(row.estimated_storage_cost_next_month || 0).toFixed(2),
        slowUnits: row.slow_units == null ? '' : String(row.slow_units),
        agedUnits: row.aged_units == null ? '' : String(row.aged_units),
        fbaTurns: row.fba_sell_through == null ? '' : String(row.fba_sell_through),
        fbaExcess: row.fba_reported_excess == null ? '' : String(row.fba_reported_excess),
        fbaHealth: row.fba_health_status || '',
        fbaShip: row.fba_ship_in_qty == null ? '' : String(row.fba_ship_in_qty),
        fbaShipDate: row.fba_ship_in_date || '',
        fbaShipped: row.fba_shipped_90d == null ? '' : String(row.fba_shipped_90d),
        fbaDate: row.fba_report_date || '',
        history: row.daily_fulfillable_30d || '',
        cover: row.on_hand_cover_days == null ? '' : String(row.on_hand_cover_days),
        stockout: row.projected_stockout_date || '',
        latest: row.latest_reorder_date || '',
        recommended: String(row.recommended_order_qty || 0),
        recommendedFlag: row.recommended_order_qty > 0 ? '1' : '0',
        inbound: (row.inbound > 0 || row.shipped_untracked > 0) ? '1' : '0',
        untracked: row.shipped_untracked > 0 ? '1' : '0',
        gap: row.stockout_gap_days > 0 ? '1' : '0',
        replenished: isReplenished ? '1' : '0',
        overdue: row.overdue ? '1' : '0',
        abnormal: (row.status !== 'HEALTHY' && row.status !== 'INACTIVE' && row.status !== 'RESALE') ? '1' : '0',
      });

      // 1. SKU
      const tdSku = el('td');
      const skuWrap = el('div', 'wb-sku-variant');
      skuWrap.append(makeCopyButton(row.seller_sku));
      if (row.color) {
        const swatch = el('span', 'wb-sku-color', row.color);
        swatch.dataset.color = row.color;
        swatch.title = row.color;
        skuWrap.append(swatch);
      }
      const metaLine = el('div', 'sku-meta');
      metaLine.append(el('span', 'muted', row.asin || '—'), el('span', 'model-label', model));
      tdSku.append(skuWrap, metaLine);

      // 2. Status
      const tdStatus = el('td');
      tdStatus.append(el('span', `status ${row.status.toLowerCase()}`, row.status_zh));
      if (row.stockout_gap_days > 0) {
        tdStatus.append(el('span', 'stock-brief stock-alert', `空窗 ${row.stockout_gap_days} 天`));
      }
      if (row.estimated_ais_usd > 0) {
        tdStatus.append(el('span', 'stock-brief stock-alert', `超龄费 $${Number(row.estimated_ais_usd).toFixed(2)}`));
      }

      // 3. Sales
      const tdSales = el('td', 'num group-start');
      tdSales.append(
        document.createTextNode(Number(row.sales_30d || 0).toLocaleString()),
        el('span', 'cell-sub', `${Number(row.avg_daily_sales || 0).toFixed(2)}/日`)
      );

      // 4. Fulfillable (+ compact inbound pair)
      const tdStock = el('td', 'num');
      tdStock.append(document.createTextNode(Number(row.fulfillable || 0).toLocaleString()));
      const pair = el('span', 'stock-brief stock-incoming', ' / ');
      pair.append(el('b', row.inbound > 0 ? 'has-inbound' : '', Number(row.inbound || 0).toLocaleString()));
      tdStock.append(pair);
      tdStock.append(el('span', 'stock-brief cell-sub', `总 ${total.toLocaleString()}${row.reserved ? ` · 留 ${Number(row.reserved).toLocaleString()}` : ''}`));
      if (row.shipped_untracked > 0) {
        tdStock.append(el('span', 'stock-brief stock-alert', `+发货表${Number(row.shipped_untracked).toLocaleString()}`));
      }

      // 5. Inbound details (full view)
      const tdInbound = el('td', 'inbound');
      tdInbound.append(el('strong', '', Number(row.inbound || 0).toLocaleString()));
      if (row.shipped_untracked > 0) {
        tdInbound.append(el('span', 'shipment-badge', `+总表${Number(row.shipped_untracked).toLocaleString()}`));
      }
      if (row.inbound_batches_summary) {
        tdInbound.append(el('span', 'cell-sub', row.inbound_batches_summary));
      }

      // 6. Total (full view)
      const tdTotal = el('td', 'num');
      tdTotal.append(
        el('strong', '', total.toLocaleString()),
        el('span', 'cell-sub', `预留 ${Number(row.reserved || 0).toLocaleString()}`)
      );

      // 7. Age & storage
      const tdAge = el('td', 'age group-start');
      tdAge.id = `detail-${idx}-age`;
      const ageHead = el('div', 'stock-brief stock-detail-head', '库龄分布与仓储费');
      ageHead.append(el('small', '', row.age_snapshot_date || ''));
      tdAge.append(ageHead, buildAgeCell(row));

      // 8. Cover days & reorder line
      const tdCover = el('td', 'cover');
      const coverTxt = row.on_hand_cover_days == null ? '—' : `${Number(row.on_hand_cover_days).toFixed(1)} 天`;
      tdCover.append(document.createTextNode(coverTxt));
      tdCover.append(el('span', 'stock-wide cell-sub', `安${row.safety_stock} · 补${row.reorder_point}`));
      tdCover.append(el('span', 'stock-brief stock-point', `线 ${row.reorder_point}`));
      if (row.on_hand_cover_days != null) {
        const days = Number(row.on_hand_cover_days);
        const bar = el('span', 'stock-brief stock-cover-bar');
        bar.title = `以 120 天为满格，当前可售覆盖 ${days.toFixed(1)} 天`;
        bar.style.setProperty('--coverage', `${Math.min(100, Math.max(0, days / 1.2))}%`);
        tdCover.append(bar);
        tdCover.dataset.range = days < 30 ? 'short' : days < 45 ? 'watch' : days > 180 ? 'long' : 'normal';
      }

      // 9. Stockout / reorder dates + timeline
      const tdDates = el('td', 'dates');
      tdDates.id = `detail-${idx}-dates`;
      const wideDates = el('div', 'stock-wide');
      wideDates.append(document.createTextNode(row.projected_stockout_date ? row.projected_stockout_date.slice(5) : '—'));
      wideDates.append(el('span', `cell-sub${row.overdue ? ' overdue' : ''}`, row.latest_reorder_date ? row.latest_reorder_date.slice(5) : '—'));
      if (row.next_eta_date) {
        wideDates.append(el('span', 'cell-sub', row.next_eta_date === asOf ? '已到预计到港日' : `预计到港 ${row.next_eta_date.slice(5)}`));
      }
      const timeline = el('div', 'stock-brief stock-timeline');
      timeline.append(el('div', 'stock-detail-head', '断货预测与在途跟进'));
      const milestones = el('div', 'stock-milestones');
      const m1 = el('div');
      m1.append(document.createTextNode('预计断货日'), el('b', '', row.projected_stockout_date || '—'));
      const m2 = el('div', row.overdue ? 'late' : '');
      m2.append(document.createTextNode('最晚补货日'), el('b', '', (row.latest_reorder_date || '—') + (row.overdue ? '（已过）' : '')));
      milestones.append(m1, m2);
      timeline.append(milestones);
      const batchMsg = [
        row.shipped_untracked > 0 ? `+发货表 ${row.shipped_untracked} 件` : '',
        row.inbound_batches_summary,
        row.next_eta_date ? `预计到港 ${row.next_eta_date}` : '',
      ].filter(Boolean).join(' · ');
      timeline.append(el('div', 'stock-batches', batchMsg || (row.inbound > 0 ? `平台在途 ${row.inbound} 件，待核对批次` : '当前无平台在途记录')));
      tdDates.append(wideDates, timeline);

      // 10. Official FBA Health
      const tdAmazon = el('td', 'stock-amazon');
      const hTag = el('span', 'stock-health', healthLabel(tr.dataset));
      tdAmazon.append(hTag);
      const excessTag = el('span', 'stock-brief stock-surplus', `冗余 ${units(tr.dataset.fbaExcess)}`);
      const shipTag = el('span', 'stock-brief stock-ship', `发 ${units(tr.dataset.fbaShip)}`);
      const stLine = el('span', 'stock-brief cell-sub', '90天售出率 ');
      stLine.append(el('b', '', sellRate(tr.dataset)));
      tdAmazon.append(excessTag, shipTag, stLine);
      if (tr.dataset.fbaTurns !== '') {
        tdAmazon.append(el('span', 'stock-wide', ` · 售出 ${sellRate(tr.dataset)}`));
      }
      tdAmazon.append(el('div', 'stock-wide stock-plan', `发 ${units(tr.dataset.fbaShip)} · 冗余 ${units(tr.dataset.fbaExcess)}`));

      // 11. Local advice + optional domestic supply summary
      const tdAdvice = el('td', 'diagnosis group-start');
      tdAdvice.id = `detail-${idx}-advice`;
      const adviceHead = el('div', 'stock-brief stock-detail-head', '本地建议与测算依据');
      const fbaHint = tr.dataset.fbaShip === ''
        ? '缺少 FBA 发货建议'
        : `FBA 建议${tr.dataset.fbaShipDate ? ` ${tr.dataset.fbaShipDate.slice(5)}` : ''} 发 ${units(tr.dataset.fbaShip, ' 件')}`;
      adviceHead.append(el('small', '', fbaHint));
      const dl = el('dl', 'stock-advice');
      const ddAction = el('dd');
      ddAction.append(el('strong', '', String(row.action || '').replace(/。$/, '')));
      dl.append(el('dt', '', '本地建议'), ddAction);
      if (row.stockout_gap_days > 0 && row.projected_stockout_date && row.next_eta_date) {
        const ddGap = el('dd');
        ddGap.append(
          el('strong', 'advice-risk', `预计断货 ${row.stockout_gap_days} 天`),
          document.createTextNode(`（${row.projected_stockout_date} 至 ${row.next_eta_date}）建议催促物流或控制节奏。`)
        );
        dl.append(el('dt', 'advice-risk', '断货风险'), ddGap);
      }
      const ddReason = el('dd', '', row.reason || '');
      dl.append(el('dt', '', '测算依据'), ddReason);
      tdAdvice.append(adviceHead, dl);
      if (row.domestic_stock > 0 || row.factory_pending > 0) {
        const supplyBox = el('div', 'supply-summary');
        const stockText = row.domestic_breakdown
          ? `国内现货 ${Number(row.domestic_stock).toLocaleString()}（${row.domestic_breakdown}）`
          : `国内现货 ${Number(row.domestic_stock).toLocaleString()}`;
        const pendingText = row.factory_pending > 0
          ? ` · 工厂待交 ${Number(row.factory_pending).toLocaleString()}${row.factory_due_date ? `（交期 ${row.factory_due_date}）` : ''}`
          : '';
        supplyBox.append(el('span', '', stockText + pendingText));
        tdAdvice.append(supplyBox);
      }

      // 12. Recommended qty
      const tdOrder = el('td', 'num wb-replenish');
      tdOrder.append(
        row.recommended_order_qty > 0
          ? el('strong', 'order-qty', Number(row.recommended_order_qty).toLocaleString())
          : el('span', 'muted', '—')
      );

      // 13. Actions
      const tdAct = el('td', 'stock-brief stock-actions');
      const toggle = el('button', 'stock-toggle');
      toggle.type = 'button';
      toggle.setAttribute('aria-label', `${row.seller_sku} 诊断详情`);
      toggle.setAttribute('aria-controls', `${tdAge.id} ${tdDates.id} ${tdAdvice.id}`);
      toggle.addEventListener('click', (e) => {
        e.stopPropagation();
        setRowOpen(tr, !tr.classList.contains('stock-open'));
        syncExpandButton();
      });
      tdAct.append(toggle);

      tr.append(tdSku, tdStatus, tdSales, tdStock, tdInbound, tdTotal, tdAge, tdCover, tdDates, tdAmazon, tdAdvice, tdOrder, tdAct);
      tr.addEventListener('click', (e) => {
        if (!tableWrap.classList.contains('stock-compact')) return;
        if (e.target.closest('a,button,input,label,.diagnosis,.dates,.age') || !window.getSelection().isCollapsed) return;
        setRowOpen(tr, !tr.classList.contains('stock-open'));
        syncExpandButton();
      });
      setRowOpen(tr, false);
      inventoryBody.append(tr);
    });

    inventoryRows = [...inventoryBody.querySelectorAll('tr')];
    skuNames = new Map(inventoryRows.map((row) => [row.dataset, row.querySelector('.sku-name').textContent.trim()]));
    rowsByName = new Map(inventoryRows.map((row) => [skuNames.get(row.dataset), row]));

    // Dispatch batches
    const batches = bundle.dispatch_batches || [];
    dispatchDetails.hidden = batches.length === 0;
    dispatchSummary.textContent = `近期出货批次 · ${batches.length} 批（近 90 天）`;
    dispatchRowsBody.replaceChildren();
    for (const batch of batches) {
      const tr = el('tr');
      const tdLines = el('td');
      for (const line of batch.lines || []) {
        const lineDiv = el('div');
        lineDiv.append(
          document.createTextNode(`${line.code} · ${Number(line.qty).toLocaleString()} 件 · `),
          el('span', 'muted', line.note || '')
        );
        tdLines.append(lineDiv);
      }
      tr.append(
        el('td', '', batch.ship_date),
        el('td', 'num', Number(batch.total_qty).toLocaleString()),
        el('td', '', batch.eta_range),
        tdLines
      );
      dispatchRowsBody.append(tr);
    }

    // Resale table
    resaleDetails.hidden = resaleRows.length === 0;
    includeResale.disabled = resaleRows.length === 0;
    resaleRowsBody.replaceChildren();
    let rFul = 0, rInb = 0, rRes = 0, rUnf = 0, rActive = 0;
    for (const r of resaleRows) {
      const inactive = r.status === 'INACTIVE';
      if (!inactive) rActive += 1;
      rFul += Number(r.fulfillable || 0);
      rInb += Number(r.inbound || 0);
      rRes += Number(r.reserved || 0);
      rUnf += Number(r.unfulfillable || 0);
      const tr = el('tr');
      tr.dataset.zero = inactive ? '1' : '0';
      tr.hidden = inactive && !includeInactive.checked;
      const tdId = el('td');
      tdId.append(makeCopyButton(r.seller_sku), el('span', 'cell-sub', `${r.asin || '—'} · ${r.fn_sku || '—'}`));
      tr.append(
        tdId,
        el('td', 'num', Number(r.fulfillable || 0).toLocaleString()),
        el('td', 'num', Number(r.inbound || 0).toLocaleString()),
        el('td', 'num', Number(r.reserved || 0).toLocaleString()),
        el('td', 'num', Number(r.unfulfillable || 0).toLocaleString())
      );
      resaleRowsBody.append(tr);
    }
    resaleTotals.textContent = `${rActive} 个活跃 SKU · 可售 ${rFul.toLocaleString()} · 在途 ${rInb.toLocaleString()} · 预留 ${rRes.toLocaleString()} · 不可售 ${rUnf.toLocaleString()}`;

    lastBoardSignature = null;
    applyFilters();
    const first = inventoryBody.querySelector('tr:not([hidden])');
    if (first && tableWrap.classList.contains('stock-compact')) setRowOpen(first, true);
    syncExpandButton();
  }

  // Filtering, Sorting, Highlighting
  function compareRows(a, b) {
    const key = sortFilter.value;
    const aRaw = a.dataset[key] || '';
    const bRaw = b.dataset[key] || '';
    if (aRaw === '' || bRaw === '') {
      if (aRaw === '' && bRaw === '') return a.dataset.sku.localeCompare(b.dataset.sku);
      return aRaw === '' ? 1 : -1;
    }
    let res = NUMERIC_SORTS.has(key)
      ? Number(aRaw) - Number(bRaw)
      : aRaw.localeCompare(bRaw, 'zh-CN', { numeric: true, sensitivity: 'base' });
    if (res === 0) res = a.dataset.sku.localeCompare(b.dataset.sku, 'zh-CN', { numeric: true, sensitivity: 'base' });
    return sortDirection.dataset.direction === 'desc' ? -res : res;
  }

  function highlightedMatches() {
    return [...inventoryBody.querySelectorAll('tr')].filter((r) => !r.hidden && r.classList.contains('is-highlighted'));
  }

  function scrollToHighlighted(index, smooth = true) {
    inventoryRows.forEach((r) => r.classList.remove('is-highlight-current'));
    const matches = highlightedMatches();
    if (!matches.length) {
      highlightIndex = 0;
      highlightPos.textContent = '';
      return;
    }
    highlightIndex = ((index % matches.length) + matches.length) % matches.length;
    const target = matches[highlightIndex];
    target.classList.add('is-highlight-current');
    highlightPos.textContent = `第 ${highlightIndex + 1} / ${matches.length} 条`;
    target.scrollIntoView({ block: 'nearest', behavior: smooth ? 'smooth' : 'instant' });
  }

  function applyHighlights(locate = false) {
    if (!selectedHighlight) onlyHighlighted = false;
    let highlighted = 0;
    for (const row of inventoryRows) {
      const match = Boolean(
        selectedHighlight && !row.hidden && HIGHLIGHT_STATUSES[selectedHighlight].includes(row.dataset.status)
      );
      row.classList.toggle('is-highlighted', match);
      if (!match) row.classList.remove('is-highlight-current');
      if (match) highlighted += 1;
    }
    const visibleCount = inventoryRows.filter((r) => !r.hidden).length;
    const prefix = onlyHighlighted ? '仅看' : '已高亮';
    const shownCount = visibleCount === eligibleCount ? `${visibleCount}` : `${visibleCount} / ${eligibleCount}`;
    filterSummary.textContent = `显示 ${shownCount} 个 SKU` + (selectedHighlight ? ` · ${prefix}${HIGHLIGHT_LABELS[selectedHighlight]} ${highlighted} 个 SKU` : '');
    highlightNav.hidden = !(selectedHighlight && highlighted > 0);
    highlightOnlyBtn.setAttribute('aria-pressed', String(onlyHighlighted));
    highlightOnlyBtn.textContent = onlyHighlighted ? '显示全部' : '只看高亮';
    highlightPrev.disabled = highlighted <= 1;
    highlightNext.disabled = highlighted <= 1;
    if (selectedHighlight && highlighted > 0) {
      if (locate) scrollToHighlighted(0, true);
      else {
        const matches = highlightedMatches();
        highlightIndex = Math.min(highlightIndex, Math.max(0, matches.length - 1));
        inventoryRows.forEach((r) => r.classList.remove('is-highlight-current'));
        if (matches[highlightIndex]) matches[highlightIndex].classList.add('is-highlight-current');
        highlightPos.textContent = `第 ${highlightIndex + 1} / ${matches.length} 条`;
      }
    } else {
      highlightIndex = 0;
      highlightPos.textContent = '';
    }
  }

  function updateChips() {
    chips.replaceChildren();
    for (const field of [categoryFilter, modelFilter, searchFilter, statusFilter, orderFilter, inventoryFilter, ageFilter, abnormalFilter, includeInactive]) {
      const isCheck = field.type === 'checkbox';
      if (isCheck ? !field.checked : !field.value.trim()) continue;
      const opt = field.selectedOptions?.[0];
      const label = isCheck
        ? (field === abnormalFilter ? '只看异常' : '含全零归档')
        : opt ? (opt.dataset.display || opt.textContent) : `搜索 “${field.value.trim()}”`;
      const btn = el('button', '', `${label} ×`);
      btn.type = 'button';
      btn.setAttribute('aria-label', `取消筛选 ${label}`);
      btn.addEventListener('click', () => {
        if (isCheck) field.checked = false;
        else field.value = '';
        applyFilters();
      });
      chips.append(btn);
    }
    if (chips.childElementCount) {
      const clearBtn = el('button', '', '清空筛选');
      clearBtn.type = 'button';
      clearBtn.addEventListener('click', clearAllFilters);
      chips.append(clearBtn);
    }
  }

  function applyFilters() {
    [...inventoryRows].sort(compareRows).forEach((r) => inventoryBody.append(r));
    const query = searchFilter.value.trim().toLowerCase();
    const model = modelFilter.value;
    const category = categoryFilter.value;
    const status = statusFilter.value;
    const order = orderFilter.value;
    const inventory = inventoryFilter.value;
    const age = ageFilter.value;
    eligibleCount = 0;

    const categoryLabel = category ? categoryFilter.selectedOptions[0].textContent : '';
    const modelOpt = modelFilter.selectedOptions[0];
    const modelLabel = model ? (modelOpt?.dataset.display || model) : '';
    const scopeParts = [categoryLabel && `仅${categoryLabel}`, modelLabel].filter(Boolean).join(' / ');
    filterScope.textContent = scopeParts ? `范围：${scopeParts} · ` : '';

    let visibleCount = 0;
    let otherCatMatches = 0;
    const counts = { all: 0, urgent: 0, replenished: 0, overstock: 0, healthy: 0, deadStock: 0 };

    for (const row of inventoryRows) {
      const d = row.dataset;
      const archived = d.zero === '1';
      const eligible = !archived || includeInactive.checked;
      if (eligible) eligibleCount += 1;
      const inScope = eligible && (!category || d.category === category);
      const matchesSearch = !query || d.search.includes(query);
      const matchesModel = !model || d.model === model;
      const matchesStatus = !status || d.status === status;
      const matchesOrder = !order || (order === 'yes' ? d.recommendedFlag === '1' : d.recommendedFlag === '0');
      const matchesInv = !inventory || (inventory === 'no-inbound' ? d.inbound === '0' : d[inventory] === '1');
      const ageHas = d.ageHas === '1';
      const matchesAge = !age || (
        age === 'aged181' ? Number(d.age181 || 0) > 0 :
        age === 'aged271' ? Number(d.age271 || 0) > 0 :
        age === 'aged91' ? Number(d.age91 || 0) > 0 :
        age === 'ais' ? Number(d.ageAis || 0) > 0 :
        age === 'fresh' ? (ageHas && Number(d.age91 || 0) === 0) : true
      );
      const matchesAbn = !abnormalFilter.checked || d.abnormal === '1';
      const matchesDetails = matchesSearch && matchesStatus && matchesOrder && matchesInv && matchesAge && matchesAbn;
      const baseMatch = inScope && matchesDetails && matchesModel;
      const hlMatch = !selectedHighlight || HIGHLIGHT_STATUSES[selectedHighlight].includes(d.status);
      const show = baseMatch && (!onlyHighlighted || hlMatch);
      if (query && category && eligible && !inScope && matchesDetails && (!onlyHighlighted || hlMatch)) {
        otherCatMatches += 1;
      }
      row.hidden = !show;
      if (show) visibleCount += 1;
      if (baseMatch && !archived) {
        counts.all += 1;
        if (HIGHLIGHT_STATUSES.urgent.includes(d.status)) counts.urgent += 1;
        if (d.replenished === '1') counts.replenished += 1;
        if (d.status === 'OVERSTOCK') counts.overstock += 1;
        if (d.status === 'HEALTHY') counts.healthy += 1;
        if (d.status === 'DEAD_STOCK') counts.deadStock += 1;
      }
    }

    for (const row of resaleRowsBody.querySelectorAll('tr[data-zero]')) {
      row.hidden = row.dataset.zero === '1' && !includeInactive.checked;
    }

    const tabCountMap = {
      '': counts.all,
      urgent: counts.urgent,
      replenished: counts.replenished,
      overstock: counts.overstock,
      healthy: counts.healthy,
      deadStock: counts.deadStock,
    };
    for (const btn of tabs.children) {
      btn.querySelector('b').textContent = String(tabCountMap[btn.dataset.group] ?? 0);
      btn.setAttribute('aria-pressed', String(btn.dataset.group === (onlyHighlighted ? selectedHighlight : '')));
    }

    btnIncoming.setAttribute('aria-pressed', String(inventoryFilter.value === 'inbound'));
    btnAbnormal.setAttribute('aria-pressed', String(abnormalFilter.checked));
    urgentCard.setAttribute('aria-pressed', String(onlyHighlighted && selectedHighlight === 'urgent'));

    emptyState.style.display = visibleCount ? 'none' : 'block';
    const canUnlock = visibleCount === 0 && otherCatMatches > 0;
    emptyDefault.hidden = canUnlock;
    categoryUnlock.hidden = !canUnlock;
    if (canUnlock) {
      categoryUnlockMessage.textContent = `当前仅看「${categoryLabel}」无匹配，全店其他品类有 ${otherCatMatches} 条结果`;
    }

    updateChips();
    applyHighlights();
    syncExpandButton();
    renderOverviewBoard();
  }

  function selectGroup(group) {
    selectedHighlight = group;
    onlyHighlighted = Boolean(group);
    highlightIndex = 0;
    applyFilters();
    tableWrap.scrollTop = 0;
  }

  function clearAllFilters() {
    selectedHighlight = '';
    onlyHighlighted = false;
    highlightIndex = 0;
    for (const field of [categoryFilter, modelFilter, searchFilter, statusFilter, orderFilter, inventoryFilter, ageFilter]) {
      field.value = '';
    }
    abnormalFilter.checked = false;
    includeResale.checked = false;
    includeInactive.checked = false;
    resaleDetails.open = false;
    sortFilter.value = 'priority';
    sortDirection.dataset.direction = 'asc';
    sortDirection.textContent = '↑ 升序';
    applyFilters();
  }

  // Overview KPIs, Rates & Charts
  function drawForecast(rows) {
    const holder = board.querySelector('.stock-trend');
    window.StockVisuals.dispose(holder);
    const days = Number(forecastDays.value);
    const stock = Array.from({ length: days + 1 }, (_, i) =>
      Math.round(rows.reduce((n, r) => n + Math.max(0, Number(r.fulfillable) - i * Number(r.daily)), 0))
    );
    const canvas = holder.querySelector('canvas');
    board.querySelector('.stock-end').textContent = rows.length ? `第 ${days} 天约 ${fmt(stock.at(-1))} 件` : '';
    holder.classList.toggle('stock-none', !rows.length);
    canvas.hidden = !rows.length;
    if (!rows.length) return;
    const startMs = Date.parse(`${inventoryBody.dataset.asOf}T00:00:00Z`);
    const dates = stock.map((_, i) => new Date(startMs + i * 86400000).toISOString().slice(0, 10));
    const safety = sum(rows, 'safety');
    window.StockVisuals.trend(
      canvas,
      dates.map((d) => d.slice(5).replace('-', '/')),
      [
        { label: '预计可售', color: '#3269ea', values: stock },
        { label: '安全库存合计', color: '#ed9812', values: stock.map(() => safety), dashed: true },
      ],
      { step: days === 14 ? 2 : days / 6, caption: (i) => dates[i] }
    );
  }

  function renderKpis(rows, rated, ship, excess, sales) {
    const n = rows.length;
    const count = (fn) => rows.filter(fn).length;
    const urgent = rows.filter((r) => HIGHLIGHT_STATUSES.urgent.includes(r.status));
    const out = count((r) => r.status === 'OUT_OF_STOCK');
    const critical = count((r) => r.status === 'CRITICAL');
    const fbaOut = count((r) => r.fbaHealth === 'Out of stock');
    const low = count((r) => r.fbaHealth === 'Low stock');

    function fillCard(selector, pNum, pUnit, sNum, sUnit, ...notes) {
      const node = board.querySelector(`.stock-kpi.${selector}`);
      const values = node.querySelector('.stock-values');
      values.replaceChildren();
      for (const [val, unit, tag] of [[pNum, pUnit, 'b'], [sNum, sUnit, 'strong']]) {
        const pair = el('span');
        pair.append(el(tag, '', n && val !== null ? String(val) : '—'), document.createTextNode(` ${unit}`));
        values.append(pair);
      }
      const foot = node.querySelector('small');
      foot.replaceChildren();
      for (const note of n ? notes : ['无匹配正品']) foot.append(el('span', '', note));
      return node;
    }

    fillCard(
      'available', fmt(sum(rows, 'fulfillable')), '件可售', fmt(sum(rows, 'inboundQty')), '在途',
      `近 30 天日均 ${fmt(sum(rows, 'daily'))} 件`, `${count((r) => +r.inboundQty > 0)} 个 SKU 在途`
    );
    fillCard(
      'urgent', urgent.length, 'SKU', `建议备货 ${fmt(sum(urgent, 'recommended'))}`, '件',
      `断货待补 ${out} · 紧急 ${critical}`, `追补或需补 ${urgent.length - out - critical}`
    );
    urgentCard.classList.toggle('has-risk', urgent.length > 0);
    fillCard(
      'warning', rated ? fbaOut + low : null, 'SKU 预警', ship.length ? fmt(sum(ship, 'fbaShip')) : null, '件建议发',
      (rated ? `缺货 ${fbaOut} · 低库存 ${low}` : '暂无评级') + (rated && rated < n ? ` · 未评级 ${n - rated}` : ''),
      ship.length ? `建议发 ${ship.filter((r) => +r.fbaShip > 0).length} 个 SKU` : '缺少发货建议'
    );
    const excessNode = fillCard(
      'excess', excess.length ? fmt(sum(excess, 'fbaExcess')) : null, '件冗余',
      sales.length ? sellRate(sales[0]) : null, '售出率',
      excess.length ? `${excess.filter((r) => +r.fbaExcess > 0).length} 个 SKU 有冗余` : '缺少冗余件数',
      sales.length ? `最低 ${skuNames.get(sales[0])}` : '缺少售出率'
    );
    excessNode.classList.toggle('slow', sales.length > 0 && +sales[0].fbaTurns < 0.5);
  }

  function showRateModal(metric) {
    document.getElementById('stock-rate-title').textContent = `${metric.label}　${metric.value}`;
    document.getElementById('rateDialogFormula').textContent = metric.formula;
    document.getElementById('rateDialogNote').textContent = metric.source;
    const list = document.getElementById('rateDialogList');
    const entries = metric.entries();
    list.replaceChildren();
    if (!entries.length) {
      list.textContent = metric.empty;
      return;
    }
    for (const values of [metric.headings, ...entries]) {
      const line = el('div');
      for (const value of values) {
        const cell = el('span');
        const targetRow = !line.childElementCount && values !== metric.headings && rowsByName.get(value);
        if (targetRow) {
          const jump = el('button', '', value);
          jump.type = 'button';
          jump.title = '定位到商品库存明细';
          jump.addEventListener('click', () => {
            rateDialog.close();
            setCompact(true);
            setRowOpen(targetRow, true);
            syncExpandButton();
            targetRow.scrollIntoView({ block: 'center' });
            targetRow.focus({ preventScroll: true });
          });
          cell.append(jump);
        } else cell.textContent = value;
        line.append(cell);
      }
      list.append(line);
    }
  }

  function renderRates(rows, official) {
    const n = rows.length;
    const out = rows.filter((r) => Number(r.fulfillable) === 0);
    const tracked = rows.filter((r) => r.slowUnits !== '' && r.agedUnits !== '');
    const slow = sum(tracked, 'slowUnits');
    const stock = sum(tracked, 'agedUnits');
    const sales = sum(rows, 'sales');
    const { start, end, asOf } = inventoryBody.dataset;
    const samples = rows.map((r) => (r.history ? r.history.split(',') : []));
    const daily = Array.from({ length: 30 }, (_, day) => {
      if (!n || !start || !end || samples.some((vals) => !/^\d+$/.test(vals[day] || ''))) return null;
      return samples.reduce((t, vals) => t + Number(vals[day]), 0);
    });
    const coverage = daily.filter((v) => v !== null).length;
    const avg = coverage === 30 ? daily.reduce((a, b) => a + b, 0) / 30 : null;
    const reportDate = rows.find((r) => r.fbaDate)?.fbaDate || '';
    const empty = '没有匹配的正品 SKU';

    const localMetrics = [
      {
        label: '当前零可售 SKU 占比',
        value: percent(out.length, n),
        formula: '当前可售为 0 的正品 SKU 数 ÷ 当前筛选的正品 SKU 数。即使已有在途，只要还不能销售，就计入断货。',
        source: `库存数据日期 ${asOf} · 已排除全零归档与二手重售。`,
        headings: ['断货 SKU', '可售', '平台在途', '建议补货'],
        empty: n ? '当前没有断货 SKU' : empty,
        entries: () => out.map((r) => [skuNames.get(r), '0', fmt(+r.inboundQty), fmt(+r.recommended)]),
      },
      {
        label: '库龄超过 60 天占比',
        value: percent(slow, stock),
        formula: '库龄 61 天及以上的件数 ÷ 同一库龄快照中有完整分段的库存件数。',
        source: `有完整分段的 SKU 为 ${tracked.length} / ${n}。缺分段的 SKU 不计入分子和分母。`,
        headings: ['SKU', '超过 60 天', '库龄总件数', '滞销率'],
        empty,
        entries: () => [...rows].sort((a, b) => (+b.slowUnits || 0) - (+a.slowUnits || 0)).map((r) =>
          tracked.includes(r)
            ? [skuNames.get(r), fmt(+r.slowUnits), fmt(+r.agedUnits), percent(+r.slowUnits, +r.agedUnits)]
            : [skuNames.get(r), '—', '—', '缺库龄']
        ),
      },
      {
        label: '本地 30 天库存周转率',
        value: turns(sales, avg),
        formula: '近 30 天销量 ÷ 同期日均可售库存。缺少任一天快照或平均可售为 0 时不计算。',
        source: start && end ? `${start} 至 ${end} · 覆盖 ${coverage} / 30 天。` : '缺少匹配的 30 天销量窗口。',
        headings: ['库存日期', '可售合计（件）'],
        empty: '没有可用的销量窗口或正品 SKU',
        entries: () => (start && n ? daily.map((qty, i) => [
          new Date(Date.parse(`${start}T00:00:00Z`) + 86400000 * i).toISOString().slice(0, 10),
          qty === null ? '缺快照' : fmt(qty),
        ]) : []),
      },
    ];

    const sortedShip = [...rows].sort((a, b) =>
      Number(+b.fbaShip > 0) - Number(+a.fbaShip > 0)
      || (a.fbaShipDate || '9999').localeCompare(b.fbaShipDate || '9999')
      || (Number(b.fbaShip || -1) - Number(a.fbaShip || -1))
    );
    const sortedExcess = [...rows].sort((a, b) => Number(b.fbaExcess || -1) - Number(a.fbaExcess || -1));
    const planned = official.ship.filter((r) => +r.fbaShip > 0);
    const firstDate = planned.map((r) => r.fbaShipDate).filter(Boolean).sort()[0];
    const amzMetrics = [
      {
        label: '日常补货 · 建议发货',
        value: official.ship.length ? `${planned.length} SKU` : '—',
        note: official.ship.length ? (firstDate ? `最早建议 ${firstDate} 发货 · ${official.ship.length}/${n} 有数据` : '目前无需发往 FBA') : '缺少建议发货量',
        formula: '按亚马逊库存规划报告的建议发货日期排序。先核对在途与国内现货，再决定发往 FBA 的数量。',
        source: `${reportDate ? `FBA 库存报告 ${reportDate} · ` : ''}${official.ship.length} / ${n} 个 SKU 有数据。`,
        headings: ['SKU', 'FBA 状态', '建议发货', '发货日期'],
        empty,
        entries: () => sortedShip.map((r) => [skuNames.get(r), healthLabel(r), units(r.fbaShip, ' 件'), r.fbaShipDate || '—']),
      },
      {
        label: '清库存 · 预估冗余',
        value: official.excess.length ? `${fmt(sum(official.excess, 'fbaExcess'))} 件` : '—',
        note: official.excess.length ? `${official.excess.filter((r) => +r.fbaExcess > 0).length} 个 SKU 有冗余 · ${official.excess.length}/${n} 有数据` : '缺少预估冗余件数',
        formula: '按亚马逊预估冗余件数从高到低排列（综合未来 90 天需求、持有成本及移除成本）。',
        source: `${reportDate ? `FBA 库存报告 ${reportDate} · ` : ''}${official.excess.length} / ${n} 个 SKU 有数据。`,
        headings: ['SKU', 'FBA 状态', '预估冗余', '90 天售出率'],
        empty,
        entries: () => sortedExcess.map((r) => [skuNames.get(r), healthLabel(r), units(r.fbaExcess, ' 件'), sellRate(r)]),
      },
      {
        label: '看周转 · 90 天售出率',
        value: official.sales.length ? `${rows.length > 1 ? '最低 ' : ''}${sellRate(official.sales[0])}` : '—',
        note: official.sales.length ? `${skuNames.get(official.sales[0])} · ${official.sales.length}/${n} 有数据` : '缺少有效售出率',
        formula: '近 90 天售出且已发货件数 ÷ 同期四个库存快照（今天及 30/60/90 天前）平均值。数值越低周转越慢。',
        source: `${reportDate ? `FBA 库存报告 ${reportDate} · ` : ''}逐 SKU 展示报告原值，不取简单平均。`,
        headings: ['SKU', '90 天发货', '预估冗余', '90 天售出率'],
        empty,
        entries: () => [...official.sales, ...rows.filter((r) => r.fbaTurns === '')].map((r) => [
          skuNames.get(r), units(r.fbaShipped, ' 件'), units(r.fbaExcess, ' 件'), sellRate(r),
        ]),
      },
    ];

    ratesEl.replaceChildren();
    amzMetrics.forEach((metric, index) => {
      const box = el('div');
      const btn = el('button');
      btn.type = 'button';
      btn.setAttribute('aria-haspopup', 'dialog');
      btn.append(el('span', '', metric.label), el('b', '', metric.value), el('small', '', n ? metric.note : '无匹配正品'));
      btn.addEventListener('click', () => {
        const switches = rateDialog.querySelectorAll('.stock-compare button');
        const pick = (choice) => {
          switches.forEach((node, i) => node.setAttribute('aria-pressed', String(i === choice)));
          showRateModal(choice ? localMetrics[index] : metric);
        };
        switches.forEach((node, i) => { node.onclick = () => pick(i); });
        pick(0);
        rateDialog.showModal();
      });
      box.append(btn);
      ratesEl.append(box);
    });
  }

  function renderOverviewBoard() {
    if (board.hidden) {
      lastBoardSignature = null;
      return;
    }
    const rows = inventoryRows.filter((r) => !r.hidden && r.dataset.zero !== '1').map((r) => r.dataset);
    const sig = `${rows.map((r) => r.sku).join('|')}#${forecastDays.value}#${inventoryBody.dataset.asOf}`;
    if (sig === lastBoardSignature) return;
    lastBoardSignature = sig;

    const n = rows.length;
    const count = (fn) => rows.filter(fn).length;
    const rated = count((r) => HEALTH_MAP.has(r.fbaHealth));
    const ship = rows.filter((r) => r.fbaShip !== '');
    const excess = rows.filter((r) => r.fbaExcess !== '');
    const sales = rows.filter((r) => r.fbaTurns !== '').sort((a, b) => Number(a.fbaTurns) - Number(b.fbaTurns));

    renderKpis(rows, rated, ship, excess, sales);
    renderRates(rows, { ship, excess, sales });

    const values = [...HEALTH_MAP.keys()].map((k) => count((r) => r.fbaHealth === k)).concat(n - rated);
    board.querySelector('.stock-report-date').textContent = rows.find((r) => r.fbaDate)?.fbaDate || '暂无报告';
    const parts = HEALTH_NAMES.map((label, i) => ({ label, value: values[i], color: HEALTH_COLORS[i] }));
    const ring = board.querySelector('.stock-ring');
    window.StockVisuals.dispose(ring);
    ring.querySelector('span').replaceChildren(el('b', '', String(n)), document.createTextNode('正品 SKU'));
    const keyBox = board.querySelector('.stock-key');
    keyBox.replaceChildren();
    for (const p of parts) {
      const line = el('div');
      const dot = el('i');
      dot.style.background = p.color;
      line.append(dot, document.createTextNode(p.label), el('b', '', String(p.value)), el('small', '', ratio(p.value, n)));
      keyBox.append(line);
    }
    window.StockVisuals.ring(ring.querySelector('canvas'), parts, ' 个 SKU');
    drawForecast(rows);
  }

  // RFC-4180 CSV parser & serializer (pure browser, zero upload)
  function parseCsv(text) {
    const clean = text.replace(/^\uFEFF/, '');
    const rows = [];
    let cur = [];
    let field = '';
    let inQuotes = false;
    for (let i = 0; i < clean.length; i += 1) {
      const ch = clean[i];
      if (inQuotes) {
        if (ch === '"' && clean[i + 1] === '"') {
          field += '"';
          i += 1;
        } else if (ch === '"') inQuotes = false;
        else field += ch;
      } else if (ch === '"') {
        inQuotes = true;
      } else if (ch === ',') {
        cur.push(field);
        field = '';
      } else if (ch === '\n' || ch === '\r') {
        if (ch === '\r' && clean[i + 1] === '\n') i += 1;
        cur.push(field);
        if (cur.some((cell) => cell.trim() !== '')) rows.push(cur);
        cur = [];
        field = '';
      } else {
        field += ch;
      }
    }
    cur.push(field);
    if (cur.some((cell) => cell.trim() !== '')) rows.push(cur);
    if (rows.length < 2) return [];
    const headers = rows[0].map((h) => h.trim());
    return rows.slice(1).map((cols) => {
      const obj = {};
      headers.forEach((h, idx) => { obj[h] = (cols[idx] ?? '').trim(); });
      return obj;
    });
  }

  function nearestZ(serviceLevel) {
    let best = Z_SCORES[3];
    let minDiff = Infinity;
    for (const [lvl, z] of Z_SCORES) {
      const diff = Math.abs(lvl - serviceLevel);
      if (diff < minDiff) {
        minDiff = diff;
        best = z;
      }
    }
    return best;
  }

  function roundOrder(qty, moq, casePack) {
    if (qty <= 0) return 0;
    const pack = Math.max(1, casePack || 1);
    return Math.ceil(Math.max(qty, moq || 1) / pack) * pack;
  }

  function addDaysIso(iso, days) {
    const dt = new Date(`${iso}T00:00:00Z`);
    dt.setUTCDate(dt.getUTCDate() + days);
    return dt.toISOString().slice(0, 10);
  }

  function computeFromCsvRecords(records, fileName) {
    const asOf = new Date().toISOString().slice(0, 10);
    const toNum = (v, fb = 0) => (v === '' || v == null || Number.isNaN(Number(v)) ? fb : Number(v));
    const toInt = (v, fb = 0) => Math.trunc(toNum(v, fb));
    const rows = [];

    for (const r of records) {
      const sku = String(r.seller_sku || '').trim();
      if (!sku) continue;
      const fulfillable = toInt(r.fulfillable);
      const reserved = toInt(r.reserved);
      const inbound = toInt(r.inbound_working) + toInt(r.inbound_shipped) + toInt(r.inbound_receiving) + toInt(r.inbound);
      const unfulfillable = toInt(r.unfulfillable);
      let sales30 = toInt(r.sales_30d);
      let mean = toNum(r.avg_daily_sales, sales30 ? sales30 / 30 : 0);
      let stddev = toNum(r.daily_sales_stddev, 0);
      if (r.daily_sales_30d) {
        const series = String(r.daily_sales_30d).split(',').map((s) => toInt(s.trim())).filter((n) => !Number.isNaN(n));
        if (series.length) {
          sales30 = series.reduce((a, b) => a + b, 0);
          mean = sales30 / series.length;
          const variance = series.reduce((a, b) => a + (b - mean) ** 2, 0) / series.length;
          stddev = Math.sqrt(variance);
        }
      }

      const lead = toInt(r.lead_time_days, 45);
      const cover = toInt(r.target_cover_days, 60);
      const safeDays = toInt(r.safety_stock_days, 7);
      const svc = toNum(r.service_level, 0.95);
      const moq = Math.max(1, toInt(r.min_order_qty, 1));
      const pack = Math.max(1, toInt(r.case_pack, 1));
      const overDays = toInt(r.overstock_days, 180);

      const age0 = toInt(r.age_0_90);
      const age61 = r.age_61_90 !== '' && r.age_61_90 != null ? toInt(r.age_61_90) : null;
      const age91 = toInt(r.age_91_180);
      const age181 = toInt(r.age_181_270);
      const age271 = toInt(r.age_271_365);
      const age365 = toInt(r.age_365_plus);
      const age181Plus = age181 + age271 + age365;
      const age91Plus = age91 + age181Plus;
      const ageHas = toInt(r.age_has_data, (age0 + age91Plus > 0) ? 1 : 0);
      const storageType = String(r.storage_type || '').trim();
      const vol = toNum(r.item_volume_cuft);
      const rates = storageType.toLowerCase().includes('oversize')
        ? US_RATES.oversize
        : storageType.toLowerCase().includes('standard') ? US_RATES.standard : null;

      let status = 'HEALTHY';
      let statusZh = STATUS_ZH.HEALTHY;
      let reason = '';
      let action = '';
      let onHandCover = mean > 0 ? fulfillable / mean : null;
      let posCover = mean > 0 ? (fulfillable + inbound) / mean : null;
      let stockoutDate = onHandCover !== null ? addDaysIso(asOf, Math.max(0, Math.floor(onHandCover))) : '';
      let latestDate = stockoutDate ? addDaysIso(stockoutDate, -lead) : '';
      let safetyStock = 0;
      let rop = 0;
      let recQty = 0;
      const activeAny = fulfillable || inbound || reserved || unfulfillable || sales30;

      if (!activeAny) {
        status = 'INACTIVE';
        statusZh = STATUS_ZH.INACTIVE;
        reason = '库存与近30天已采销量均为0。';
        action = '归档留查。';
        onHandCover = null; posCover = null; stockoutDate = ''; latestDate = '';
      } else if (isResaleSku(sku)) {
        status = 'RESALE';
        statusZh = STATUS_ZH.RESALE;
        reason = 'FBA 退货分级重售，不参与工厂补货计算。';
        action = '自然售罄或按库龄清理。';
        onHandCover = null; posCover = null; stockoutDate = ''; latestDate = '';
      } else {
        const position = fulfillable + inbound;
        safetyStock = Math.ceil(Math.max(nearestZ(svc) * stddev * Math.sqrt(lead), mean * safeDays));
        rop = Math.ceil(mean * lead + safetyStock);
        const target = mean * (lead + cover) + safetyStock;
        recQty = roundOrder(target - position, moq, pack);
        const shortCover = onHandCover !== null && onHandCover <= lead;
        if (mean > 0 && fulfillable <= 0 && inbound === 0) {
          status = 'OUT_OF_STOCK'; reason = '近30天有销量，当前可售为0且无在途。'; action = '立即下单或发货补货。';
        } else if (mean > 0 && fulfillable <= 0 && inbound > 0 && recQty === 0) {
          status = 'REPLENISHED_OOS'; reason = `当前可售为0，已有在途 ${inbound} 件，已达补货目标。`; action = '跟进接收上架。';
        } else if (mean > 0 && inbound > 0 && recQty > 0 && (shortCover || position <= rop)) {
          status = 'PARTIAL_REORDER'; reason = `已有在途 ${inbound} 件，按目标与装箱取整仍需 ${recQty} 件。`; action = `建议追补 ${recQty} 件。`;
        } else if (mean > 0 && fulfillable > 0 && shortCover && inbound === 0) {
          status = 'CRITICAL'; reason = `当前无在途，可售仅覆盖 ${onHandCover.toFixed(1)} 天，头程 ${lead} 天。`; action = '立即下单或评估加急头程。';
        } else if (mean > 0 && position <= rop) {
          status = 'REORDER'; reason = `有效库存位 ${position} 件，已触及补货点 ${rop} 件。`; action = `按建议量 ${recQty} 件安排备货。`;
        } else if (mean > 0 && inbound > 0 && shortCover && recQty === 0) {
          status = 'REPLENISHED'; reason = `可售覆盖 ${onHandCover.toFixed(1)} 天，计入在途后已达目标。`; action = '暂无需新下单，跟进在途到港。';
        } else if (mean === 0 && position > 0) {
          status = 'DEAD_STOCK'; reason = '近30天无销量，但仍有库存。'; action = '排查状态/价格/广告，制定清仓计划。';
        } else if (mean > 0 && posCover !== null && posCover >= overDays) {
          status = 'OVERSTOCK'; reason = `合计约覆盖 ${posCover.toFixed(0)} 天，超过 ${overDays} 天积压阈值。`; action = '暂停补货，分阶段消化库存。';
        } else {
          status = 'HEALTHY'; reason = `有效库存位 ${position} 件，高于补货点 ${rop} 件。`; action = recQty ? `可常规周期安排 ${recQty} 件。` : '维持当前节奏，持续监控。';
        }
        statusZh = STATUS_ZH[status];
      }

      const overdue = Boolean(HIGHLIGHT_STATUSES.urgent.includes(status) && latestDate && latestDate < asOf);
      rows.push({
        seller_sku: sku,
        asin: r.asin || '',
        fn_sku: r.fn_sku || '',
        product_name: r.product_name || sku,
        model: r.model || sku,
        category: r.category || 'main',
        color: r.color || '',
        status,
        status_zh: statusZh,
        sales_30d: sales30,
        avg_daily_sales: Number(mean.toFixed(3)),
        daily_sales_stddev: Number(stddev.toFixed(3)),
        fulfillable,
        reserved,
        inbound,
        unfulfillable,
        on_hand_cover_days: onHandCover == null ? null : Number(onHandCover.toFixed(1)),
        position_cover_days: posCover == null ? null : Number(posCover.toFixed(1)),
        safety_stock: safetyStock,
        reorder_point: rop,
        projected_stockout_date: stockoutDate,
        latest_reorder_date: latestDate,
        recommended_order_qty: recQty,
        lead_time_days: lead,
        target_cover_days: cover,
        reason,
        action,
        shipped_untracked: 0,
        effective_inbound: inbound,
        stockout_gap_days: 0,
        next_eta_date: '',
        inbound_batches_summary: '',
        domestic_stock: toInt(r.domestic_stock),
        domestic_breakdown: r.domestic_breakdown || '',
        factory_pending: toInt(r.factory_pending),
        factory_due_date: r.factory_due_date || '',
        age_snapshot_date: r.age_snapshot_date || '',
        age_has_data: ageHas,
        age_0_90: age0,
        age_61_90: age61,
        age_91_180: age91,
        age_181_270: age181,
        age_271_365: age271,
        age_365_plus: age365,
        age_181_plus: age181Plus,
        age_91_plus: age91Plus,
        slow_units: ageHas && age61 !== null ? age61 + age91Plus : null,
        aged_units: ageHas && age61 !== null ? age0 + age91Plus : null,
        estimated_ais_usd: toNum(r.estimated_ais_usd),
        estimated_storage_cost_next_month: toNum(r.estimated_storage_cost_next_month),
        estimated_excess_qty: toInt(r.estimated_excess_qty),
        item_volume_cuft: vol,
        storage_type: storageType,
        unit_storage_offpeak_usd: vol > 0 && rates ? Number((vol * rates[0]).toFixed(4)) : 0,
        unit_storage_peak_usd: vol > 0 && rates ? Number((vol * rates[1]).toFixed(4)) : 0,
        fba_health_status: r.fba_health_status || '',
        fba_sell_through: r.fba_sell_through === '' || r.fba_sell_through == null ? null : toNum(r.fba_sell_through),
        fba_reported_excess: r.estimated_excess_qty === '' || r.estimated_excess_qty == null ? null : toInt(r.estimated_excess_qty),
        fba_ship_in_qty: r.fba_recommended_ship_in_qty === '' || r.fba_recommended_ship_in_qty == null ? null : toInt(r.fba_recommended_ship_in_qty),
        fba_ship_in_date: r.fba_recommended_ship_in_date || '',
        fba_shipped_90d: r.fba_shipped_90d === '' || r.fba_shipped_90d == null ? null : toInt(r.fba_shipped_90d),
        fba_report_date: r.age_snapshot_date || '',
        daily_fulfillable_30d: r.daily_fulfillable_30d || '',
        overdue,
      });
    }

    rows.sort((a, b) =>
      (SEVERITY[a.status] ?? 99) - (SEVERITY[b.status] ?? 99)
      || (a.position_cover_days ?? 1e9) - (b.position_cover_days ?? 1e9)
      || a.seller_sku.localeCompare(b.seller_sku)
    );
    return {
      meta: {
        title: '亚马逊库存与补货诊断（本地 CSV 导入）',
        is_demo: false,
        as_of: asOf,
        sales_window_start: addDaysIso(asOf, -30),
        sales_window_end: addDaysIso(asOf, -1),
        source: `本地 CSV（${fileName}）· 纯浏览器离线解析，未上传服务器`,
      },
      rows,
      dispatch_batches: [],
    };
  }

  function downloadFile(filename, content, mime = 'text/csv;charset=utf-8;') {
    const blob = new Blob([`\uFEFF${content}`], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function csvCell(v) {
    const s = String(v ?? '');
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  }

  // Wire events
  btnLayout.addEventListener('click', () => setCompact(!tableWrap.classList.contains('stock-compact')));
  btnFold.addEventListener('click', () => {
    board.hidden = !board.hidden;
    btnFold.setAttribute('aria-expanded', String(!board.hidden));
    btnFold.textContent = board.hidden ? '展开概览' : '收起概览';
    if (!board.hidden) renderOverviewBoard();
  });
  btnExpand.addEventListener('click', () => {
    const shown = inventoryRows.filter((r) => !r.hidden);
    const openAll = !shown.every((r) => r.classList.contains('stock-open'));
    shown.forEach((r) => setRowOpen(r, openAll));
    syncExpandButton();
  });
  btnIncoming.addEventListener('click', () => {
    inventoryFilter.value = inventoryFilter.value === 'inbound' ? '' : 'inbound';
    applyFilters();
  });
  btnAbnormal.addEventListener('click', () => {
    abnormalFilter.checked = !abnormalFilter.checked;
    applyFilters();
  });
  urgentCard.addEventListener('click', () => {
    selectGroup(onlyHighlighted && selectedHighlight === 'urgent' ? '' : 'urgent');
    toolbar.scrollIntoView({ block: 'start' });
  });
  forecastDays.addEventListener('change', () => renderOverviewBoard());

  highlightPrev.addEventListener('click', () => scrollToHighlighted(highlightIndex - 1, true));
  highlightNext.addEventListener('click', () => scrollToHighlighted(highlightIndex + 1, true));
  highlightOnlyBtn.addEventListener('click', () => {
    if (!selectedHighlight) return;
    onlyHighlighted = !onlyHighlighted;
    applyFilters();
    scrollToHighlighted(0, false);
  });

  [categoryFilter, modelFilter, searchFilter, statusFilter, orderFilter, inventoryFilter, ageFilter, abnormalFilter, includeInactive, sortFilter]
    .forEach((ctrl) => ctrl.addEventListener(ctrl === searchFilter ? 'input' : 'change', applyFilters));
  sortDirection.addEventListener('click', () => {
    const toDesc = sortDirection.dataset.direction === 'asc';
    sortDirection.dataset.direction = toDesc ? 'desc' : 'asc';
    sortDirection.textContent = toDesc ? '↓ 降序' : '↑ 升序';
    applyFilters();
  });
  includeResale.addEventListener('change', () => { resaleDetails.open = includeResale.checked; });
  resaleDetails.addEventListener('toggle', () => { includeResale.checked = resaleDetails.open; });
  resetFilters.addEventListener('click', clearAllFilters);
  clearEmptyFilters.addEventListener('click', clearAllFilters);
  clearCategoryScope.addEventListener('click', () => {
    categoryFilter.value = '';
    modelFilter.value = '';
    applyFilters();
  });

  // CSV actions
  btnImportCsv.addEventListener('click', () => csvFileInput.click());
  csvFileInput.addEventListener('change', async () => {
    const file = csvFileInput.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const records = parseCsv(text);
      if (!records.length) {
        showToast('CSV 为空或缺少表头');
        return;
      }
      renderBundle(computeFromCsvRecords(records, file.name));
      showToast(`已导入 ${records.length} 条记录并在本地完成重算`);
    } catch {
      showToast('CSV 解析失败，请确认使用 UTF-8 编码与模板表头');
    } finally {
      csvFileInput.value = '';
    }
  });
  btnResetDemo.addEventListener('click', () => {
    clearAllFilters();
    renderBundle(initialBundle);
    showToast('已恢复脱敏示例数据');
  });
  btnExportCsv.addEventListener('click', () => {
    const visibleSkus = new Set(inventoryRows.filter((r) => !r.hidden).map((r) => skuNames.get(r.dataset)));
    const rows = (activeBundle.rows || []).filter((r) => visibleSkus.has(r.seller_sku));
    if (!rows.length) {
      showToast('当前无可见 SKU 可导出');
      return;
    }
    const headers = Object.keys(rows[0]);
    const lines = [headers.join(','), ...rows.map((r) => headers.map((h) => csvCell(r[h])).join(','))];
    downloadFile(`replenishment_export_${activeBundle.meta?.as_of || 'latest'}.csv`, lines.join('\r\n'));
    showToast(`已导出 ${rows.length} 条 SKU 明细`);
  });
  btnDownloadTpl.addEventListener('click', () => {
    const header = 'seller_sku,asin,fn_sku,product_name,model,category,color,fulfillable,reserved,inbound_working,inbound_shipped,inbound_receiving,unfulfillable,sales_30d,avg_daily_sales,daily_sales_stddev,age_snapshot_date,age_has_data,age_0_90,age_61_90,age_91_180,age_181_270,age_271_365,age_365_plus,estimated_ais_usd,estimated_storage_cost_next_month,estimated_excess_qty,item_volume_cuft,storage_type,fba_health_status,fba_sell_through,fba_recommended_ship_in_qty,fba_recommended_ship_in_date,fba_shipped_90d,domestic_stock,domestic_breakdown,factory_pending,factory_due_date,lead_time_days,target_cover_days,safety_stock_days,service_level,min_order_qty,case_pack,overstock_days,recent_shipment_grace_days,daily_sales_30d';
    const sample1 = 'DEMO-SKU-01,B00EXAMPLE1,X00EXAMPLE1,Sample Product Black,M-100,main,黑色,22,10,0,0,0,0,98,3.267,1.41,2026-12-20,1,22,4,0,0,0,0,0,18.4,0,0.28,Standard,Low stock,2.45,180,2026-12-22,260,120,主仓 80 · 备仓 40,200,2027-01-18,45,60,7,0.95,50,10,180,21,"3,4,2,5,3,1,4,3,4,2,3,5,4,2,3,4,1,5,3,4,2,3,4,5,3,2,4,3,4,3"';
    const sample2 = 'DEMO-SKU-02,B00EXAMPLE2,X00EXAMPLE2,Sample Accessory Grey,A-200,accessory,灰色,260,4,0,0,0,0,0,0,0,2026-12-20,1,60,20,80,75,35,10,48.6,92.15,210,0.22,Standard,Excess,0.08,0,,12,0,,0,,45,60,7,0.95,20,20,180,21,"0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0"';
    downloadFile('inventory_import_template.csv', [header, sample1, sample2].join('\r\n'));
    showToast('已下载 CSV 导入模板');
  });

  // Dialogs
  rateDialogClose.addEventListener('click', () => rateDialog.close());
  btnOpenGuide.addEventListener('click', () => guideDialog.showModal());
  guideClose.addEventListener('click', () => guideDialog.close());
  for (const dialog of [rateDialog, guideDialog]) {
    dialog.addEventListener('click', (e) => {
      if (e.target !== dialog) return;
      const r = dialog.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) dialog.close();
    });
  }
  const guideTabs = guideDialog.querySelectorAll('[role="tab"]');
  const guidePanels = guideDialog.querySelectorAll('[data-panel]');
  for (const tab of guideTabs) {
    tab.addEventListener('click', () => {
      guideTabs.forEach((t) => t.setAttribute('aria-selected', String(t === tab)));
      guidePanels.forEach((p) => { p.hidden = p.dataset.panel !== tab.dataset.tab; });
    });
  }

  // Boot
  populateStatusFilter();
  buildStatusTabs();
  setCompact(true);
  renderBundle(initialBundle);
})();
