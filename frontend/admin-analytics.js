(function initializeAdminAnalytics() {
  const sessionKey = "road-to-bowl.auth.session";
  const names = { goatcounter: "Traffic", custom: "PredictPlayoffs activity", "search-console": "Google Search", seasons: "Season activity" };
  const coverage = {
    goatcounter: ["Dev traffic", "GoatCounter"],
    custom: ["Dev activity", "First-party AWS"],
    seasons: ["Dev seasons", "Saved brackets and group competition records"],
    "search-console": ["Production domain", "Google Search Console · predictplayoffs.com"],
  };
  const main = document.getElementById("analytics-main");
  const reports = document.getElementById("analytics-reports");
  const status = document.getElementById("analytics-status");
  const access = document.getElementById("analytics-access");
  const form = document.getElementById("analytics-range");
  const start = document.getElementById("analytics-start");
  const end = document.getElementById("analytics-end");
  const preset = document.getElementById("analytics-preset");
  const apply = document.getElementById("analytics-apply");
  const source = document.getElementById("analytics-source");
  const dev = window.AUTH_CONFIG?.environment === "dev";
  const exclusionKey = "pp_exclude_visits";
  const exclusion = document.getElementById("analytics-exclude");
  const exclusionStatus = document.getElementById("analytics-exclude-status");
  document.getElementById("analytics-exclude-label").textContent = dev ? "Exclude my dev visits" : "Exclude my visits";
  function showExclusion() {
    try {
      exclusion.checked = localStorage.getItem(exclusionKey) === "1";
      exclusion.disabled = false;
      exclusionStatus.textContent = "";
    } catch {
      exclusion.disabled = true;
      exclusionStatus.textContent = "Browser storage is unavailable. Visit tracking is paused.";
    }
  }
  exclusion.addEventListener("change", () => {
    const requested = exclusion.checked;
    try {
      if (requested) localStorage.setItem(exclusionKey, "1");
      else localStorage.removeItem(exclusionKey);
      showExclusion();
      if (exclusion.disabled) return;
      if (exclusion.checked !== requested) throw new Error("Preference was not saved");
      exclusionStatus.textContent = requested
        ? `Future ${dev ? "dev " : ""}visits from this browser are excluded, even when signed out. Season totals are unchanged.`
        : "Visit exclusion is off. Browser privacy settings still apply.";
    } catch {
      showExclusion();
      if (!exclusion.disabled) exclusionStatus.textContent = "Could not save this setting. Check browser storage and try again.";
    }
  });
  source.value = dev && new URLSearchParams(window.location.search).get("preview") === "production" ? "prod" : "dev";
  const order = ["goatcounter", "custom", "seasons", "search-console"];
  const tabs = order.map(provider => document.getElementById(`analytics-tab-${provider}`));
  const chartDisposers = new Set();
  const chartCleanup = new WeakMap();
  const chartChoices = new Map();
  let selectedProvider = "goatcounter";
  let chartSequence = 0;
  let denied = false;
  let generation = 0;
  let retryTimer;
  let exportTimer;
  function cancelRetry() {
    if (retryTimer) window.clearTimeout(retryTimer);
    if (exportTimer) window.clearTimeout(exportTimer);
    exportTimer = undefined;
    retryTimer = undefined;
  }

  function clearReports() {
    for (const dispose of chartDisposers) dispose();
    chartDisposers.clear();
    reports.replaceChildren();
  }
  function selectProvider(provider, focus = false) {
    selectedProvider = provider;
    for (const tab of tabs) {
      const selected = tab.dataset.provider === provider;
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected && focus) tab.focus();
    }
    for (const section of reports.children) section.hidden = section.dataset.provider !== provider;
  }
  for (const [index, tab] of tabs.entries()) {
    tab.addEventListener("click", () => selectProvider(order[index]));
    tab.addEventListener("keydown", event => {
      const next = { ArrowRight: (index + 1) % order.length, ArrowLeft: (index + order.length - 1) % order.length,
        Home: 0, End: order.length - 1 }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      selectProvider(order[next], true);
    });
  }

  function redirect() {
    denied = true;
    cancelRetry();
    chartChoices.clear();
    main.hidden = true;
    clearReports();
    window.location.replace("/");
  }
  function claims(token) {
    try {
      const value = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      return JSON.parse(atob(value.padEnd(Math.ceil(value.length / 4) * 4, "=")));
    } catch (_error) { return {}; }
  }
  function isAdmin(token) {
    const payload = claims(token);
    // This is a navigation hint only; the API performs the security check.
    return Array.isArray(payload["cognito:groups"]) && payload["cognito:groups"].includes("admin");
  }
  const trustKey = "road-to-bowl.analytics.trusted";
  const trust = document.getElementById("analytics-trust");
  const trustForm = document.getElementById("analytics-trust-form");
  const trustStatus = document.getElementById("analytics-trust-status");
  const password = document.getElementById("analytics-password");
  function saved(key) {
    try {
      return JSON.parse(localStorage.getItem(key) || sessionStorage.getItem(key) || "null");
    } catch { return null; }
  }
  async function cognito(operation, body) {
    const response = await fetch(`https://cognito-idp.${window.AUTH_CONFIG.region}.amazonaws.com`, {
      method: "POST", credentials: "omit", cache: "no-store", referrerPolicy: "no-referrer",
      signal: AbortSignal.timeout(10_000), keepalive: operation === "RevokeToken",
      headers: { "Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": `AWSCognitoIdentityProviderService.${operation}` },
      body: JSON.stringify(body),
    });
    if (operation === "RevokeToken") return;
    const payload = await response.json();
    if (response.ok && payload.AuthenticationResult?.AccessToken) return payload.AuthenticationResult;
    if (["NotAuthorizedException", "UserNotFoundException", "PasswordResetRequiredException"].includes(payload.__type?.split("#").at(-1))) return null;
    throw new Error("Could not verify your session. Check your connection and reload.");
  }
  function persist(key, result, prior = {}) {
    const session = { accessToken: result.AccessToken, refreshToken: result.RefreshToken || prior.refreshToken,
      expiresAt: Date.now() + Number(result.ExpiresIn || 3600) * 1000 };
    if (key === sessionKey) session.idToken = result.IdToken || prior.idToken;
    localStorage.setItem(key, JSON.stringify(session));
    sessionStorage.removeItem(key);
    return session.accessToken;
  }
  async function accessToken() {
    const config = window.AUTH_CONFIG || {};
    if (!config.clientId || !config.region) return null;
    for (const key of config.analyticsClientId ? [trustKey, sessionKey] : [sessionKey]) {
      const session = saved(key);
      if (!session?.accessToken) continue;
      if (session.expiresAt > Date.now() + 60_000 && claims(session.accessToken).exp * 1000 > Date.now() + 60_000) return session.accessToken;
      if (!session.refreshToken) continue;
      const result = await cognito("InitiateAuth", { AuthFlow: "REFRESH_TOKEN_AUTH",
        ClientId: key === trustKey ? config.analyticsClientId : config.clientId,
        AuthParameters: { REFRESH_TOKEN: session.refreshToken } });
      if (denied || saved(key)?.refreshToken !== session.refreshToken) return null;
      if (result) return persist(key, result, session);
      localStorage.removeItem(key);
      sessionStorage.removeItem(key);
    }
    return null;
  }
  function forgetDevice() {
    const session = saved(trustKey);
    localStorage.removeItem(trustKey);
    if (session?.refreshToken) cognito("RevokeToken", {
      ClientId: window.AUTH_CONFIG.analyticsClientId, Token: session.refreshToken,
    }).catch(() => {});
  }
  function showTrust() {
    if (!trust || !window.AUTH_CONFIG.analyticsClientId) return;
    const trusted = Boolean(saved(trustKey));
    trust.hidden = false;
    trustForm.hidden = trusted;
    document.getElementById("analytics-forget").hidden = !trusted;
    document.getElementById("analytics-trust-label").textContent = trusted ? "Trusted device" : "Trust this device";
    trustStatus.textContent = trusted ? "Analytics can stay signed in on this browser for up to 90 days." : "";
  }
  trustForm?.addEventListener("submit", async event => {
    event.preventDefault();
    const session = saved(sessionKey);
    const user = claims(session?.accessToken);
    const username = claims(session?.idToken).email || user.username;
    const button = document.getElementById("analytics-trust-submit");
    button.disabled = true;
    trustStatus.textContent = "Verifying…";
    try {
      if (!username || !user.sub || !isAdmin(session.accessToken)) throw new Error();
      const pending = cognito("InitiateAuth", { AuthFlow: "USER_PASSWORD_AUTH", ClientId: window.AUTH_CONFIG.analyticsClientId,
        AuthParameters: { USERNAME: username, PASSWORD: password.value } });
      password.value = "";
      const result = await pending;
      if (!result?.RefreshToken || !isAdmin(result.AccessToken) || claims(result.AccessToken).sub !== user.sub) throw new Error();
      // Verify the new credential with the protected API before remembering it.
      await api("/api/admin/analytics", result.AccessToken);
      if (denied || claims(saved(sessionKey)?.accessToken).sub !== user.sub) return;
      persist(trustKey, result);
      showTrust();
    } catch {
      trustStatus.textContent = "Could not trust this device. Check your password and connection, then try again.";
    } finally {
      password.value = "";
      button.disabled = false;
    }
  });
  document.getElementById("analytics-forget")?.addEventListener("click", () => {
    forgetDevice();
    showTrust();
    loadReports();
  });
  async function api(path, token) {
    const response = await fetch(path, { headers: { Authorization: `Bearer ${token}` },
      cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(18_000) });
    if ([401, 403].includes(response.status)) {
      if (saved(trustKey)?.accessToken === token) forgetDevice();
      redirect();
      throw new Error("Access denied");
    }
    if (response.status === 400) throw new Error((await response.json()).message || "Choose a valid date range.");
    if (!response.ok) throw new Error("This report could not be loaded. Try again later.");
    return response.json();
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
  function numeric(value) {
    return (typeof value === "number" || typeof value === "string" && value.trim() !== "") && Number.isFinite(Number(value));
  }
  function svgElement(tag, attributes, text) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function trendChart(rows, columns) {
    const measured = row => columns.some(c => numeric(row[c.key]));
    if (!rows.some(measured)) return null;
    const title = columns.map(c => "Daily " + c.label.toLowerCase()).join(" and ");
    const figure = element("figure", undefined, "analytics-chart analytics-trend");
    const caption = element("figcaption");
    const series = columns.map((column, i) => {
      const maximum = Math.max(0, ...rows.map(row => numeric(row[column.key]) ? Number(row[column.key]) : 0)) || 1;
      const side = i ? "right" : "left";
      const label = element("span", "Daily " + column.label.toLowerCase(), "axis-title");
      label.dataset.side = side;
      caption.append(label);
      const marker = svgElement("circle", { r: 5, class: "analytics-selected", "data-side": side, visibility: "hidden" });
      return { ...column, maximum, side, marker };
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
    let viewWidth = 540, width, left, index = rows.findLastIndex(measured);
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
    const label = report.columns.find(column => column.format === "text");
    const count = report.columns.find(column => column.format === "number");
    if (!label || !count || report.title === "Brackets by day and type") return null;
    const rows = report.rows.filter(row => numeric(row[count.key]) && Number(row[count.key]) >= 0)
      .sort((a, b) => Number(b[count.key]) - Number(a[count.key]));
    const figure = element("figure", undefined, "analytics-chart analytics-pie");
    figure.append(element("figcaption", report.title));
    const total = rows.reduce((sum, row) => sum + Number(row[count.key]), 0);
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
  function engagementEstimate(activity, traffic, selectedRange) {
    const total = activity.engagement?.value;
    const sessions = traffic?.metrics?.find(metric => metric.label === "Distinct visitors / sessions")?.value;
    const matchingDates = [activity, traffic].every(report => report?.range?.timezone === "UTC" &&
      report.range.start === selectedRange.get("start") && report.range.end === selectedRange.get("end"));
    const available = activity.status === "ok" && traffic?.status === "ok" && !traffic.partialRange && !traffic.stale && !activity.stale && matchingDates &&
      Number.isFinite(total) && total >= 0 && Number.isSafeInteger(sessions) && sessions > 0;
    return { label: "Estimated active engagement time per session", value: available ? total / sessions : null, format: "seconds",
      note: "Estimate: total active time ÷ GoatCounter distinct sessions for the same dates. Page coverage, delivery and freshness differ; individual sessions are not matched." +
        (available ? "" : " Requires measured active time and a positive distinct-session count for this range.") };
  }
  function renderProvider(section, data) {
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
      const chart = report.chart === "trend" ? dailyCharts(report, data.provider, data.metrics || []) :
        data.provider === "goatcounter" ? tableChart(report) : null;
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
  function dates(days = 28, includeToday = false) {
    const finish = new Date();
    if (!includeToday) finish.setUTCDate(finish.getUTCDate() - 1);
    const begin = new Date(finish);
    begin.setUTCDate(begin.getUTCDate() - days + 1);
    start.value = begin.toISOString().slice(0, 10);
    end.value = finish.toISOString().slice(0, 10);
    const today = new Date();
    start.max = end.max = today.toISOString().slice(0, 10);
    today.setUTCDate(today.getUTCDate() - 365);
    start.min = end.min = today.toISOString().slice(0, 10);
  }
  async function loadReports(event) {
    event?.preventDefault();
    if (denied) return;
    const revision = ++generation;
    const preview = dev && source.value === "prod";
    source.dataset.preview = String(preview);
    cancelRetry();
    apply.disabled = true;
    clearReports();
    for (const tab of tabs) { tab.dataset.state = "updating"; tab.querySelector(".analytics-tab-state").textContent = "Loading"; }
    reports.setAttribute("aria-busy", "true");
    status.textContent = "Loading reports…";
    try {
      const token = await accessToken();
      if (!token || !isAdmin(token)) { redirect(); return; }
      const params = new URLSearchParams({ start: start.value, end: end.value });
      if (preview) params.set("preview", "production");
      const session = await api(`/api/admin/analytics?${params}`, token);
      if (denied || revision !== generation) return;
      const expectedSource = preview ? "prod" : window.AUTH_CONFIG.environment;
      if (session.environment !== window.AUTH_CONFIG.environment ||
          (session.sourceEnvironment ?? session.environment) !== expectedSource) {
        throw new Error("Could not verify the selected data source.");
      }
      source.hidden = !dev;
      showExclusion();
      const production = expectedSource === "prod";
      coverage.goatcounter = production ? ["Production traffic", "GoatCounter · production pages only"] : ["Dev traffic", "GoatCounter"];
      coverage.custom = [production ? "Production activity" : "Dev activity", "First-party AWS"];
      coverage.seasons = [production ? "Production seasons" : "Dev seasons", "Saved brackets and group competition records"];
      document.getElementById("analytics-environment").textContent = `Private · ${session.environment} dashboard`;
      document.getElementById("analytics-coverage").textContent = production
        ? "Traffic and active engagement time measure public production pages; activity and seasons measure production. Google Search covers predictplayoffs.com. Per-session active time is an estimate because measurement coverage differs. Seasons covers all retained seasons and current group scoring modes, independent of the date range."
        : "Traffic, activity and seasons measure dev; Google Search measures the connected property. Seasons covers all retained seasons and current group scoring modes, independent of the date range.";
      showTrust();
      main.hidden = false;
      access.hidden = true;
      clearReports();
      const providers = order.filter(provider => session.providers.includes(provider));
      const loaded = new Map();
      const sections = new Map();
      for (const provider of providers) {
        const section = element("section", undefined, "analytics-provider");
        section.dataset.provider = provider;
        section.id = `analytics-panel-${provider}`;
        section.setAttribute("role", "tabpanel");
        section.setAttribute("aria-labelledby", `analytics-tab-${provider}`);
        section.tabIndex = 0;
        section.hidden = provider !== selectedProvider;
        section.append(element("h2", names[provider]), element("div", undefined, "analytics-skeleton"), element("p", "Loading report…", "analytics-empty"));
        reports.append(section);
        sections.set(provider, section);
      }
      async function fill(provider, token) {
        const section = sections.get(provider);
        let data;
        try {
          data = await api(`/api/admin/analytics/${provider}?${params}`, token);
          if ((data.sourceEnvironment ?? session.environment) !== expectedSource) throw new Error("Wrong source");
        }
        catch (_error) { data = { provider, status: "unavailable", message: "This report could not be loaded. Try again later." }; }
        if (denied || revision !== generation) return;
        if (data.status === "unavailable" && loaded.get(provider)?.data.stale) return;
        chartCleanup.get(section.querySelector(".analytics-trend"))?.();
        const updateEngagement = renderProvider(section, { ...data, provider });
        loaded.set(provider, { data, updateEngagement });
      }
      async function refresh(pending, credential, attempt) {
        await Promise.allSettled(pending.map(provider => fill(provider, credential)));
        if (denied || revision !== generation) return;
        const activity = loaded.get("custom");
        activity?.updateEngagement?.(engagementEstimate(activity.data, loaded.get("goatcounter")?.data, params));
        const available = [...loaded.values()].filter(({ data }) => data.status === "ok" && !data.exportPending && !data.stale).length;
        const retryAt = Date.parse(loaded.get("goatcounter")?.data.exportRetryAt);
        if (Number.isFinite(retryAt) && !exportTimer) {
          exportTimer = window.setTimeout(() => {
            if (!denied && generation === revision && start.value === params.get("start") && end.value === params.get("end")) {
              return loadReports();
            }
          }, Math.max(30000, retryAt - Date.now() + 2000));
        }
        const delayed = providers.filter(provider => {
          const data = loaded.get(provider)?.data;
          return data?.retryAfter || data?.status === "unavailable";
        });
        status.textContent = `${available} of ${providers.length} reports ready`;
        if (Number.isFinite(retryAt)) status.textContent += " · Traffic retry scheduled";
        if (!delayed.length) return;
        if (attempt >= 2) {
          status.textContent += " · Select Update reports to retry";
          return;
        }
        const shortRetry = delayed.every(provider => loaded.get(provider).data.retryAfter === 30);
        status.textContent += shortRetry ? " · Retrying in 30 seconds" : " · Retrying in a minute";
        retryTimer = window.setTimeout(async () => {
          if (denied || generation !== revision || start.value !== params.get("start") || end.value !== params.get("end")) return;
          try {
            const renewed = await accessToken();
            if (denied || generation !== revision) return;
            if (!renewed || !isAdmin(renewed)) { redirect(); return; }
            await refresh(delayed, renewed, attempt + 1);
          } catch {
            if (generation === revision) status.textContent = "Refresh interrupted. Update reports to retry.";
          }
        }, shortRetry ? 32000 : 62000);
      }
      await refresh(providers, token, 0);
    } catch (error) {
      if (!denied && revision === generation) {
        access.hidden = false;
        access.textContent = "Could not load reports. Check your connection and reload to retry.";
        status.textContent = error.message;
      }
    } finally { if (revision === generation) { apply.disabled = false; reports.setAttribute("aria-busy", "false"); } }
  }
  // A logout or loss of admin membership in another tab clears rendered data.
  window.addEventListener("pageshow", event => {
    if (event.persisted) {
      main.hidden = true;
      clearReports();
      access.hidden = false;
      loadReports();
    }
  });
  window.addEventListener("storage", async event => {
    if (event.key === exclusionKey || event.key === null) showExclusion();
    if (event.key === sessionKey || event.key === trustKey || event.key === null) {
      if (denied) return;
      try {
        const token = await accessToken();
        if (!token || !isAdmin(token)) redirect();
        else showTrust();
      } catch {
        clearReports();
        status.textContent = "Could not verify access. Reload to retry.";
      }
    }
  });
  document.getElementById("admin-sign-out").addEventListener("click", () => {
    forgetDevice();
    localStorage.removeItem(sessionKey);
    sessionStorage.removeItem(sessionKey);
    redirect();
  });
  preset.addEventListener("change", () => {
    cancelRetry();
    if (preset.value === "today") dates(1, true);
    else if (preset.value !== "custom") dates(Number(preset.value));
  });
  for (const input of [start, end]) input.addEventListener("change", () => { cancelRetry(); preset.value = "custom"; });
  source.addEventListener("change", () => {
    if (!dev) return;
    window.history.replaceState(null, "", source.value === "prod" ? "/admin/analytics?preview=production" : "/admin/analytics");
    return loadReports();
  });
  form.addEventListener("submit", loadReports);
  dates();
  if (!["dev", "prod"].includes(window.AUTH_CONFIG?.environment)) redirect();
  else loadReports();
})();
