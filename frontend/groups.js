// Directory navigation, standings and group history.

const GROUP_VIEWS = ["standings", "history"];
let groupsRequest = 0;
let groupDetailRequest = 0;
let groupNavigationRequest = 0;
let loadingSummaries;

function groupMetadata(group) {
  const sports = group.sports || ["nfl"];
  const label = sport => groupScoringOption(group, sport) === "vegas" ? "Upset Edge" : "Classic";
  return new Set(sports.map(label)).size > 1
    ? sports.map(sport => `${sport.toUpperCase()} · ${label(sport)}`).join(" / ")
    : `${sports.map(sport => sport.toUpperCase()).join(" + ")} · ${label(sports[0])}`;
}

function groupScoringOption(group, sport = SPORT) {
  return group.scoringOptions?.[sport] || group.scoringOption || "classic";
}

function renderGroupCards() {
  if (!elements.groupCards) return;
  elements.groupCards.replaceChildren();
  for (const group of state.groups) {
    const card = document.createElement("a");
    card.className = "group-card";
    card.href = groupPageUrl(group.groupId, "standings", groupDisplaySport(group));
    const name = document.createElement("h2");
    name.textContent = group.groupName;
    const meta = document.createElement("p");
    meta.className = "group-card-meta";
    meta.textContent = groupMetadata(group);
    card.append(name, meta);
    if (group.isCommissioner ?? group.isCreator) {
      const badge = document.createElement("span");
      badge.className = "commissioner-badge";
      badge.textContent = "Commissioner";
      card.appendChild(badge);
    }
    const summary = state.groupSummaries?.[group.groupId];
    const stats = document.createElement("p");
    stats.className = "group-card-stats";
    const count = summary?.memberCount;
    const rank = summary?.rank;
    stats.textContent = summary?.failed ? "Standings unavailable · Open group to retry"
      : summary ? `${count} ${count === 1 ? "member" : "members"} · ${groupDisplaySport(group).toUpperCase()}: ${rank ? `Your rank #${rank}` : "No rank yet"}`
      : "Loading members and rank…";
    card.appendChild(stats);
    const action = document.createElement("span");
    action.className = "group-card-action";
    action.textContent = "Open group";
    card.appendChild(action);
    card.addEventListener("click", event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button > 0) return;
      if (groupDisplaySport(group) !== SPORT) return; // Native navigation switches the shared sport context.
      event.preventDefault();
      openGroupDetail(group.groupId);
    });
    elements.groupCards.appendChild(card);
  }
}

function selectGroupView(view = "standings", updateUrl = true) {
  const selected = GROUP_VIEWS.includes(view) ? view : "standings";
  document.querySelectorAll("[data-group-view]").forEach(tab => {
    const active = tab.dataset.groupView === selected;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    document.getElementById(tab.getAttribute("aria-controls"))?.classList.toggle("hidden", !active);
  });
  if (updateUrl && state.activeGroupId) {
    window.history.replaceState({}, "", groupPageUrl(state.activeGroupId, selected));
  }
}

function openGroupDetail(groupId, updateUrl = true) {
  if (!state.signedIn || !state.groups.some(group => group.groupId === groupId)) return;
  groupNavigationRequest++;
  closeGroupSettings();
  state.activeGroupId = groupId;
  state.groupLeaderboard = null;
  if (updateUrl) window.history.pushState({}, "", groupPageUrl(groupId));
  renderGroups();
  selectGroupView(new URLSearchParams(window.location.search).get("view"), false);
  if (["members", "settings"].includes(new URLSearchParams(window.location.search).get("view"))) selectGroupView("standings");
  elements.activeGroupName.focus();
  loadGroupLeaderboard(groupId);
}

function showGroupsDirectory(updateUrl = true) {
  groupNavigationRequest++;
  closeGroupSettings();
  state.activeGroupId = "";
  state.groupLeaderboard = null;
  groupDetailRequest++;
  if (updateUrl) window.history.pushState({}, "", groupPageUrl());
  renderGroups();
  elements.groupCards?.querySelector("a")?.focus();
  loadDirectorySummaries();
}

