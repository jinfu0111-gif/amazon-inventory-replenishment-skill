// Lightweight Chart.js wrapper embedded directly into the offline HTML report.
window.StockVisuals = (() => {
  const fmt = (n) => Number(n).toLocaleString('zh-CN', { maximumFractionDigits: 1 });
  const font = { family: '"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif', size: 11 };

  const baseOptions = () => ({
    animation: false,
    responsive: true,
    maintainAspectRatio: false,
    plugins: {
      legend: { display: false },
      tooltip: {
        backgroundColor: '#192f2a',
        padding: 10,
        cornerRadius: 7,
        boxPadding: 4,
        titleFont: { ...font, size: 12 },
        bodyFont: { ...font, size: 12 },
        displayColors: true,
        callbacks: {
          label: (item) => `${item.dataset.label || item.label}  ${fmt(item.raw)}${item.dataset.unit || ' 件'}`,
        },
      },
    },
  });

  function dispose(root) {
    if (!root || typeof Chart === 'undefined') return;
    for (const canvas of root.querySelectorAll('canvas.stock-plot')) {
      Chart.getChart(canvas)?.destroy();
    }
  }

  function ring(canvas, parts, unit = ' 个 SKU') {
    const valid = parts.some((p) => p.value > 0) && parts.every((p) => Number.isFinite(p.value) && p.value >= 0);
    const data = valid ? parts : [{ label: '暂无分布', value: 1, color: '#e9eeeb' }];
    const config = baseOptions();
    if (!valid) config.plugins.tooltip.enabled = false;
    return new Chart(canvas, {
      type: 'doughnut',
      data: {
        labels: data.map((p) => p.label),
        datasets: [
          {
            data: data.map((p) => p.value),
            backgroundColor: data.map((p) => p.color),
            unit,
            borderColor: '#fff',
            borderWidth: valid && data.filter((p) => p.value > 0).length > 1 ? 2 : 0,
            hoverBorderWidth: 2,
          },
        ],
      },
      options: { ...config, cutout: '73%', layout: { padding: 2 } },
    });
  }

  function trend(canvas, labels, series, { caption, step = 1 } = {}) {
    const config = baseOptions();
    if (caption) config.plugins.tooltip.callbacks.title = (items) => caption(items[0].dataIndex);
    const ticks = { font, color: '#65766f', padding: 5 };
    const datasets = series.map(({ label, color, values, dashed = false }, idx) => ({
      data: values,
      label,
      borderColor: color,
      borderWidth: dashed ? 1.5 : 2.3,
      borderDash: dashed ? [6, 5] : [],
      pointRadius: (ctx) => (!dashed && ctx.dataIndex % step === 0 ? 2.8 : 0),
      pointBackgroundColor: '#fff',
      pointHoverRadius: 4,
      pointBorderWidth: 2,
      pointHitRadius: 8,
      fill: idx === 0,
      tension: 0,
      backgroundColor: ({ chart }) => {
        if (!chart.chartArea) return color;
        const gradient = chart.ctx.createLinearGradient(0, chart.chartArea.top, 0, chart.chartArea.bottom);
        gradient.addColorStop(0, `${color}42`);
        gradient.addColorStop(1, `${color}03`);
        return gradient;
      },
    }));
    return new Chart(canvas, {
      type: 'line',
      data: { labels, datasets },
      options: {
        ...config,
        interaction: { mode: 'index', intersect: false },
        scales: {
          x: {
            border: { display: false },
            grid: { display: false },
            ticks: {
              ...ticks,
              maxRotation: 0,
              autoSkip: false,
              callback: (_, i) => (i % step === 0 || i === labels.length - 1 ? labels[i] : ''),
            },
          },
          y: {
            beginAtZero: true,
            border: { display: false },
            ticks: { ...ticks, precision: 0, maxTicksLimit: 5 },
            grid: { color: '#e4ebe8', drawTicks: false },
          },
        },
      },
    });
  }

  return { ring, trend, dispose };
})();
