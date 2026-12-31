// Render provider panels with text nodes, keeping untrusted report values out of HTML.
function createAdminReports({ reports, order, tabs }) {
  const { numeric } = adminReportData;
  const names = { goatcounter: "Traffic", custom: "PredictPlayoffs activity", "search-console": "Google Search", seasons: "Season activity" };
  const coverage = {
    goatcounter: ["Dev traffic", "GoatCounter"],
    custom: ["Dev activity", "First-party AWS"],
    seasons: ["Dev seasons", "Saved brackets and group competition records"],
    "search-console": ["Production domain", "Google Search Console · predictplayoffs.com"],
  };
  const charts = createAdminCharts({ element, format, names });

  function clear(resetChoices = false) {
    charts.clear(resetChoices);
    reports.replaceChildren();
  }

  function setCoverage(production) {
    coverage.goatcounter = production ? ["Production traffic", "GoatCounter · production pages only"] : ["Dev traffic", "GoatCounter"];
    coverage.custom = [production ? "Production activity" : "Dev activity", "First-party AWS"];
    coverage.seasons = [production ? "Production seasons" : "Dev seasons", "Saved brackets and group competition records"];
  }

  function createSection(provider, selectedProvider) {
    const section = element("section", undefined, "analytics-provider");
    section.dataset.provider = provider;
    section.id = `analytics-panel-${provider}`;
    section.setAttribute("role", "tabpanel");
    section.setAttribute("aria-labelledby", `analytics-tab-${provider}`);
    section.tabIndex = 0;
    section.hidden = provider !== selectedProvider;
    section.append(element("h2", names[provider]), element("div", undefined, "analytics-skeleton"), element("p", "Loading report…", "analytics-empty"));
    reports.append(section);
    return section;
  }

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function format(value, type) {
    if (value === null || value === undefined) return "Unavailable";
    if (type === "text") return String(value);
    if (!numeric(value)) return "Unavailable";
    if (type === "percent" || type === "percent100") return new Intl.NumberFormat(undefined,
      { style: "percent", maximumFractionDigits: 1 }).format(Number(value) / (type === "percent100" ? 100 : 1));
    if (type === "seconds") {
      if (Number(value) < 0) return "Unavailable";
      const seconds = Math.round(Number(value));
      const hours = Math.floor(seconds / 3600);
      const minutes = Math.floor(seconds % 3600 / 60);
      return [hours ? `${format(hours)} hr` : "", minutes ? `${minutes} min` : "",
        seconds % 60 || !seconds ? `${seconds % 60} sec` : ""].filter(Boolean).join(" ");
    }
    return new Intl.NumberFormat(undefined, { maximumFractionDigits: type === "decimal" ? 2 : 0 }).format(value);
  }

  function renderProvider(section, data) {
    charts.disposeSection(section);
    section.replaceChildren();
    const heading = element("div", undefined, "analytics-provider-heading");
    const title = element("div", undefined, "analytics-provider-title");
    title.append(element("h2", names[data.provider]), element("span", coverage[data.provider][0], "analytics-scope"));
    heading.append(title);
    const states = { ok: data.stale ? "Refresh delayed" : data.exportPending ? "Partial data" : data.cached ? "Cached report" : "Report ready", not_configured: "Setup needed",
      unavailable: "Unavailable", updating: "Refreshing" };
    const state = element("span", states[data.status] || "Unavailable", "analytics-provider-state");
    state.dataset.state = data.status;
    const tab = tabs[order.indexOf(data.provider)];
    const tabState = tab.querySelector(".analytics-tab-state");
    tabState.textContent = data.status === "ok" && !data.stale && !data.exportPending ? "Ready" : states[data.status] || "Unavailable";
    tab.dataset.state = data.stale || data.exportPending ? "updating" : data.status;
    heading.append(state);
    section.append(heading);
    section.append(element("p", coverage[data.provider][1], "analytics-provider-coverage"));
    if (data.range) {
      const range = data.range.window || `${data.range.start} to ${data.range.end}`;
      const fetched = data.fetchedAt ? ` · Retrieved ${new Date(data.fetchedAt).toLocaleString()}` : "";
      section.append(element("p", `${range} · ${data.range.timezone}${fetched}`, "analytics-provider-range"));
    }
    if (data.status !== "ok") {
      section.append(element("p", data.message || "Try again later.", "analytics-empty"));
      if (data.status === "not_configured") {
        const link = element("a", "Set up this provider");
        link.href = "https://github.com/Jakeh766/nfl-playoff-prediction-app/blob/dev/docs/admin-analytics.md";
        link.rel = "noreferrer";
        section.append(link);
      }
      return;
    }
    function metricList(items) {
      const list = element("dl", undefined, "analytics-metrics");
      list.dataset.count = String(items.length);
      for (const metric of items) {
        const item = element("div");
        const preparing = data.exportPreparing && metric.value === null;
        const value = element("dd", preparing ? "Preparing…" : format(metric.value, metric.format));
        if (metric.value === null || metric.value === undefined) value.className = "analytics-metric-missing";
        if (metric.note && !preparing) value.append(element("span", metric.note, "analytics-metric-note"));
        item.append(element("dt", metric.label), value);
        list.append(item);
      }
      return list;
    }
    if (data.stale || data.exportPending || data.partialRange || data.range?.start < data.trackingStart) {
      const notice = [];
      if (data.stale) notice.push(data.message);
      if (data.range?.start < data.trackingStart) notice.push(data.range.end < data.trackingStart
        ? `Tracking began ${data.trackingStart} (UTC), after these dates. Choose a later range for sessions and pageviews.`
        : `Tracking began ${data.trackingStart} (UTC). Traffic totals cover only the measured days.`);
      if (data.exportRetryAt) {
        notice.push(data.exportIssue || "The hourly export ID is missing.");
        if (data.exportAttemptedAt) notice.push("Last attempt at " + new Date(data.exportAttemptedAt).toLocaleTimeString() + ".");
        notice.push("Next export attempt at " + new Date(data.exportRetryAt).toLocaleTimeString() + " local time.");
      }
      else if (data.exportPreparing) notice.push("GoatCounter is preparing session data. Unique visits by page are available now.");
      else if (data.exportPending) notice.push("Session data is delayed. See Definitions and coverage for details.");
      if (data.partialRange && !data.coveredThrough && data.exportAsOf?.slice(0, 10) < data.range?.end) notice.push("Data through " + data.exportAsOf.slice(0, 10) + " UTC.");
      section.append(element("p", notice.join(" "), "analytics-notice"));
    }
    const strip = ["goatcounter", "search-console"].includes(data.provider) && data.tables?.some(t => t.chart === "trend" && t.rows.length);
    if (data.provider === "custom" && data.metrics?.length === 9) {
      const groups = element("div", undefined, "analytics-metric-groups");
      for (const [heading, labels] of [["Accounts & access", ["Sign-ins", "Accounts created", "Accounts deleted"]],
        ["Brackets", ["Brackets created", "Brackets completed", "Brackets saved"]],
        ["Groups", ["Groups created", "Group joins", "Invite joins"]]]) {
        const group = element("div", undefined, "analytics-metric-group");
        group.append(element("h3", heading), metricList(data.metrics.filter(metric => labels.includes(metric.label))));
        groups.append(group);
      }
      section.append(groups);
    } else if (!strip && data.metrics?.length) section.append(metricList(data.metrics));
    if (data.provider === "seasons") {
      section.append(element("p", "Whole-season totals. People are members with saved brackets; a person in multiple groups counts once under People competing and once per group under Group entries. Group sizes count these competitors. Historical totals use archived competitions; deleted or unsaved brackets are not included.", "analytics-provider-coverage"));
      if (data.groupScoringNote) section.append(element("p", data.groupScoringNote, "analytics-provider-coverage"));
    }
    if (data.note) {
      const guide = element("details", undefined, "analytics-explainer");
      guide.append(element("summary", "Definitions and coverage"), element("p", data.note, "analytics-provider-note"));
      if (strip) for (const metric of data.metrics || []) {
        if (metric.note) guide.append(element("p", metric.label + " — " + metric.note));
      }
      section.append(guide);
    }
    let updateEngagement;
    if (data.engagement) {
      const engagementMetrics = element("div");
      section.append(engagementMetrics);
      updateEngagement = estimate => engagementMetrics.replaceChildren(metricList([data.engagement, estimate]));
      updateEngagement({ label: "Estimated active engagement time per session", value: null, format: "seconds",
        note: "Waiting for Traffic and active-time measurements for the selected dates." });
    }
    const breakdowns = element("div", undefined, "analytics-breakdowns");
    const searchBreakdowns = [];
    for (const report of data.tables || []) {
      const breakdown = element("div", undefined, "analytics-breakdown");
      const chart = report.chart === "trend" ? charts.dailyCharts(report, data.provider, data.metrics || []) :
        data.provider === "goatcounter" ? charts.tableChart(report) : null;
      if (chart) breakdown.append(chart);
      // Charts expose exact values through their controls and legend, without duplicate tables.
      if (chart) { breakdowns.append(breakdown); continue; }
      if (data.provider === "search-console" && report.chart !== "trend") {
        searchBreakdowns.push({ report, breakdown });
      }
      const wrap = element("div", undefined, "analytics-table-wrap");
      wrap.setAttribute("tabindex", "0");
      wrap.setAttribute("role", "region");
      wrap.setAttribute("aria-label", report.title);
      const table = element("table", undefined, "analytics-table");
      table.append(element("caption", report.title));
      const head = element("thead");
      const row = element("tr");
      for (const column of report.columns) {
        const cell = element("th", column.label);
        cell.scope = "col";
        row.append(cell);
      }
      head.append(row);
      table.append(head);
      const body = element("tbody");
      for (const values of report.rows) {
        const row = element("tr");
        for (const column of report.columns) row.append(element("td", format(values[column.key], column.format)));
        body.append(row);
      }
      if (!report.rows.length) {
        const row = element("tr");
        const cell = element("td", report.emptyMessage || "No data reported for this range.");
        cell.colSpan = report.columns.length;
        row.append(cell);
        body.append(row);
      }
      table.append(body);
      wrap.append(table);
      breakdown.append(wrap);
      breakdowns.append(breakdown);
    }
    if (searchBreakdowns.length) {
      const explorer = element("div", undefined, "analytics-search-explorer");
      const label = element("label", "Break down search by", "analytics-chart-choice");
      const select = element("select");
      select.setAttribute("aria-label", "Search breakdown");
      for (const [index, { report, breakdown }] of searchBreakdowns.entries()) {
        const dimension = report.title.replace(/^Search by /, "");
        const option = element("option", dimension.charAt(0).toUpperCase() + dimension.slice(1));
        option.value = String(index); select.append(option);
        breakdown.hidden = index !== 0;
        explorer.append(breakdown);
      }
      select.value = "0";
      select.addEventListener("change", () => {
        for (const [index, { breakdown }] of searchBreakdowns.entries()) breakdown.hidden = String(index) !== select.value;
      });
      label.append(select);
      explorer.prepend(label);
      breakdowns.append(explorer);
    }
    section.append(breakdowns);
    const details = section.querySelector(".analytics-explainer");
    if (details) section.append(details);
    return updateEngagement;
  }

  return { clear, setCoverage, createSection, renderProvider };
}
