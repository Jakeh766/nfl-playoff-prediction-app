function updateLeaderboardSortIndicators(body, sortState) {
  const table = typeof body.closest === "function" ? body.closest("table") : null;
  if (!table) return;
  table.querySelectorAll("th[data-sort-key]").forEach((header) => {
    const key = header.dataset.sortKey;
    const active = key === sortState.key;
    const direction = active ? sortState.direction : "none";
    header.setAttribute("aria-sort", direction);
    const button = header.querySelector("button[data-sort-key]");
    if (!button) return;
    const label = button.dataset.sortLabel || button.textContent.trim();
    const nextDirection = active
      ? direction === "ascending" ? "descending" : "ascending"
      : LEADERBOARD_SORT_META[key]?.numeric ? "descending" : "ascending";
    button.setAttribute("aria-label", `Sort by ${label}, ${nextDirection}`);
    button.title = `Sort by ${label} (${nextDirection})`;
  });
}

function bindLeaderboardSortControls(body) {
  const table = typeof body.closest === "function" ? body.closest("table") : null;
  if (!table) return;
  table.querySelectorAll("button[data-sort-key]").forEach((button) => {
    if (button.dataset.sortBound === "true") return;
    button.dataset.sortBound = "true";
    button.addEventListener("click", () => {
      const key = button.dataset.sortKey;
      const current = getLeaderboardSortState(body);
      const direction = current.key === key
        ? current.direction === "ascending" ? "descending" : "ascending"
        : LEADERBOARD_SORT_META[key]?.numeric ? "descending" : "ascending";
      leaderboardSortStateByBody.set(body, { key, direction });
      renderLeaderboardRows(
        body,
        leaderboardEntriesByBody.get(body) || [],
        leaderboardModeByBody.get(body) || "classic",
      );
    });
  });
}

function highlightLeaderboardPlayer() {
  for (const row of document.querySelectorAll(".leaderboard-row[data-player]")) {
    row.classList.toggle("is-me", Boolean(state.signedIn && state.leaderboardName &&
      row.dataset.player === state.leaderboardName));
  }
}