function initializeGroupsPage() {
  if (PAGE !== "groups") return;
  document.getElementById("first-create-group").addEventListener("click", () => openGroupAction("create"));
  document.getElementById("first-join-group").addEventListener("click", () => openGroupAction("join"));
  const add = document.querySelector(".group-add");
  if (add) {
    document.addEventListener("click", event => {
      if (!add.contains(event.target) || event.target.closest("button")) add.open = false;
    });
    add.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        add.open = false;
        add.querySelector("summary").focus();
      }
    });
  }
  document.getElementById("groups-back").addEventListener("click", () => showGroupsDirectory());
  document.querySelectorAll("[data-group-view]").forEach(tab => {
    tab.addEventListener("click", () => selectGroupView(tab.dataset.groupView));
    tab.addEventListener("keydown", event => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const index = GROUP_VIEWS.indexOf(tab.dataset.groupView);
      const next = event.key === "Home" ? 0 : event.key === "End" ? GROUP_VIEWS.length - 1
        : (index + (event.key === "ArrowRight" ? 1 : -1) + GROUP_VIEWS.length) % GROUP_VIEWS.length;
      selectGroupView(GROUP_VIEWS[next]);
      document.getElementById(`group-tab-${GROUP_VIEWS[next]}`).focus();
    });
  });
  window.addEventListener("popstate", () => {
    const id = new URLSearchParams(window.location.search).get("group");
    if (id && state.groups.some(group => group.groupId === id)) openGroupDetail(id, false);
    else showGroupsDirectory(false);
  });
}

function renderGroups() {
  if (!elements.groupCards) return;
  closeGroupSettings();
  renderGroupHistory();
  const activeGroup = state.groups.find(
    (group) => group.groupId === state.activeGroupId,
  );
  const isCommissioner = Boolean(
    activeGroup?.isCommissioner ?? activeGroup?.isCreator,
  );
  elements.leaveGroup?.classList.toggle("hidden", !activeGroup || isCommissioner);
  elements.editGroupSports?.classList.toggle("hidden", !isCommissioner);
  elements.deleteGroup?.classList.toggle("hidden", !isCommissioner);
  for (const id of ["regenerate-group-invite"]) {
    document.getElementById(id)?.classList.toggle("hidden", !isCommissioner);
  }
  document.querySelectorAll("[data-commissioner-only]").forEach(section => section.classList.toggle("hidden", !isCommissioner));
  document.getElementById("group-settings-panel").classList.toggle("group-settings-commissioner", isCommissioner);
  document.querySelector(".group-leave-section").classList.toggle("hidden", !activeGroup || isCommissioner);
  document.getElementById("group-new-password").value = "";
  document.getElementById("group-password-editor").open = false;
  for (const id of ["group-name-editor", "group-scoring-editor", "group-invite-options", "group-commissioner-editor"]) {
    document.getElementById(id).open = false;
  }
  document.getElementById("group-competition-message").textContent = "";
  document.getElementById("group-name-message").textContent = "";
  document.getElementById("group-commissioner-message").textContent = "";
  document.getElementById("group-new-commissioner").replaceChildren();
  document.querySelector("#group-member-list")?.replaceChildren();
  if (document.querySelector("#group-member-count")) document.querySelector("#group-member-count").textContent = "";
  if (activeGroup) {
    elements.leaveGroup?.setAttribute(
      "aria-label",
      `Leave ${activeGroup.groupName}`,
    );
  } else {
    elements.leaveGroup?.removeAttribute("aria-label");
  }
  if (isCommissioner) {
    elements.deleteGroup.setAttribute(
      "aria-label",
      `Delete ${activeGroup.groupName}`,
    );
  } else {
    elements.deleteGroup?.removeAttribute("aria-label");
  }
  renderGroupCards();
  elements.emptyGroups.classList.toggle("hidden", Boolean(state.groups.length));
  if (!state.signedIn) elements.emptyGroups.textContent = "Sign in to see your groups, or create or join a group to get started.";
  elements.groupLeaderboard.classList.toggle("hidden", !activeGroup);
  document.querySelector(".groups-page").classList.toggle("group-open", Boolean(activeGroup));
  document.querySelector(".groups-intro").classList.toggle("hidden", Boolean(activeGroup));
  document.getElementById("groups-directory").classList.toggle("hidden", Boolean(activeGroup));
  const status = document.getElementById("groups-status");
  status.textContent = state.signedIn ? "" : "Sign in to see your groups.";
  elements.groupLeaderboardBody.replaceChildren();
  elements.groupLeaderboardTableShell.classList.add("hidden");
  elements.emptyGroupLeaderboard.classList.add("hidden");
  if (activeGroup) {
    elements.activeGroupName.textContent = activeGroup.groupName;
    document.getElementById("group-settings-name").textContent = activeGroup.groupName;
    document.getElementById("group-new-name").value = activeGroup.groupName;
    renderGroupHub();
    document.title = `${activeGroup.groupName} | Groups | Predict Playoffs`;
    selectGroupView(new URLSearchParams(window.location.search).get("view"), false);
    if (["members", "settings"].includes(new URLSearchParams(window.location.search).get("view"))) selectGroupView("standings");
  } else {
    document.title = "Groups | Predict Playoffs";
  }
}

