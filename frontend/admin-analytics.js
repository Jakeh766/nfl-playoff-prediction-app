(function initializeAdminAnalytics() {
  const sessionKey = "road-to-bowl.auth.session";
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
  const view = createAdminReports({ reports, order, tabs });
  let selectedProvider = "goatcounter";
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
    main.hidden = true;
    view.clear(true);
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
    view.clear();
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
      view.setCoverage(production);
      document.getElementById("analytics-environment").textContent = `Private · ${session.environment} dashboard`;
      document.getElementById("analytics-coverage").textContent = production
        ? "Traffic and active engagement time measure public production pages; activity and seasons measure production. Google Search covers predictplayoffs.com. Per-session active time is an estimate because measurement coverage differs. Seasons covers all retained seasons and current group scoring modes, independent of the date range."
        : "Traffic, activity and seasons measure dev; Google Search measures the connected property. Seasons covers all retained seasons and current group scoring modes, independent of the date range.";
      showTrust();
      main.hidden = false;
      access.hidden = true;
      view.clear();
      const providers = order.filter(provider => session.providers.includes(provider));
      const loaded = new Map();
      const sections = new Map();
      for (const provider of providers) {
        sections.set(provider, view.createSection(provider, selectedProvider));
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
        const updateEngagement = view.renderProvider(section, { ...data, provider });
        loaded.set(provider, { data, updateEngagement });
      }
      async function refresh(pending, credential, attempt) {
        await Promise.allSettled(pending.map(provider => fill(provider, credential)));
        if (denied || revision !== generation) return;
        const activity = loaded.get("custom");
        activity?.updateEngagement?.(adminReportData.engagementEstimate(activity.data, loaded.get("goatcounter")?.data, params));
        const { available, retryAt, delayed, shortRetry } = adminReportData.refreshPlan(providers, loaded);
        if (Number.isFinite(retryAt) && !exportTimer) {
          exportTimer = window.setTimeout(() => {
            if (!denied && generation === revision && start.value === params.get("start") && end.value === params.get("end")) {
              return loadReports();
            }
          }, Math.max(30000, retryAt - Date.now() + 2000));
        }
        status.textContent = `${available} of ${providers.length} reports ready`;
        if (Number.isFinite(retryAt)) status.textContent += " · Traffic retry scheduled";
        if (!delayed.length) return;
        if (attempt >= 2) {
          status.textContent += " · Select Update reports to retry";
          return;
        }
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
      view.clear();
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
        view.clear();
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