function showForecastInfo(body, forecast) {
  const details = body.closest?.(".leaderboard-table-shell")?.querySelector?.(".forecast-info");
  if (!details) return;
  const summary = details.querySelector("summary");
  const source = details.querySelector("[data-forecast-source]");
  summary.textContent = forecast?.final ? "Final results" : "Projections unavailable";
  source.textContent = forecast?.final ? "All outcomes are settled." : "Waiting for a current forecast.";
  if (!forecast?.updatedAt) return;
  const stamp = new Date(forecast.updatedAt).toLocaleString(undefined,
    { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
  const market = forecast.lines || forecast.markets;
  summary.textContent = `${market ? "Odds + model" : "Model only"} · Updated ${stamp}`;
  source.textContent = `${Number(forecast.count).toLocaleString()} simulations using records, schedules and preseason ratings. ` +
    (market ? `ESPN supplied ${forecast.lines} game lines and ${forecast.markets} futures markets. Other outcomes are modeled.`
      : "Current odds were unavailable. All remaining outcomes are modeled.");
}

function addScoreBreakdown(total, row, entry, field, playoffs, score) {
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "score-detail-toggle";
  toggle.textContent = total.textContent;
  toggle.setAttribute("aria-label", `Score breakdown for ${entry.leaderboardName}, ${total.textContent} points`);
  toggle.setAttribute("aria-expanded", "false");
  toggle.addEventListener("click", event => {
    event.stopPropagation();
    if (toggle.getAttribute("aria-expanded") === "true") {
      row.nextElementSibling.remove();
      toggle.setAttribute("aria-expanded", "false");
      return;
    }
    const detail = document.createElement("tr");
    detail.className = "score-detail";
    const cell = document.createElement("td");
    cell.colSpan = row.children.length;
    cell.textContent = `Field + seeding ${field}  ·  Playoffs ${playoffs}`;
    if (score.projected != null) {
      cell.textContent += `  ·  Projected ${formatLeaderboardScore(score.projected, 1)}  ·  Ceiling ${score.ceiling}`;
    }
    detail.append(cell);
    row.after(detail);
    toggle.setAttribute("aria-expanded", "true");
  });
  total.replaceChildren(toggle);
}

function renderLeaderboardRows(body, entries, mode = "classic") {
  leaderboardEntriesByBody.set(body, entries);
  leaderboardModeByBody.set(body, mode);
  bindLeaderboardSortControls(body);
  const sortState = getLeaderboardSortState(body);
  updateLeaderboardSortIndicators(body, sortState);
  body.innerHTML = "";
  const limit = Number(body.dataset.limit || 0);
  const group = body.id === "group-leaderboard-body";
  if (!limit) showForecastInfo(body, (group ? state.groupLeaderboard : state.leaderboard)?.forecast);
  // Home receives ranked entries and has no independent sorting controls.
  const sortedEntries = limit ? entries : sortLeaderboardEntries(entries, sortState, mode);
  const visibleEntries = limit > 0 ? sortedEntries.slice(0, limit) : sortedEntries;
  visibleEntries.forEach((entry) => {
    const row = document.createElement("tr");
    row.className = "leaderboard-row";
    row.dataset.player = entry.leaderboardName;
    if (state.signedIn && state.leaderboardName === entry.leaderboardName) row.classList.add("is-me");
    const hasPrediction = entry.hasPrediction !== false;
    row.dataset.hasPrediction = String(hasPrediction);
    if (hasPrediction) row.addEventListener("click", () => openPublicBracket(entry));
    const rank = document.createElement("td");
    rank.className = "leaderboard-rank";
    rank.textContent = formatLeaderboardRank(entry.rank);
    rank.setAttribute(
      "aria-label",
      entry.rank == null ? "Not yet ranked" : `Rank ${entry.rank}`,
    );

    const player = document.createElement("th");
    player.scope = "row";
    const playerButton = document.createElement("button");
    playerButton.className = "leaderboard-player-button";
    playerButton.type = "button";
    const playerName = document.createElement("strong");
    playerName.textContent = entry.leaderboardName + (entry.isCommissioner ? " · Commissioner" : "");
    playerButton.disabled = !hasPrediction;
    playerButton.appendChild(playerName);
    if (hasPrediction) {
      playerButton.setAttribute("aria-label", `View bracket for ${entry.leaderboardName}`);
    } else {
      const status = document.createElement("span");
      status.textContent = "No prediction";
      playerButton.appendChild(status);
    }
    player.appendChild(playerButton);

    const score = leaderboardScore(entry, mode);
    const decimals = mode === "vegas" ? 2 : 0;
    const regularSeason = document.createElement("td");
    regularSeason.textContent = formatLeaderboardScore(score.regularSeason, decimals);
    const playoffs = document.createElement("td");
    playoffs.textContent = formatLeaderboardScore(score.playoffs, decimals);
    const total = document.createElement("td");
    total.className = "leaderboard-total";
    total.textContent = formatLeaderboardScore(score.total, decimals);
    if (body.id === "leaderboard-body" && limit) {
      row.append(rank, player, total);
    } else {
      if (hasPrediction && score.total != null) addScoreBreakdown(total, row, entry, regularSeason.textContent, playoffs.textContent, score);
      const projection = document.createElement("td");
      projection.className = "projected-score";
      projection.textContent = formatLeaderboardScore(score.projected, 1);
      row.append(rank, player, createLeaderboardChampionCell(entry), regularSeason, playoffs, total, projection);
      if (group) {
        const win = document.createElement("td");
        win.className = "group-win";
        const chance = score.winProbability;
        win.textContent = chance == null ? "—" : chance > 0 && chance < 1 ? "<1%" :
          chance > 99 && chance < 100 ? ">99%" : `${Math.round(chance)}%`;
        row.appendChild(win);
      }
    }
    body.appendChild(row);
  });
}

function updateLeaderboardScoreHeading(body, mode) {
  const table = typeof body.closest === "function" ? body.closest("table") : null;
  const button = table?.querySelector('button[data-sort-key="total"]');
  if (!button) return;
  const label = mode === "vegas" ? "Upset Edge total" : "Classic total";
  const visibleLabel = button.querySelector("[data-score-label]");
  if (visibleLabel) visibleLabel.textContent = label;
  button.dataset.sortLabel = label;
}

function selectLeaderboardScoringMode(mode) {
  if (!(["classic", "vegas"].includes(mode))) return;
  state.leaderboardScoringMode = mode;
  for (const [button, buttonMode] of [
    [elements.classicLeaderboardMode, "classic"],
    [elements.upsetLeaderboardMode, "vegas"],
  ]) {
    if (!button) continue;
    const selected = mode === buttonMode;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-pressed", String(selected));
  }
  renderLeaderboard();
}