function renderGroupHub() {
  if (PAGE !== "groups") return;
  const board = state.groupLeaderboard;
  const group = state.groups.find(item => item.groupId === state.activeGroupId);
  const members = board?.members || [];
  const commissioner = members.find(member => member.isCommissioner);
  const season = board?.season;
  const seasonLabel = IS_NBA && season ? `${Number(season) - 1}–${String(season).slice(-2)}` : season;
  const mode = board?.scoringOption || (group && groupScoringOption(group));
  document.getElementById("active-group-meta").textContent =
    [SPORT.toUpperCase(), seasonLabel, mode === "vegas" ? "Upset Edge" : "Classic"].filter(Boolean).join(" · ");
  document.getElementById("group-commissioner-name").textContent = commissioner
    ? `${commissioner.displayName}${commissioner.isCurrentUser ? " (You)" : ""}`
    : (group?.isCommissioner ?? group?.isCreator) ? "You" : board ? "Commissioner unavailable" : "Loading…";
  renderGroupCommissioner();
  const predictions = members.filter(member => member.hasPrediction).length;
  document.getElementById("group-standings-summary").textContent = board
    ? `${predictions} of ${members.length} brackets saved`
    : "";
  const rank = groupCurrentRank(board);
  document.getElementById("group-personal-rank").textContent = rank ? `Your rank #${rank}` : "";
  if (!board) elements.groupLeaderboardStatus.textContent = "Loading competition…";
  renderGroupCompetition();
}

function renderGroupLeaderboard() {
  renderGroupMembers();
  renderGroupHistory();
  const leaderboard = state.groupLeaderboard;
  const mode = leaderboard?.scoringOption || "classic";
  const entries = rankLeaderboardEntries((leaderboard?.entries || [])
    .filter(entry => entry.hasPrediction !== false)
    .map(({ isCommissioner, ...entry }) => entry), mode);
  elements.groupLeaderboardTableShell.classList.toggle("hidden", !entries.length);
  elements.emptyGroupLeaderboard.classList.toggle("hidden", Boolean(entries.length));
  renderLeaderboardRows(elements.groupLeaderboardBody, entries, mode);
  renderGroupHub();
  if (leaderboard) {
    elements.activeGroupName.textContent = leaderboard.groupName;
    elements.groupLeaderboardStatus.textContent = seasonStatusText(leaderboard.status || "Results unavailable");
    elements.groupLeaderboardStatus.title = "";
  }
}

