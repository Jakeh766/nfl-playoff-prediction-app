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
  const shell = body.closest?.(".leaderboard-table-shell");
  if (!shell) return;
  const updated = forecast?.updatedAt && new Date(forecast.updatedAt);
  const stamp = updated && updated.toLocaleString(undefined,
    { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
  const status = forecast?.final ? "Final results" : stamp ? `Updated ${stamp}` : "Waiting for a current forecast";
  const hasOdds = forecast?.lines || forecast?.markets;
  const count = Number(forecast?.count || 10000).toLocaleString();
  for (const button of shell.querySelectorAll(".forecast-info-button")) {
    const id = button.getAttribute("popovertarget");
    const win = id === "winProbability-help";
    let panel = shell.querySelector(`#${id}`);
    if (!panel) {
      panel = document.createElement("div");
      panel.id = id;
      panel.className = "forecast-help";
      panel.setAttribute("popover", "auto");
      panel.setAttribute("role", "region");
      panel.setAttribute("aria-labelledby", `${id}-title`);
      panel.innerHTML = `
        <strong id="${id}-title">${win ? "Group win chance" : "Projected points"}</strong>
        <p></p>
        <small></small>
        <a href="${routeHref("/scoring")}#projections">How projections work</a>`;
      shell.appendChild(panel);
    }
    const explanation = win
      ? "Your chance of finishing first among the submitted brackets in this group. We score everyone in the same simulated seasons and split credit for ties."
      : `Your average final score across ${count} simulated seasons, including points already earned. Only earned points count toward your rank.`;
    panel.querySelector("p").textContent = forecast?.final
      ? (win ? "Winners share the final win percentage equally." : "The season is over. Projected points now match your final score.")
      : explanation;
    panel.querySelector("small").textContent = stamp && !forecast.final
      ? `${status} · ${hasOdds ? "ESPN odds and team records" : "Team records and preseason estimates only"}`
      : status;
  }
}

function addScoreBreakdown(total, row, entry, score, decimals) {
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
    const stats = document.createElement("div");
    stats.className = "score-detail-stats";
    for (const [label, value, precision] of [
      ["Field + seeding", score.regularSeason, decimals],
      ["Playoffs", score.playoffs, decimals],
      [score.ceilingProvisional ? "Provisional ceiling" : "Ceiling", score.ceiling, decimals],
    ]) {
      if (value == null) continue;
      const stat = document.createElement("span");
      stat.textContent = label + " ";
      const points = document.createElement("strong");
      points.textContent = formatLeaderboardScore(value, precision);
      stat.appendChild(points);
      stats.appendChild(stat);
    }
    cell.appendChild(stats);
    detail.append(cell);
    row.after(detail);
    toggle.setAttribute("aria-expanded", "true");
  });
  total.replaceChildren(toggle);
}

const LEADERBOARD_SHIELD = `<svg class="leaderboard-shield" aria-hidden="true" focusable="false" viewBox="0 0 36 40">
  <path fill="var(--shield-fill)" d="M1 4 Q18 -2 35 4 L35 19 Q35 32 18 39 Q1 32 1 19Z"/>
  <path fill="none" stroke="var(--shield-edge)" stroke-width="1.25" d="M4 6 Q18 1.5 32 6 L32 19 Q32 30 18 36 Q4 30 4 19Z"/>
  <path fill="currentColor" d="m14 28 4 1.6 4-1.6-4 4z"/>
</svg>`;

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
    const place = document.createElement("span");
    place.className = "leaderboard-place";
    const medal = ["gold", "silver", "bronze"][entry.rank - 1];
    if (medal) {
      place.dataset.medal = medal;
      place.innerHTML = LEADERBOARD_SHIELD;
    }
    if (entry.tied) {
      const marker = document.createElement("span");
      marker.className = "leaderboard-tie";
      marker.textContent = "T";
      place.appendChild(marker);
      rank.title = `Tied for rank ${entry.rank}`;
    }
    place.append(formatLeaderboardRank(entry.rank));
    rank.appendChild(place);
    rank.setAttribute("aria-label", rank.title || (entry.rank == null ? "Not yet ranked" : `Rank ${entry.rank}`));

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
    const total = document.createElement("td");
    total.className = "leaderboard-total";
    total.textContent = formatLeaderboardScore(score.total, decimals);
    if (body.id === "leaderboard-body" && limit) {
      row.append(rank, player, total);
    } else {
      if (hasPrediction && score.total != null) addScoreBreakdown(total, row, entry, score, decimals);
      const projection = document.createElement("td");
      projection.className = "projected-score";
      projection.textContent = formatLeaderboardScore(score.projected, 1);
      row.append(rank, player, createLeaderboardChampionCell(entry), total, projection);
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
