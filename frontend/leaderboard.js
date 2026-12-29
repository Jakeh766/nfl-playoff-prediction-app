function updateHomeAction(entries) {
  if (PAGE !== "home") return;
  const action = document.getElementById("home-action");
  const ranked = entries || rankLeaderboardEntries(state.leaderboard?.entries || [], "classic");
  const saved = state.signedIn && state.leaderboardName && ranked.find(
    entry => entry.leaderboardName === state.leaderboardName && entry.hasPrediction !== false);
  const record = document.getElementById("home-record");
  record.hidden = !saved;
  if (saved) {
    const score = leaderboardScore(saved, "classic");
    document.getElementById("home-rank").textContent = saved.rank
      ? (saved.tied ? "T" : "#") + saved.rank : "—";
    document.getElementById("home-points").textContent = formatLeaderboardScore(score.total);
    document.getElementById("home-projected").textContent = formatLeaderboardScore(score.projected, 1);
  }
  let draft = false;
  const season = state.predictionWindow?.season;
  if (season && !state.predictionsLocked) {
    try {
      const owner = state.signedIn && decodeJwtPayload(loadAuthSession()?.accessToken).sub;
      draft = Boolean(state.signedIn
        ? owner && localStorage.getItem(`picks.draft.${owner}.${SPORT}.${season}`)
        : sessionStorage.getItem(`picks.guest.${SPORT}.${season}`));
    } catch { /* Storage can be disabled. The editor still works. */ }
  }
  const standings = state.predictionsLocked && !saved;
  action.textContent = standings ? "View standings" : draft ? "Resume draft"
    : saved ? "View my bracket" : "Make my picks";
  action.href = standings ? routeHref("/leaderboard")
    : routeHref("/picks") + (draft ? "#resume-draft" : saved ? "#saved" : "");
}

function renderHomeGroups() {
  if (PAGE !== "home") return;
  const list = document.getElementById("home-memberships");
  const groups = state.signedIn && state.groupsLoaded
    ? state.groups.filter(group => (group.sports || ["nfl"]).includes(SPORT)).slice(0, 3) : [];
  list.replaceChildren();
  document.getElementById("home-group-start").hidden = Boolean(groups.length);
  for (const group of groups) {
    const link = document.createElement("a");
    link.href = groupPageUrl(group.groupId);
    const name = document.createElement("strong");
    name.textContent = group.groupName;
    const stats = document.createElement("span");
    stats.textContent = "View standings";
    link.append(name, stats);
    list.append(link);
    apiRequest(`/api/groups/${encodeURIComponent(group.groupId)}/leaderboard`).then(board => {
      if (!link.isConnected || !state.signedIn) return;
      const count = board.members.length;
      const rank = groupCurrentRank(board);
      stats.textContent = rank ? `#${rank} of ${count}` : `${count} ${count === 1 ? "member" : "members"}`;
    }).catch(() => {}); // Keep a working link if the preview is unavailable.
  }
}

function renderLeaderboard() {
  const leaderboard = state.leaderboard;
  const mode = state.leaderboardScoringMode || "classic";
  const entries = rankLeaderboardEntries(leaderboard?.entries || [], mode);
  updateHomeAction(entries);
  elements.leaderboardTableShell.classList.toggle("hidden", !entries.length);
  elements.emptyLeaderboard.classList.toggle("hidden", Boolean(entries.length));
  renderLeaderboardRows(elements.leaderboardBody, entries, mode);

  if (leaderboard) elements.leaderboardStatus.textContent = seasonStatusText(leaderboard.status);
}

const LOCAL_PREVIEW_LEADERBOARD_NAMES = [
  "Gridiron Jake",
  "Sunday Sam",
  "Fourth Down Alex",
  "Pocket Pass Pat",
  "Red Zone Riley",
  "Play Action Avery",
  "Goal Line Jordan",
  "Two Minute Taylor",
  "Blitz Pickup Blake",
  "Hail Mary Harper",
  "Sideline Casey",
  "Audible Morgan",
  "First Down Finley",
  "Wild Card Quinn",
  "Overtime Parker",
  "End Zone Emery",
];

function createPreviewPublicBracket(leaderboardName, variant = 0) {
  const rotate = (teams, amount) => {
    const shift = amount % teams.length;
    return [...teams.slice(shift), ...teams.slice(0, shift)];
  };
  const afc = rotate([
    "Kansas City Chiefs",
    "Buffalo Bills",
    "Baltimore Ravens",
    "Houston Texans",
    "Los Angeles Chargers",
    "Cincinnati Bengals",
    "Miami Dolphins",
  ], variant);
  const nfc = rotate([
    "Philadelphia Eagles",
    "Detroit Lions",
    "Los Angeles Rams",
    "Tampa Bay Buccaneers",
    "Green Bay Packers",
    "Minnesota Vikings",
    "Seattle Seahawks",
  ], variant * 2);
  const conferencePicks = (seeds) => ({
    "wc-2-7": seeds[1],
    "wc-3-6": seeds[2],
    "wc-4-5": seeds[3],
    "div-1": seeds[0],
    "div-2": seeds[1],
    conf: seeds[0],
  });
  return {
    leaderboardName,
    savedAt: Date.UTC(2026, 7, 28, 12) - variant * 60_000,
    seeds: { AFC: afc, NFC: nfc },
    picks: {
      AFC: conferencePicks(afc),
      NFC: conferencePicks(nfc),
      superBowl: variant % 2 ? nfc[0] : afc[0],
    },
    bracketBuilt: true,
    score: {
      status: "Preseason — scoring has not started",
      regularSeason: 0,
      playoffs: 0,
      total: 0,
      possible: 0,
      maximum: 300,
    },
  };
}

async function loadLeaderboard() {
  try {
    state.leaderboard = await apiRequest("/api/leaderboard");
  } catch (error) {
    if (LOCAL_PREVIEW && !IS_NBA) {
      state.leaderboard = {
        status: "Preseason — scoring has not started",
        entries: LOCAL_PREVIEW_LEADERBOARD_NAMES.map((leaderboardName) => ({
          rank: 1,
          leaderboardName,
          regularSeason: 0,
          playoffs: 0,
          total: 0,
        })),
      };
      state.leaderboard.entries.forEach((entry, index) => {
        entry.bracket = createPreviewPublicBracket(entry.leaderboardName, index);
        entry.scores = { classic: { regularSeason: 0, playoffs: 0, total: 0 },
          vegas: { regularSeason: 0, playoffs: 0, total: 0 } };
        entry.bracket.vegasScore = { total: 0 };
      });
    } else {
      state.leaderboard = null;
      updateHomeAction();
      elements.leaderboardStatus.textContent =
        "The leaderboard could not be loaded. Please refresh and try again.";
      elements.emptyLeaderboard.classList.add("hidden");
      elements.leaderboardTableShell.classList.add("hidden");
      elements.leaderboardStatus.title = error.message;
      return;
    }
  }
  renderLeaderboard();
}