async function loadGroupLeaderboard(groupId = state.activeGroupId) {
  if (!groupId) return;
  const request = ++groupDetailRequest;
  renderGroupHistory();
  elements.groupLeaderboardStatus.textContent = "Loading competition…";
  document.querySelector("#group-members-status").textContent = "Loading members…";
  try {
    const leaderboard = await apiRequest(
      `/api/groups/${encodeURIComponent(groupId)}/leaderboard`,
    );
    if (!state.signedIn || state.activeGroupId !== groupId || request !== groupDetailRequest) return;
    state.groupLeaderboard = leaderboard;
    state.groupSummaries[groupId] = summarizeGroupBoard(leaderboard);
    renderGroupCards();
    renderGroupLeaderboard();
  } catch (error) {
    if (!state.signedIn || state.activeGroupId !== groupId || request !== groupDetailRequest) return;
    state.groupLeaderboard = null;
    renderGroupHub();
    elements.groupLeaderboardBody.innerHTML = "";
    elements.groupLeaderboardTableShell.classList.add("hidden");
    elements.emptyGroupLeaderboard.classList.add("hidden");
    elements.groupLeaderboardStatus.textContent = "Group details could not be loaded. Open the group again to retry.";
    elements.groupLeaderboardStatus.title = error.message;
    renderGroupHistory(true);
    document.querySelector("#group-member-list").replaceChildren();
    document.querySelector("#group-members-status").textContent = "Members could not be loaded. Open the group again to retry.";
  }
}

function renderGroupHistory(failed = false) {
  const container = document.querySelector("#group-history-content");
  if (!container) return;
  container.replaceChildren();
  const add = (tag, text, parent = container, className = "") => {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = className;
    parent.appendChild(node);
    return node;
  };
  if (!state.groupLeaderboard || failed) {
    add("p", failed ? "Group history could not be loaded. Refresh to try again." : "Loading group history…");
    return;
  }
  const history = state.groupLeaderboard.history;
  if (!history) {
    add("p", "Group history is unavailable. Refresh to try again.");
    return;
  }
  const sport = IS_NBA ? "NBA" : "NFL";
  const seasons = history.seasons || [];
  const standings = history.standings || [];
  if (!seasons.length && !standings.length) {
    const empty = add("div", "", container, "group-history-empty");
    add("h4", "Your group’s story starts here.", empty);
    add("p", `No completed ${sport} seasons yet. After your first season ends, your champions and all-time standings will appear here.`, empty);
    const action = add("button", "View current standings", empty, "button button-secondary");
    action.type = "button";
    action.addEventListener("click", () => {
      selectGroupView("standings");
      document.getElementById("group-tab-standings").focus();
    });
    return;
  }
  add("p", `${sport} · Completed seasons only. Current-season scores are in Standings.`, container, "input-hint");
  if (seasons.length) {
    add("h4", "Group champions");
    const list = add("ol", "", container, "group-history-champions");
    for (const season of seasons) {
      const item = add("li", "", list);
      add("span", String(season.season), item, "group-history-year");
      add("strong", season.champions.length ? season.champions.join(" & ") : "No champion", item);
      add("span", `${season.champions.length > 1 ? "Shared title · " : ""}${season.scoringOption === "vegas" ? "Upset Edge" : "Classic"}`, item, "input-hint");
    }
  }
  if (!standings.length) return;
  add("h4", "All-time standings");
  add("p", "Ranked by titles, then total points. Tied records share a rank.", container, "input-hint");
  const shell = add("div", "", container, "leaderboard-table-shell");
  shell.tabIndex = 0;
  shell.setAttribute("role", "region");
  shell.setAttribute("aria-label", "All-time group standings");
  const table = add("table", "", shell, "leaderboard-table group-history-table");
  const head = add("tr", "", add("thead", "", table));
  for (const label of ["Rank", "Player", "Titles", "Seasons", "Total points"]) {
    add("th", label, head).scope = "col";
  }
  const body = add("tbody", "", table);
  for (const entry of standings) {
    const row = add("tr", "", body);
    add("td", String(entry.rank), row);
    add("th", entry.leaderboardName, row).scope = "row";
    add("td", String(entry.titles), row);
    add("td", String(entry.seasons), row);
    add("td", formatLeaderboardScore(entry.total, state.groupLeaderboard.scoringOption === "vegas" ? 2 : 0), row);
  }
}

