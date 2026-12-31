// Each dashboard owns its chart choices, SVG identifiers and resize observers.
function createAdminCharts({ element, format, names }) {
  const { numeric } = adminReportData;
  const chartDisposers = new Set();
  const chartCleanup = new WeakMap();
  const chartChoices = new Map();
  let chartSequence = 0;

  function svgElement(tag, attributes, text) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function trendChart(rows, columns) {
    const measured = row => columns.some(column => numeric(row[column.key]));
    const lastMeasured = rows.findLastIndex(measured);
    if (lastMeasured < 0) return null;
    const title = columns.map(c => "Daily " + c.label.toLowerCase()).join(" and ");
    const figure = element("figure", undefined, "analytics-chart analytics-trend");
    const caption = element("figcaption");
    const series = adminReportData.trendSeries(rows, columns).map(column => {
      const { side } = column;
      const label = element("span", "Daily " + column.label.toLowerCase(), "axis-title");
      label.dataset.side = side;
      caption.append(label);
      const marker = svgElement("circle", { r: 5, class: "analytics-selected", "data-side": side, visibility: "hidden" });
      return { ...column, marker };
    });
    const dateKey = Object.keys(rows[0])[0];
    const plot = element("div", undefined, "analytics-plot");
    plot.tabIndex = 0;
    plot.setAttribute("role", "group");
    plot.setAttribute("aria-label", title + " interactive chart");
    const hint = element("p", "Use arrow keys, Home or End to inspect values. Escape closes the tooltip.", "analytics-sr-only");
    hint.id = `analytics-chart-hint-${++chartSequence}`;
    plot.setAttribute("aria-describedby", hint.id);
    const svg = svgElement("svg", { "aria-hidden": "true", preserveAspectRatio: "none" });
    const tooltip = element("div", undefined, "analytics-tooltip");
    tooltip.hidden = true;
    tooltip.setAttribute("role", "tooltip");
    const announcement = element("span", undefined, "analytics-sr-only");
    announcement.setAttribute("aria-live", "polite");
    announcement.setAttribute("aria-atomic", "true");
    plot.append(svg, tooltip, announcement);
    figure.append(caption, plot, hint);
    let viewWidth = 540, width, left, index = lastMeasured;
    const top = 16, height = 278;
    let crosshair;
    let focused = false, pinned = false;
    const xFor = i => left + (rows.length > 1 ? i / (rows.length - 1) : 0.5) * width;
    const yFor = (row, c) => top + height * (1 - Number(row[c.key]) / c.maximum);
    function dayLabel(day, full = false) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return day;
      return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", ...(full ? { year: "numeric" } : {}),
        timeZone: "UTC" }).format(new Date(`${day}T00:00:00Z`));
    }
    function hide() {
      tooltip.hidden = true;
      crosshair.setAttribute("visibility", "hidden");
      for (const c of series) c.marker.setAttribute("visibility", "hidden");
    }
    function show(next, announce = false) {
      index = Math.max(0, Math.min(rows.length - 1, next));
      const row = rows[index], x = xFor(index);
      tooltip.replaceChildren(element("span", dayLabel(row[dateKey], true), "analytics-tooltip-date"));
      tooltip.hidden = false;
      crosshair.setAttribute("x1", x); crosshair.setAttribute("x2", x);
      crosshair.setAttribute("visibility", "visible");
      const spoken = [row[dateKey]];
      for (const c of series) {
        const hasValue = numeric(row[c.key]);
        const value = format(row[c.key], c.format);
        const line = element("div", undefined, "tooltip-row");
        line.dataset.side = c.side;
        line.append(element("strong", value), element("span", "Daily " + c.label.toLowerCase()));
        tooltip.append(line);
        spoken.push(c.label + " " + value);
        c.marker.setAttribute("visibility", hasValue ? "visible" : "hidden");
        if (hasValue) { c.marker.setAttribute("cx", x); c.marker.setAttribute("cy", yFor(row, c)); }
      }
      if (!measured(row)) tooltip.append(element("span", "No data for this day"));
      const tooltipWidth = tooltip.getBoundingClientRect().width || 180;
      tooltip.style.left = `${Math.max(4, Math.min(viewWidth - tooltipWidth - 4, x - tooltipWidth / 2))}px`;
      if (announce) announcement.textContent = spoken.join(". ");
    }
    function tick(c, value) {
      if (c.format === "seconds") {
        const unit = c.maximum >= 3600 ? 3600 : c.maximum >= 60 ? 60 : 1;
        return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(value / unit)} ${unit === 3600 ? "hr" : unit === 60 ? "min" : "sec"}`;
      }
      if (c.format === "number" && c.maximum >= 10000) return new Intl.NumberFormat(undefined,
        { notation: "compact", maximumFractionDigits: 1 }).format(value);
      return format(value, c.format);
    }
    function draw() {
      const measuredWidth = plot.getBoundingClientRect().width;
      if (measuredWidth > 0) viewWidth = Math.max(200, measuredWidth);
      left = viewWidth < 450 ? 48 : 62;
      width = viewWidth - left - (series.length > 1 ? left : 16);
      svg.setAttribute("viewBox", `0 0 ${viewWidth} 344`);
      svg.replaceChildren();
      for (const fraction of [0, 0.25, 0.5, 0.75, 1]) {
        const y = top + height * (1 - fraction);
        svg.append(svgElement("line", { x1: left, x2: left + width, y1: y, y2: y, class: "analytics-gridline" }));
      }
      for (const c of series) {
        const right = c.side === "right";
        const steps = c.format === "number" ? Math.min(4, c.maximum) : 4;
        for (let n = 0; n <= steps; n++) {
          const raw = c.maximum * n / steps;
          const value = c.format === "number" ? Math.round(raw) : raw;
          svg.append(svgElement("text", { x: right ? left + width + 7 : left - 7,
            y: top + height * (1 - value / c.maximum) + 4, "text-anchor": right ? "start" : "end",
            class: "analytics-axis", "data-side": c.side }, tick(c, value)));
        }
        let segment = [];
        function flush() {
          if (!segment.length) return;
          svg.append(svgElement("polyline", { points: segment.join(" "), class: "analytics-line", "data-side": c.side }));
          segment = [];
        }
        rows.forEach((row, i) => {
          if (!numeric(row[c.key])) { flush(); return; }
          const x = xFor(i), y = yFor(row, c);
          segment.push(`${x},${y}`);
          const isolated = !numeric(rows[i - 1]?.[c.key]) && !numeric(rows[i + 1]?.[c.key]);
          svg.append(svgElement("circle", { cx: x, cy: y, r: isolated || rows.length < 10 ? 3 : 1,
            class: "analytics-point", "data-side": c.side }));
        });
        flush();
      }
      const intervals = Math.min(rows.length - 1, Math.max(1, Math.floor(width / 96)));
      for (let n = 0; n <= intervals; n++) {
        const i = intervals ? Math.round(n * (rows.length - 1) / intervals) : 0;
        svg.append(svgElement("text", { x: xFor(i), y: 324, "text-anchor": !intervals ? "middle" : !n ? "start" : n === intervals ? "end" : "middle",
          class: "analytics-axis" }, dayLabel(rows[i][dateKey])));
      }
      crosshair = svgElement("line", { y1: top, y2: top + height, class: "analytics-crosshair", visibility: "hidden" });
      svg.append(crosshair, ...series.map(c => c.marker));
      if (!tooltip.hidden) show(index);
    }
    function pointAt(event) {
      const bounds = svg.getBoundingClientRect();
      if (!bounds.width) return;
      const x = (event.clientX - bounds.left) * viewWidth / bounds.width;
      if (x < left || x > left + width) { if (!focused && !pinned) hide(); return; }
      show(rows.length > 1 ? Math.round((x - left) / width * (rows.length - 1)) : 0);
    }
    plot.addEventListener("pointermove", pointAt);
    plot.addEventListener("pointerdown", event => { pinned = event.pointerType !== "mouse"; pointAt(event); });
    plot.addEventListener("pointerleave", () => { if (!focused && !pinned) hide(); });
    plot.addEventListener("focus", () => { focused = true; show(index, true); });
    plot.addEventListener("blur", () => { focused = pinned = false; hide(); });
    plot.addEventListener("keydown", event => {
      if (event.key === "Escape") { pinned = false; hide(); return; }
      const next = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: rows.length - 1 }[event.key];
      if (next === undefined) return;
      event.preventDefault(); show(next, true);
    });
    draw();
    if (typeof ResizeObserver === "function") {
      const observer = new ResizeObserver(draw);
      observer.observe(plot);
      const dispose = () => { observer.disconnect(); chartDisposers.delete(dispose); };
      chartDisposers.add(dispose);
      chartCleanup.set(figure, dispose);
    }
    return figure;
  }

  function dailyCharts(report, provider, metrics) {
    const group = element("div", undefined, "analytics-daily");
    const options = report.columns.filter(c => c.format !== "text" && c.key !== "cumulative");
    if (!report.rows.length || !options.length) return group;
    const controls = element("div", undefined, "analytics-chart-controls");
    const plots = element("div", undefined, "analytics-trends");
    const choiceKey = `${provider}:${report.title}`;
    const find = key => options.find(c => c.key === key);
    const defaults = { goatcounter: ["sessions", "pageviews"], "search-console": ["clicks", "impressions"],
      custom: [report.series?.[0] || options[0].key, "bracket_saved"] };
    let selected = (chartChoices.get(choiceKey) || defaults[provider]).filter(find);
    if (!selected.length) selected = [options[0].key];
    const cards = new Map();
    const selects = [];
    let currentChart;
    function draw() {
      if (currentChart) chartCleanup.get(currentChart)?.();
      if (provider !== "custom") selected.sort((a, b) => options.indexOf(find(a)) - options.indexOf(find(b)));
      chartChoices.set(choiceKey, selected);
      for (const [key, card] of cards) {
        const index = selected.indexOf(key);
        card.setAttribute("aria-pressed", String(index >= 0));
        card.dataset.side = ["left", "right"][index] || "";
        card.setAttribute("aria-disabled", String(index === 0 && selected.length === 1));
      }
      selects.forEach((select, i) => { select.value = selected[i] || ""; });
      currentChart = trendChart(report.rows, selected.map(find));
      plots.replaceChildren(currentChart || element("p", "No measured days for these metrics.", "analytics-empty"));
    }
    if (provider === "custom") {
      for (const i of options.length > 1 ? [0, 1] : [0]) {
        const label = element("label", i ? "Compare with" : "Metric", "analytics-chart-choice");
        const select = element("select");
        select.setAttribute("aria-label", i ? "Compare activity with" : `Daily metric for ${names[provider]}`);
        if (i) {
          const none = element("option", "None");
          none.value = "";
          select.append(none);
        }
        for (const c of options) {
          const option = element("option", c.label);
          option.value = c.key;
          select.append(option);
        }
        select.addEventListener("change", () => {
          selected[i] = select.value;
          selected = [...new Set(selected.filter(Boolean))];
          draw();
        });
        selects.push(select);
        label.append(select);
        controls.append(label);
      }
    } else {
      controls.className += " metric-strip";
      for (const c of options) {
        const metric = metrics.find(m => m.label === (c.key === "sessions" ? "Distinct visitors / sessions" : c.label));
        const card = element("button", undefined, "metric-card");
        card.type = "button";
        card.append(element("span", c.label));
        if (metric) card.append(element("strong", format(metric.value, metric.format)));
        card.addEventListener("click", () => {
          if (selected.includes(c.key)) {
            if (selected.length === 1) return;
            selected = selected.filter(key => key !== c.key);
          } else selected = [...selected.slice(0, 1), c.key];
          draw();
        });
        cards.set(c.key, card);
        controls.append(card);
      }
      for (const metric of metrics.filter(m => m.label === "Average session duration")) {
        const card = element("div", undefined, "metric-card");
        card.append(element("span", metric.label), element("strong", format(metric.value, metric.format)));
        controls.append(card);
      }
    }
    group.append(controls, plots);
    const tip = provider === "custom" ? "" : "Select up to two metrics. ";
    group.append(element("p", tip + "Gaps indicate missing data.", "analytics-chart-note"));
    draw();
    return group;
  }

  function tableChart(report) {
    const counts = adminReportData.pageCounts(report);
    if (!counts) return null;
    const { label, count, rows, total } = counts;
    const figure = element("figure", undefined, "analytics-chart analytics-pie");
    figure.append(element("figcaption", report.title));
    if (!total) {
      figure.append(element("p", rows.length ? "No visits recorded for this range." : "No data reported for this range.", "analytics-empty"));
      return figure;
    }
    const layout = element("div", undefined, "analytics-pie-layout");
    const plot = element("div", undefined, "analytics-pie-plot");
    const svg = svgElement("svg", { viewBox: "0 0 240 240", "aria-hidden": "true" });
    const legend = element("ul", undefined, "analytics-pie-legend");
    const hint = "Hover or tap a slice, or focus a page for details.";
    const readout = element("p", hint, "analytics-pie-readout");
    readout.setAttribute("role", "status");
    const colors = ["var(--analytics-daily)", "var(--analytics-total)", "var(--red)", "var(--gold)",
      "#8a5e9b", "#568e99", "#c78348", "#8b7f67", "#ab6281", "#7589ad", "#82994e", "#777777"];
    const slices = [];
    let angle = -Math.PI / 2;
    const pageName = path => {
      const specific = /^\/(nfl|nba)\/(picks|leaderboard|scoring)$/.exec(path);
      if (specific) return `${specific[1].toUpperCase()} ${specific[2]}`;
      if (/^\/(picks|leaderboard|scoring)(\.html)?$/.test(path)) return `${path} (sport not recorded)`;
      return path;
    };
    for (const [index, row] of rows.entries()) {
      const value = Number(row[count.key]);
      const share = value / total;
      const color = colors[index % colors.length];
      const page = pageName(row[label.key]);
      const description = `${page} · ${format(value)} ${count.label.toLowerCase()} · ${format(share, "percent")}`;
      let slice;
      if (share > 0) {
        const finish = angle + share * Math.PI * 2;
        const point = a => `${120 + 112 * Math.cos(a)},${120 + 112 * Math.sin(a)}`;
        slice = share === 1 ? svgElement("circle", { cx: 120, cy: 120, r: 112 }) :
          svgElement("path", { d: `M120,120 L${point(angle)} A112,112 0 ${share > 0.5 ? 1 : 0},1 ${point(finish)} Z` });
        slice.setAttribute("class", "analytics-pie-slice");
        slice.style.fill = color;
        slice.append(svgElement("title", {}, description));
        svg.append(slice);
        slices.push(slice);
        angle = finish;
      }
      const show = () => {
        for (const other of slices) other.style.opacity = other === slice || !slice ? "1" : "0.45";
        readout.textContent = description;
      };
      const reset = () => { for (const other of slices) other.style.opacity = "1"; readout.textContent = hint; };
      if (slice) {
        slice.addEventListener("pointerenter", show);
        slice.addEventListener("pointerleave", reset);
        slice.addEventListener("click", show);
      }
      const item = element("li");
      const button = element("button", undefined, "analytics-pie-key");
      button.type = "button";
      button.setAttribute("aria-label", description);
      const swatch = element("span", undefined, "analytics-pie-swatch");
      swatch.style.background = color;
      swatch.setAttribute("aria-hidden", "true");
      button.append(swatch, element("span", page, "analytics-pie-page"),
        element("strong", format(value)), element("span", format(share, "percent"), "analytics-pie-share"));
      button.addEventListener("focus", show);
      button.addEventListener("blur", reset);
      button.addEventListener("pointerenter", show);
      button.addEventListener("pointerleave", reset);
      button.addEventListener("click", show);
      item.append(button);
      legend.append(item);
    }
    plot.append(svg, readout);
    layout.append(plot, legend);
    figure.append(layout, element("p", `Counts and percentages cover the ${rows.length} returned pages; omitted pages are not included.`, "analytics-chart-note"));
    return figure;
  }

  function clear(resetChoices = false) {
    for (const dispose of chartDisposers) dispose();
    chartDisposers.clear();
    if (resetChoices) chartChoices.clear();
  }

  function disposeSection(section) {
    chartCleanup.get(section.querySelector(".analytics-trend"))?.();
  }

  return { dailyCharts, tableChart, clear, disposeSection };
}