// Keep at most three summary requests in flight, and defer other groups on direct links.
async function loadDirectorySummaries() {
  const summaries = state.groupSummaries;
  if (!state.groupsLoaded || summaries === loadingSummaries) return;
  loadingSummaries = summaries;
  const queue = state.groups.filter(group => !summaries[group.groupId]);
  const current = () => state.signedIn && summaries === state.groupSummaries;
  async function loadNext() {
    while (queue.length && !state.activeGroupId && current()) {
      const group = queue.shift();
      const summary = await loadGroupSummary(group).catch(() => ({ failed: true }));
      if (!current()) return;
      summaries[group.groupId] ??= summary;
      renderGroupCards();
    }
  }
  try {
    await Promise.all(Array.from({ length: Math.min(3, queue.length) }, loadNext));
  } finally {
    if (loadingSummaries === summaries) loadingSummaries = null;
  }
}

async function refreshGroups(preferredGroupId = new URLSearchParams(window.location.search).get("group") || "") {
  const request = ++groupsRequest;
  const navigation = groupNavigationRequest;
  const status = document.getElementById("groups-status");
  if (status) status.textContent = "Loading your groups…";
  try {
    if (!await refreshGroupMemberships()) return;
    if (!state.signedIn || request !== groupsRequest) return;
    if (navigation !== groupNavigationRequest) preferredGroupId = state.activeGroupId;
    state.activeGroupId = state.groups.some(
      (group) => group.groupId === preferredGroupId,
    )
      ? preferredGroupId
      : "";
    state.groupLeaderboard = null;
    state.groupSummaries = {};
    if (!elements.groupCards) return;
    if (state.activeGroupId) {
      const params = new URLSearchParams(window.location.search);
      const view = params.get("group") === state.activeGroupId ? params.get("view") || "standings" : "standings";
      window.history.replaceState({}, "", groupPageUrl(state.activeGroupId, view));
    }
    elements.emptyGroups.textContent = "";
    elements.emptyGroups.title = "";
    renderGroups();
    if (preferredGroupId && !state.activeGroupId) status.textContent = "This group is no longer available to your account. Choose another group below.";
    if (state.activeGroupId) {
      const active = state.groups.find(group => group.groupId === state.activeGroupId);
      if (groupDisplaySport(active) !== SPORT) {
        window.location.replace(groupPageUrl(active.groupId, "standings", groupDisplaySport(active)));
        return;
      }
      await loadGroupLeaderboard(state.activeGroupId);
    } else {
      await loadDirectorySummaries();
    }
  } catch (error) {
    if (!state.signedIn || request !== groupsRequest) return;
    state.groups = [];
    state.groupsLoaded = false;
    updateGroupsNavigation();
    state.activeGroupId = "";
    state.groupLeaderboard = null;
    if (!elements.groupCards) throw error;
    renderGroups();
    elements.emptyGroups.textContent =
      "Your groups could not be loaded. Please refresh and try again.";
    elements.emptyGroups.title = error.message;
  }
}

function finishGroupExit(groupId, dialog) {
  state.groups = state.groups.filter(group => group.groupId !== groupId);
  updateGroupsNavigation();
  state.activeGroupId = "";
  state.groupLeaderboard = null;
  dialog.close();
  delete state.groupSummaries[groupId];
  showGroupsDirectory();
}
