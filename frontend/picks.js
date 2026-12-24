async function refreshSavedPrediction() {
  const session = editorSession;
  state.predictionLoading = true;
  state.predictionLoadFailed = false;
  updateSaveState();
  try {
    const prediction = await apiRequest("/api/prediction");
    if (session !== editorSession) return;
    state.savedPrediction = prediction;
  } catch (error) {
    if (session !== editorSession) return;
    if (error.status === 404) state.savedPrediction = null;
    else state.predictionLoadFailed = true;
  }
  state.predictionLoading = false;
  if (state.predictionWindow?.locked && state.savedPrediction && !state.predictionLoadFailed) {
    loadPredictionIntoEditor(false);
  }
  elements.predictionLoadError.classList.toggle("hidden", !state.predictionLoadFailed);
  elements.predictionLoadError.textContent = state.predictionLoadFailed
    ? "Your saved bracket could not be loaded. Refresh before saving or sharing."
    : "";
  updateSaveState();
}

function shuffled(values) {
  const result = [...values];
  for (let index = result.length - 1; index > 0; index -= 1) {
    const swapIndex = Math.floor(Math.random() * (index + 1));
    [result[index], result[swapIndex]] = [result[swapIndex], result[index]];
  }
  return result;
}

function randomTeam(teams) {
  const availableTeams = teams.filter(Boolean);
  return availableTeams[Math.floor(Math.random() * availableTeams.length)];
}

function projectedWins(team) {
  return Number(state.winTotals[team] ?? 0);
}

const PROJECTION_HELP_TEXT =
  "Teams are ordered by projected regular-season wins.";

function sortTeamsByProjection(teams) {
  return [...teams].sort(
    (a, b) => projectedWins(b) - projectedWins(a) || a.localeCompare(b),
  );
}

async function loadWinTotals() {
  elements.oddsStatus.textContent =
    `${PROJECTION_HELP_TEXT} Using the bundled preseason sportsbook snapshot while live odds load…`;
  if (!elements.predictor.classList.contains("hidden")) renderSeedSelectors();

  try {
    const response = await fetch(sportUrl("/api/win-totals"), { cache: "no-store" });
    if (!response.ok) throw new Error("Odds endpoint unavailable");

    const data = await response.json();
    if (data.apiVersion !== 2) {
      throw new Error("The odds API version does not match this frontend.");
    }
    if (!data.totals || Object.keys(data.totals).length < (IS_NBA ? 30 : 32)) {
      throw new Error("Incomplete odds response");
    }

    state.winTotals = { ...FALLBACK_WIN_TOTALS, ...data.totals };
    state.oddsSource = data.source;
    const sourceLabel =
      data.status === "live"
        ? "Live"
        : data.status === "cached"
          ? "Cached"
          : "Fallback";
    elements.oddsStatus.textContent = `${PROJECTION_HELP_TEXT} ${sourceLabel} projections from ${data.source}.`;
    elements.oddsStatus.title = data.message || "";
  } catch (error) {
    const isMismatchedApi = error.message.includes("does not match");
    elements.oddsStatus.textContent = isMismatchedApi
      ? `${PROJECTION_HELP_TEXT} The odds API and frontend versions do not match. Deploy the latest dev build.`
      : `${PROJECTION_HELP_TEXT} Live odds are unavailable; using the bundled preseason sportsbook snapshot.`;
    elements.oddsStatus.title = error.message;
  }
}

function renderSeedSelectors() {
  renderConferenceSeeds(CONFERENCES[0], elements.afcSeeds);
  renderConferenceSeeds(CONFERENCES[1], elements.nfcSeeds);
}

function completeSeedRow(row, selectedTeam, control, placeholder) {
  const logoSlot = document.createElement("span");
  logoSlot.className = "seed-logo-slot";
  if (selectedTeam) {
    const logo = createTeamLogo(selectedTeam, "seed-team-logo");
    logo.alt = "";
    logo.setAttribute("aria-hidden", "true");
    logoSlot.append(logo);
  }

  const name = document.createElement("span");
  name.className = "seed-team-name";
  name.textContent = selectedTeam || placeholder;

  const chevron = document.createElement("span");
  chevron.className = "seed-chevron";
  chevron.setAttribute("aria-hidden", "true");

  row.append(logoSlot, name, chevron, control);
  if (selectedTeam) {
    row.classList.add("has-team");
    setTeamRowColor(row, selectedTeam);
  }
}

function renderConferenceSeeds(conference, container) {
  cancelSeedDrag?.();
  if (IS_NBA) return renderNbaSeeds(conference, container);
  closeTeamCombobox();
  container.innerHTML = "";

  const divisionHeading = document.createElement("div");
  divisionHeading.className = "seed-group-heading";
  divisionHeading.innerHTML =
    "<strong>Division winners</strong>";
  container.appendChild(divisionHeading);

  const divisionGrid = document.createElement("div");
  divisionGrid.className = "division-winner-grid";
  DIVISION_ORDER.forEach((division) => {
    const field = document.createElement("div");
    field.className = "division-winner-field";

    const label = document.createElement("span");
    label.textContent = `${conference} ${division}`;

    const control = document.createElement("div");
    control.className = "logo-select-control";
    const selectedTeam = state.divisionWinners[conference][division];
    const button = document.createElement("button");
    button.type = "button";
    button.className = "division-combobox";
    button.dataset.conference = conference;
    button.dataset.division = division;
    if (selectedTeam) {
      const logo = createTeamLogo(selectedTeam, "select-team-logo");
      logo.alt = "";
      logo.setAttribute("aria-hidden", "true");
      button.appendChild(logo);
    } else {
      const placeholderLogo = document.createElement("span");
      placeholderLogo.className = "select-logo-placeholder";
      placeholderLogo.textContent = "—";
      button.appendChild(placeholderLogo);
    }
    const selectedName = document.createElement("span");
    selectedName.className = `division-combobox-name${selectedTeam ? "" : " is-placeholder"}`;
    selectedName.textContent = selectedTeam || `Select ${division} winner`;
    const chevron = document.createElement("span");
    chevron.className = "seed-chevron";
    chevron.setAttribute("aria-hidden", "true");
    button.append(selectedName, chevron);
    control.append(button);
    createTeamCombobox({
      anchor: control,
      button,
      id: `division-${conference.toLowerCase()}-${division.toLowerCase()}`,
      label: `${conference} ${division} winner`,
      placeholder: `Select ${division} winner`,
      selected: selectedTeam,
      groups: [{ teams: DIVISION_TEAMS[conference][division] }],
      disabled: state.predictionsLocked,
      onSelect: (team) => handleDivisionWinnerChange(conference, division, team),
    });
    field.append(label, control);
    divisionGrid.appendChild(field);
  });
  container.appendChild(divisionGrid);

  if (!divisionWinnersComplete(conference)) return;
  const seedingHeading = document.createElement("div");
  seedingHeading.className = "seed-group-heading seed-order-group";
  seedingHeading.innerHTML =
    "<strong>Rank division winners</strong><span>Drag teams to reorder</span>";
  container.appendChild(seedingHeading);

  const divisionWinnerTeams = new Set(Object.values(state.divisionWinners[conference]).filter(Boolean));
  const winnerGroups = [{ teams: [...divisionWinnerTeams] }];
  const wildCardGroups = DIVISION_ORDER.map((division) => ({
    label: `${conference} ${division}`,
    teams: DIVISION_TEAMS[conference][division].filter(team => !divisionWinnerTeams.has(team)),
  }));
  for (let index = 0; index < 7; index += 1) {
    if (index === 4) {
      const group = document.createElement("div");
      group.className = "seed-group-heading wild-card-group";
      group.innerHTML =
        "<strong>Wild cards</strong><span>Seeds 5–7</span>";
      container.appendChild(group);
    }

    const selectedSeedTeam = state.seeds[conference][index];
    appendSeedRow({
      conference,
      container,
      index,
      selected: selectedSeedTeam,
      groups: index < 4 ? winnerGroups : wildCardGroups,
      disabled: state.predictionsLocked,
      placeholder: index < 4 ? `Select seed ${index + 1}` : "Select a wild-card team",
    });
  }
}

function handleSeedChange(conference, index, team) {
  if (state.predictionsLocked || !TEAMS[conference].includes(team)) return;
  const seeds = state.seeds[conference];
  if (seeds[index] === team) return;
  if (!IS_NBA) {
    const winner = Object.values(state.divisionWinners[conference]).includes(team);
    if (!divisionWinnersComplete(conference) || winner !== (index < 4)) return;
  }
  const previousIndex = seeds.indexOf(team);
  const swap = previousIndex >= 0 && seeds[index];
  rememberEditor(swap ? `${team} and ${swap} swap` : `${team} at seed #${index + 1}`);
  if (previousIndex >= 0) seeds[previousIndex] = seeds[index];
  seeds[index] = team;
  refreshAfterSeeding(conference);
}

function handleDivisionWinnerChange(conference, division, team) {
  if (state.predictionsLocked || IS_NBA || !DIVISION_TEAMS[conference][division].includes(team)) return;
  const winners = state.divisionWinners[conference];
  const previous = winners[division];
  if (previous === team) return;
  const seeds = state.seeds[conference];
  const winnerIndex = previous ? seeds.indexOf(previous) : -1;
  const wildCardIndex = seeds.indexOf(team);
  rememberEditor(wildCardIndex >= 4 && winnerIndex >= 0
    ? `${team} and ${previous} swap` : `${team} as ${conference} ${division} winner`);
  winners[division] = team;
  if (winnerIndex >= 0) seeds[winnerIndex] = team;
  if (wildCardIndex >= 4) seeds[wildCardIndex] = previous;
  refreshAfterSeeding(conference);
}

function refreshAfterSeeding(conference) {
  // Reuse the game's normal advancement rules to discard only invalid picks.
  if (state.bracketBuilt) {
    const countPicks = () => Object.keys(state.picks[conference]).length + Number(Boolean(state.picks.superBowl));
    const before = countPicks();
    renderBracket(conference);
    const cleared = before - countPicks();
    if (cleared) showToast(`Matchups changed. Pick ${cleared} ${cleared === 1 ? "winner" : "winners"} again.`);
  }
  elements.seedingMessage.textContent = "";
  finishEditorEdit();
  renderConferenceSeeds(
    conference,
    conference === CONFERENCES[0] ? elements.afcSeeds : elements.nfcSeeds,
  );
}

function divisionWinnersComplete(conference) {
  return Object.values(state.divisionWinners[conference]).every(Boolean);
}

function divisionSeedingComplete(conference) {
  const winners = Object.values(state.divisionWinners[conference]);
  const seeded = state.seeds[conference].slice(0, 4);
  return (
    divisionWinnersComplete(conference) &&
    seeded.every(Boolean) &&
    new Set(seeded).size === 4 &&
    seeded.every((team) => winners.includes(team))
  );
}

function validateSeeding() {
  for (const conference of CONFERENCES) {
    const selections = state.seeds[conference];
    if (!IS_NBA && !divisionWinnersComplete(conference)) {
      return `Choose the ${conference} North, South, East, and West winners first.`;
    }
    if (!IS_NBA && !divisionSeedingComplete(conference)) {
      return `Rank all four ${conference} division winners as seeds 1–4.`;
    }
    if (selections.some((team) => !team)) {
      return `Choose all ${SEED_COUNT} ${conference} playoff teams first.`;
    }
    if (new Set(selections).size !== selections.length) {
      return `Each ${conference} team can only be seeded once.`;
    }
  }
  return "";
}

function buildBracket() {
  if (state.predictionsLocked) {
    showToast("Brackets are locked for the season.");
    return;
  }
  const error = validateSeeding();
  elements.seedingMessage.textContent = error;
  if (error) return;

  const firstBuild = !state.bracketBuilt;
  if (firstBuild) {
    rememberEditor("bracket creation");
    state.picks = createEmptyPicks();
    window.siteAnalytics?.track("bracket_created", { bracketType: SPORT });
  }
  state.bracketBuilt = true;
  renderBracket();
  elements.bracketSection.classList.remove("hidden");
  if (elements.fieldStep) elements.fieldStep.hidden = true;
  if (firstBuild) finishEditorEdit();
  else updateSaveState();
  requestAnimationFrame(() => {
    elements.bracketSection.scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

function randomizeBracket() {
  if (!TEST_MODE || state.predictionsLocked) return;

  rememberEditor("random bracket");
  state.divisionWinners = createEmptyDivisionWinners();
  state.seeds = emptySeeds();
  state.picks = createEmptyPicks();

  for (const conference of CONFERENCES) {
    if (IS_NBA) {
      state.seeds[conference] = shuffled(TEAMS[conference]).slice(0, 8);
      continue;
    }
    for (const division of DIVISION_ORDER) {
      state.divisionWinners[conference][division] = randomTeam(
        DIVISION_TEAMS[conference][division],
      );
    }

    const divisionWinners = Object.values(state.divisionWinners[conference]);
    const wildCards = shuffled(
      TEAMS[conference].filter((team) => !divisionWinners.includes(team)),
    ).slice(0, 3);
    state.seeds[conference] = [...shuffled(divisionWinners), ...wildCards];
  }

  state.bracketBuilt = true;

  for (const conference of CONFERENCES) {
    let games = getConferenceGames(conference);
    games.wildCard.forEach((game) => {
      state.picks[conference][game.id] = randomTeam(game.teams).name;
    });

    games = getConferenceGames(conference);
    games.divisional.forEach((game) => {
      state.picks[conference][game.id] = randomTeam(game.teams).name;
    });

    games = getConferenceGames(conference);
    const championship = games.championship[0];
    state.picks[conference][championship.id] = randomTeam(
      championship.teams,
    ).name;
  }

  state.picks.superBowl = randomTeam([
    getConferenceWinner(CONFERENCES[0]),
    getConferenceWinner(CONFERENCES[1]),
  ]).name;

  elements.seedingMessage.textContent = "";
  if (elements.fieldStep) elements.fieldStep.hidden = true;
  renderSeedSelectors();
  renderBracket();
  elements.bracketSection.classList.remove("hidden");
  finishEditorEdit();
  showToast("Random bracket ready.");

  requestAnimationFrame(() => {
    elements.bracketSection.scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

function getConferenceGames(conference) {
  return buildConferenceGames(state.seeds, state.picks, conference);
}

function clearInvalidDownstreamPicks(conference, games) {
  const picks = state.picks[conference];
  const orderedGames = [...games.wildCard, ...games.divisional, ...games.championship];
  orderedGames.forEach((game) => {
    if (picks[game.id] && !game.teams.some((team) => team?.name === picks[game.id])) {
      delete picks[game.id];
    }
  });

  const conferenceWinner = getConferenceWinner(conference, games);
  if (
    state.picks.superBowl &&
    !CONFERENCES.some((side) => {
      const winner = side === conference ? conferenceWinner : getConferenceWinner(side);
      return winner?.name === state.picks.superBowl;
    })
  ) {
    state.picks.superBowl = "";
  }
}

function getConferenceWinner(conference, precomputedGames) {
  const games = precomputedGames || getConferenceGames(conference);
  const final = games.championship[0];
  return final.teams.find((team) => team?.name === state.picks[conference].conf) || null;
}

function renderBracket(changedConference = null) {
  for (const conference of CONFERENCES) {
    if (changedConference && changedConference !== conference) continue;
    const games = getConferenceGames(conference);
    clearInvalidDownstreamPicks(conference, games);
    const container = conference === CONFERENCES[0] ? elements.afcBracket : elements.nfcBracket;
    renderConferenceBracket(conference, container, games);
  }
  renderSuperBowl();
}

function renderConferenceBracket(conference, container, games) {
  container.innerHTML = "";
  const rounds = [
    { key: "wildCard", label: IS_NBA ? "First Round" : "Wild Card" },
    { key: "divisional", label: IS_NBA ? "Conference Semifinals" : "Divisional" },
    { key: "championship", label: `${conference} champion` },
  ];

  rounds.forEach(({ key, label }) => {
    const round = document.createElement("div");
    round.className = `round ${key === "wildCard" ? "wild-card" : key}`;

    const heading = document.createElement("div");
    heading.className = "round-label";
    heading.textContent = label;
    round.appendChild(heading);

    games[key].forEach((game) => {
      round.appendChild(createGameCard(conference, game));
    });
    container.appendChild(round);
  });
}

function createGameCard(conference, game, isSuperBowl = false) {
  const card = document.createElement("div");
  card.className = "game-card";

  card.setAttribute("role", "group");
  card.setAttribute("aria-label", game.title);

  const selectedTeam = isSuperBowl
    ? state.picks.superBowl
    : state.picks[conference][game.id];

  teamsInBracketDisplayOrder(game.teams).forEach((team, index) => {
    const button = document.createElement("button");
    button.className = "team-pick";
    button.type = "button";
    button.disabled = !team || state.predictionsLocked;

    if (team) {
      const isSelected = team.name === selectedTeam;
      button.setAttribute("aria-pressed", String(isSelected));
      button.setAttribute(
        "aria-label",
        isSuperBowl
          ? `Choose ${team.name} as ${FINAL_NAME} champion`
          : `Choose ${team.name} to win ${game.title}`,
      );
      if (isSelected) button.classList.add("selected");
    }

    const seed = document.createElement("span");
    seed.className = "team-seed";
    seed.textContent = team?.seed || "–";

    const name = document.createElement("span");
    name.className = "team-name";
    name.textContent = team
      ? getTeamNickname(team.name)
      : "TBD";
    if (team) button.title = team.name;

    const check = document.createElement("span");
    check.className = "pick-check";
    check.textContent = team && team.name === selectedTeam ? "✓" : "";

    if (team) {
      button.append(
        seed,
        createTeamLogo(team.name, "bracket-team-logo"),
        name,
        check,
      );
    } else {
      const emptyLogo = document.createElement("span");
      emptyLogo.className = "bracket-logo-placeholder";
      button.append(seed, emptyLogo, name, check);
    }
    if (team) {
      button.addEventListener("click", () => handleGamePick(conference, game.id, team.name, isSuperBowl));
    }
    card.appendChild(button);
  });

  return card;
}

function handleGamePick(conference, gameId, teamName, isSuperBowl) {
  if (state.predictionsLocked) return;
  if ((isSuperBowl ? state.picks.superBowl : state.picks[conference][gameId]) === teamName) return;
  const wasComplete = allGamesPicked();
  const pickingFinalist = !isSuperBowl && gameId === "conf";
  const hadBothFinalists = pickingFinalist && CONFERENCES.every(side => getConferenceWinner(side));

  rememberEditor(`${teamName} game pick`);
  if (isSuperBowl) {
    state.picks.superBowl = teamName;
    renderSuperBowl();
  } else {
    state.picks[conference][gameId] = teamName;
    renderBracket(conference);
  }
  finishEditorEdit();

  if (!wasComplete && allGamesPicked()) {
    window.siteAnalytics?.track("bracket_completed", { bracketType: SPORT });
  }

  if (pickingFinalist && !hadBothFinalists && CONFERENCES.every(side => getConferenceWinner(side))) {
    requestAnimationFrame(() => {
      elements.superBowlGame.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  }
}

function renderSuperBowl() {
  const afcWinner = getConferenceWinner(CONFERENCES[0]);
  const nfcWinner = getConferenceWinner(CONFERENCES[1]);
  const missingFinalists = [
    !afcWinner ? `${CONFERENCES[0]} champion` : "",
    !nfcWinner ? `${CONFERENCES[1]} champion` : "",
  ].filter(Boolean);

  elements.superBowlStatus.textContent = missingFinalists.length
    ? `Choose the ${missingFinalists.join(" and ")} to unlock the final.`
    : state.picks.superBowl ? "" : "Pick your champion.";

  const game = {
    id: "super-bowl",
    title: afcWinner && nfcWinner ? `Pick the ${FINAL_NAME} champion` : FINAL_NAME,
    teams: [afcWinner, nfcWinner],
  };
  elements.superBowlGame.innerHTML = "";
  elements.superBowlGame.appendChild(createGameCard("", game, true));

  const champion = state.picks.superBowl;
  const championName = elements.championDisplay.querySelector("strong");
  const existingLogo = elements.championDisplay.querySelector(".champion-logo");
  if (existingLogo) existingLogo.remove();
  if (champion) {
    const championLogo = createTeamLogo(champion, "champion-logo");
    elements.championDisplay.insertBefore(
      championLogo,
      elements.championDisplay.querySelector("p"),
    );
  }
  championName.textContent = champion || "Make your final pick";
  elements.championDisplay.classList.toggle("empty", !champion);
}

function allGamesPicked() {
  for (const conference of CONFERENCES) {
    const picks = state.picks[conference];
    const required = IS_NBA ? ["r1-1-8", "r1-4-5", "r1-2-7", "r1-3-6", "div-1", "div-2", "conf"] : ["wc-2-7", "wc-3-6", "wc-4-5", "div-1", "div-2", "conf"];
    if (required.some((id) => !picks[id])) return false;
  }
  return Boolean(state.picks.superBowl);
}

async function savePrediction() {
  if (state.predictionsLocked || state.predictionSaving || state.predictionDeleting || state.predictionLoading || state.predictionLoadFailed) return;
  if (state.savedPrediction && !predictionHasUnsavedChanges()) return;
  if (!state.signedIn) {
    showAuthPanel("signIn", "Sign in to save this prediction to your account.");
    openAccountModal(elements.loginEmail);
    return;
  }
  if (!state.bracketBuilt) {
    showToast("Build your bracket before saving.");
    return;
  }
  if (!allGamesPicked()) {
    showToast("Pick a winner in every playoff game first.");
    return;
  }
  if (!state.leaderboardName) {
    openLeaderboardNameDialog(true);
    return;
  }

  const prediction = editablePrediction();
  const session = editorSession;

  state.predictionSaving = true;
  updateSaveState();
  try {
    const saved = await apiRequest("/api/prediction", {
      method: "PUT",
      body: JSON.stringify(prediction),
    });
    if (session !== editorSession) return;
    state.savedAt = saved.savedAt;
    state.savedPrediction = saved;
    persistEditorDraft();
    if (state.predictionsLocked) loadPredictionIntoEditor(false);
    window.siteAnalytics?.track("prediction_saved", { bracketType: SPORT });
    updateSaveState();
    if (elements.leaderboardBody) await loadLeaderboard();
    if (PAGE === "leaderboard" && state.activeGroupId) await loadGroupLeaderboard();
    showToast("Prediction saved");
  } catch (error) {
    updateSaveState();
    showToast(`Could not save: ${error.message}`);
  } finally {
    state.predictionSaving = false;
    updateSaveState();
  }
}

// Compare editable data, excluding scores and server metadata. Key ordering is
// immaterial; arrays retain their seeding order. Older records may omit divisions.
function predictionSnapshot(prediction, includeDivisions) {
  const ordered = (value) => Array.isArray(value) ? value.map(ordered)
    : value && typeof value === "object"
      ? Object.fromEntries(Object.keys(value).sort().map(key => [key, ordered(value[key])]))
      : value;
  return JSON.stringify(ordered({ seeds: prediction.seeds, picks: prediction.picks,
    bracketBuilt: Boolean(prediction.bracketBuilt),
    ...(includeDivisions ? { divisionWinners: prediction.divisionWinners } : {}) }));
}

function predictionHasUnsavedChanges() {
  const saved = state.savedPrediction;
  // NBA persists no division winners; its empty server object and the editor's
  // empty conference objects describe the same bracket.
  const includeDivisions = !IS_NBA && Boolean(saved?.divisionWinners);
  return !saved || predictionSnapshot(state, includeDivisions) !==
    predictionSnapshot(saved, includeDivisions);
}

function canShareEditorPrediction(dirty = predictionHasUnsavedChanges()) {
  return Boolean(state.signedIn && state.savedPrediction && !state.predictionLoadFailed &&
    !state.predictionLoading && !state.predictionSaving && !state.predictionDeleting && !dirty);
}

function updateSaveState() {
  if (!elements.saveState) return;
  const saved = state.savedPrediction;
  const dirty = predictionHasUnsavedChanges();
  updateEditorTools(dirty);
  if (elements.fieldStep) updatePickSteps();
  const clean = Boolean(saved && !dirty);
  state.savedAt = saved?.savedAt ?? null;
  elements.saveState.classList.toggle("saved", clean);
  const time = elements.saveState.querySelector("time");
  time.removeAttribute("datetime");
  if (clean && state.savedAt != null) {
    const date = new Date(state.savedAt);
    time.dateTime = date.toISOString();
    time.textContent = "Saved " + new Intl.DateTimeFormat(undefined, {
      year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    }).format(date);
  } else {
    time.textContent = saved && !state.predictionsLocked ? "Unsaved changes" : "Not saved yet";
  }
  elements.savePrediction.textContent = state.predictionSaving ? "Saving…"
    : saved ? "Save changes" : "Save prediction";
  elements.savePrediction.disabled = state.predictionsLocked || state.predictionSaving ||
    state.predictionDeleting || state.predictionLoading || state.predictionLoadFailed || clean;
  elements.savePrediction.setAttribute("aria-busy", String(state.predictionSaving));
  const share = elements.bracketShareSlot.querySelector("button");
  if (share) share.disabled = !canShareEditorPrediction(dirty) || share.getAttribute("aria-busy") === "true";
  const help = state.predictionLoadFailed ? "Refresh before sharing"
    : !saved ? "Save your prediction before sharing"
    : dirty ? "Save changes before sharing" : "";
  elements.bracketShareHelp.textContent = help;
  if (share) share.title = help;
  elements.predictionSettings.classList.toggle("hidden", !state.signedIn || !saved);
  elements.deletePrediction.disabled = state.predictionSaving || state.predictionDeleting;
}

function showField() {
  elements.fieldStep.hidden = false;
  updatePickSteps();
  elements.stepField.focus({ preventScroll: true });
  elements.stepField.scrollIntoView({ block: "start" });
}

function reviewPicks() {
  elements.fieldStep.hidden = true;
  updatePickSteps();
  elements.reviewSummary.closest(".final-actions").scrollIntoView({ block: "end" });
  const target = elements.savePrediction.disabled
    ? elements.bracketShareSlot.querySelector("button:enabled") : elements.savePrediction;
  target?.focus({ preventScroll: true });
}

function goToNextPick() {
  let next;
  if (!elements.fieldStep.hidden) {
    if (!validateSeeding()) return elements.stepGames.click();
    next = elements.fieldStep.querySelector(
      '.division-combobox:enabled:has(.is-placeholder), .seed-row:not(.has-team) .seed-combobox:enabled');
  } else {
    if (allGamesPicked()) return reviewPicks();
    next = elements.bracketSection.querySelector(".game-card:not(:has(.selected)) .team-pick:enabled");
  }
  next?.focus({ preventScroll: true });
  next?.scrollIntoView({ block: "center" });
}

function updatePickSteps() {
  const { stepField, stepGames, stepReview, fieldStep, pickProgress } = elements;
  const complete = state.bracketBuilt && allGamesPicked();
  const editing = !fieldStep.hidden;
  const fieldReady = !validateSeeding();
  const locked = state.predictionsLocked;
  elements.bracketSection.classList.toggle("hidden", editing || !state.bracketBuilt);
  const active = editing ? stepField : complete ? stepReview : stepGames;
  for (const step of [stepField, stepGames, stepReview]) {
    if (active === step) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
  }
  stepGames.disabled = !state.bracketBuilt && (locked || !fieldReady);
  stepReview.disabled = !complete;
  stepReview.lastChild.textContent = locked ? "Review" : "Review & save";
  elements.editSeeds.textContent = locked ? "View teams" : "Edit teams";
  elements.buildBracket.textContent = state.bracketBuilt ? "Back to bracket" : "Build bracket";
  elements.buildBracket.disabled = locked || !fieldReady;
  elements.reviewSummary.textContent = complete
    ? `${getTeamNickname(state.picks[CONFERENCES[0]].conf)} vs ${getTeamNickname(state.picks[CONFERENCES[1]].conf)} · ${getTeamNickname(state.picks.superBowl)} win`
    : "";
  elements.savePrediction.hidden = !complete;
  pickProgress.disabled = locked;
  if (editing) {
    const selected = CONFERENCES.reduce((sum, side) => sum + (IS_NBA
      ? state.seeds[side].filter(Boolean).length
      : Object.values(state.divisionWinners[side]).filter(Boolean).length +
        state.seeds[side].slice(4).filter(Boolean).length), 0);
    const count = SEED_COUNT * 2;
    pickProgress.textContent = fieldReady ? (state.bracketBuilt ? "View bracket →" : "Build bracket →")
      : selected === count ? "Rank winners →" : `${selected} of ${count} teams`;
  } else {
    const picked = CONFERENCES.reduce((sum, side) => sum + Object.values(state.picks[side]).filter(Boolean).length,
      Number(Boolean(state.picks.superBowl)));
    pickProgress.textContent = complete ? "Review bracket →" : `${picked} of ${IS_NBA ? 15 : 13} picks`;
  }
  pickProgress.title = editing && fieldReady ? "Open bracket"
    : complete && !editing ? "Review your picks" : "Jump to next pick";
}

function initializePredictionActions() {
  initializeEditorTools();
  elements.stepField.addEventListener("click", showField);
  elements.editSeeds.addEventListener("click", showField);
  elements.stepGames.addEventListener("click", () => {
    if (!state.bracketBuilt) return buildBracket();
    elements.fieldStep.hidden = true;
    updatePickSteps();
    elements.bracketSection.scrollIntoView({ block: "start" });
  });
  elements.stepReview.addEventListener("click", reviewPicks);
  elements.pickProgress.addEventListener("click", goToNextPick);
  const share = createPredictionShareButton(() => state.leaderboardName, "picks", "classic", "Share bracket", {
    canShare: canShareEditorPrediction, onSettled: updateSaveState,
  });
  share.id = "share-bracket";
  share.setAttribute("aria-describedby", "bracket-share-help");
  elements.bracketShareSlot.prepend(share);
  elements.deletePrediction.addEventListener("click", () => {
    elements.deletePredictionConfirmation.classList.remove("hidden");
    elements.deletePrediction.classList.add("hidden");
    elements.cancelDeletePrediction.focus();
  });
  elements.cancelDeletePrediction.addEventListener("click", resetPredictionDeletion);
  elements.confirmDeletePrediction.addEventListener("click", deletePrediction);
  elements.accountDialog.addEventListener("close", () => {
    if (!state.predictionDeleting) resetPredictionDeletion();
  });
  updateSaveState();
}

function resetPredictionDeletion() {
  elements.deletePredictionConfirmation.classList.add("hidden");
  elements.deletePrediction.classList.remove("hidden");
  elements.deletePredictionMessage.textContent = "";
  elements.deletePrediction.focus();
}

function loadPredictionIntoEditor(scrollToPredictor = true, stored = state.savedPrediction) {
  closeAccountModal();
  elements.seedingMessage.textContent = "";
  state.seeds = stored?.seeds
    ? clone(stored.seeds)
    : emptySeeds();
  state.divisionWinners = stored?.divisionWinners
    ? clone(stored.divisionWinners)
    : createEmptyDivisionWinners();

  if (stored?.seeds && !stored?.divisionWinners) {
    for (const conference of CONFERENCES) {
      stored.seeds[conference].slice(0, 4).forEach((team) => {
        const division = TEAM_DIVISIONS[team]?.split(" ")[1];
        if (division) state.divisionWinners[conference][division] = team;
      });
    }
  }

  state.picks = stored?.picks ? clone(stored.picks) : createEmptyPicks();
  const wasBuilt = state.bracketBuilt;
  state.bracketBuilt = Boolean(stored?.bracketBuilt);
  if (elements.fieldStep && (!state.bracketBuilt || !wasBuilt || stored === state.savedPrediction)) {
    elements.fieldStep.hidden = state.bracketBuilt;
  }
  state.savedAt = stored?.savedAt || null;

  elements.predictor.classList.remove("hidden");
  renderSeedSelectors();

  if (state.bracketBuilt && !validateSeeding()) {
    renderBracket();
    elements.bracketSection.classList.remove("hidden");
    updateSaveState();
  } else {
    elements.bracketSection.classList.add("hidden");
    updateSaveState();
  }

  if (scrollToPredictor) {
    requestAnimationFrame(() => {
      elements.predictor.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }
}

async function deletePrediction() {
  if (!state.savedPrediction || state.predictionDeleting || state.predictionSaving) return;
  const session = editorSession;
  state.predictionDeleting = true;
  elements.confirmDeletePrediction.disabled = true;
  elements.cancelDeletePrediction.disabled = true;
  elements.confirmDeletePrediction.textContent = "Deleting…";
  updateSaveState();
  try {
    await apiRequest("/api/prediction", { method: "DELETE" });
    if (session !== editorSession) return;
    editorHistory.length = 0;
    removeDraft();
    state.savedPrediction = null;
    loadPredictionIntoEditor(false);
    showToast("Deleted your saved prediction.");
  } catch (error) {
    elements.deletePredictionMessage.textContent = `Could not delete: ${error.message}`;
  } finally {
    state.predictionDeleting = false;
    elements.confirmDeletePrediction.disabled = false;
    elements.cancelDeletePrediction.disabled = false;
    elements.confirmDeletePrediction.textContent = "Delete prediction";
    if (!state.savedPrediction) resetPredictionDeletion();
    updateSaveState();
  }
}

let openTeamCombobox = null;

function closeTeamCombobox() {
  if (!openTeamCombobox) return;
  const { button, listbox, anchor } = openTeamCombobox;
  button.setAttribute("aria-expanded", "false");
  button.removeAttribute("aria-activedescendant");
  listbox.hidden = true;
  anchor.classList.remove("is-open", "opens-up");
  anchor.closest(".conference-card")?.classList.remove("has-open-seed");
  openTeamCombobox = null;
}

function dismissOutsidePicker(event) {
  if (openTeamCombobox && !openTeamCombobox.anchor.contains(event.target)) {
    closeTeamCombobox();
  }
  const pending = document.querySelector('.seed-combobox[aria-pressed="true"]');
  if (pending && event.target.closest(".seed-combobox[aria-pressed]")?.dataset.conference !== pending.dataset.conference) {
    pending.setAttribute("aria-pressed", "false");
  }
}

document.addEventListener("pointerdown", dismissOutsidePicker);
document.addEventListener("focusin", dismissOutsidePicker);

function createTeamCombobox({
  anchor, button, id, label, placeholder, selected, groups, disabled, onSelect,
}) {
  button.id = `${id}-button`;
  button.disabled = disabled;
  button.setAttribute("role", "combobox");
  button.setAttribute("aria-haspopup", "listbox");
  button.setAttribute("aria-expanded", "false");
  button.setAttribute("aria-label", `${label}: ${selected || placeholder}`);

  const listbox = document.createElement("div");
  listbox.className = "seed-listbox";
  listbox.id = `${id}-options`;
  listbox.setAttribute("role", "listbox");
  listbox.setAttribute("aria-label", `${label} teams, ordered by projected wins`);
  listbox.hidden = true;
  button.setAttribute("aria-controls", listbox.id);
  anchor.append(listbox);

  const options = [];
  let renderedTotals;
  function appendGroup(group) {
    if (!group.teams.length) return;
    let parent = listbox;
    if (group.label) {
      parent = document.createElement("div");
      parent.className = "seed-option-group";
      parent.setAttribute("role", "group");
      parent.setAttribute("aria-label", group.label);
      const heading = document.createElement("div");
      heading.className = "seed-option-group-label";
      heading.setAttribute("aria-hidden", "true");
      heading.textContent = group.label;
      parent.append(heading);
      listbox.append(parent);
    }

    sortTeamsByProjection(group.teams).forEach((team) => {
      const option = document.createElement("div");
      const optionIndex = options.length;
      const wins = projectedWins(team).toFixed(1);
      option.className = "seed-option";
      option.id = `${listbox.id}-option-${optionIndex}`;
      option.dataset.team = team;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", String(team === selected));
      option.setAttribute("aria-label", [team, `${wins} projected wins`].filter(Boolean).join(", "));
      const logo = createTeamLogo(team, "seed-option-logo");
      logo.alt = "";
      logo.setAttribute("aria-hidden", "true");
      const teamName = document.createElement("span");
      teamName.className = "seed-option-name";
      teamName.textContent = team;
      const winTotal = document.createElement("span");
      winTotal.className = "seed-option-wins";
      winTotal.textContent = wins;
      option.append(logo, teamName, winTotal);
      parent.append(option);
      options.push(option);
      option.addEventListener("pointermove", (event) => {
        if (event.pointerType === "mouse" && openTeamCombobox?.button === button) {
          setActiveOption(optionIndex);
        }
      });
      option.addEventListener("click", () => {
        chooseTeam(team);
      });
    });
  }

  let activeIndex = -1;

  function setActiveOption(nextIndex) {
    if (activeIndex >= 0) options[activeIndex].classList.remove("is-active");
    activeIndex = nextIndex;
    const active = options[activeIndex];
    active.classList.add("is-active");
    button.setAttribute("aria-activedescendant", active.id);
    active.scrollIntoView({ block: "nearest" });
  }

  function moveActive(direction) {
    setActiveOption((activeIndex + direction + options.length) % options.length);
  }

  function openListbox(direction = 0) {
    if (button.disabled) return;
    // Build only the menu in use. Live totals can arrive while a menu is open.
    if (renderedTotals !== state.winTotals) {
      options.length = 0;
      listbox.replaceChildren();
      activeIndex = -1;
      groups.forEach(appendGroup);
      renderedTotals = state.winTotals;
    }
    if (!options.length) return;
    closeTeamCombobox();
    listbox.hidden = false;
    anchor.classList.add("is-open");
    anchor.closest(".conference-card")?.classList.add("has-open-seed");
    const { top, bottom } = anchor.getBoundingClientRect();
    const above = top - elements.editorTools.offsetHeight;
    const below = pickerViewportBottom() - bottom;
    if (below < 300 && above > below) anchor.classList.add("opens-up");
    const space = anchor.classList.contains("opens-up") ? above : below;
    listbox.style.maxHeight = `${Math.max(120, Math.min(360, space - 16))}px`;
    button.setAttribute("aria-expanded", "true");
    openTeamCombobox = { button, listbox, anchor };
    const selectedIndex = options.findIndex((option) => option.dataset.team === selected);
    const initial = selectedIndex >= 0 ? options[selectedIndex] : direction < 0 ? options.at(-1) : options[0];
    setActiveOption(options.indexOf(initial));
    if (direction && selectedIndex >= 0) moveActive(direction);
  }

  function chooseTeam(team) {
    closeTeamCombobox();
    if (team === selected) return;
    onSelect(team);
    document.getElementById(button.id)?.focus();
  }

  button.addEventListener("click", () => {
    if (openTeamCombobox?.button === button) closeTeamCombobox();
    else openListbox();
  });
  button.addEventListener("keydown", (event) => {
    const isOpen = openTeamCombobox?.button === button;
    if (event.key === "Escape" && isOpen) {
      event.preventDefault();
      closeTeamCombobox();
    } else if (event.key === "Tab" && isOpen) {
      closeTeamCombobox();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (isOpen) moveActive(event.key === "ArrowDown" ? 1 : -1);
      else openListbox(event.key === "ArrowDown" ? 1 : -1);
    } else if (event.key === "Home" || event.key === "End") {
      if (!isOpen) return;
      event.preventDefault();
      setActiveOption(event.key === "Home" ? 0 : options.length - 1);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (isOpen) chooseTeam(options[activeIndex].dataset.team);
      else openListbox();
    }
  });
}

// Resolve a drop through the same edit paths as the menus, including undo,
// draft storage and downstream pick validation. A drop never shifts other rows.
function seedDropAction(conference, from, to) {
  const seeds = state.seeds[conference];
  const team = seeds?.[from];
  if (!team || state.predictionsLocked || from === to || !Number.isInteger(to) ||
      to < 0 || to >= seeds.length) return null;
  if (IS_NBA || (from < 4) === (to < 4)) {
    return () => handleSeedChange(conference, to, team);
  }
  // An NFL wild card can replace only its own division winner.
  const winner = seeds[Math.min(from, to)];
  const wildCard = seeds[Math.max(from, to)];
  const division = Object.keys(state.divisionWinners[conference]).find(name =>
    winner && state.divisionWinners[conference][name] === winner);
  if (!division || !DIVISION_TEAMS[conference][division].includes(wildCard)) return null;
  return () => handleDivisionWinnerChange(conference, division, wildCard);
}

function pickerViewportBottom() {
  const nav = document.querySelector(".primary-nav");
  return nav && getComputedStyle(nav).position === "fixed" ? nav.getBoundingClientRect().top : window.innerHeight;
}

let cancelSeedDrag = null;

function enableSeedDrag(button, conference, index, selected) {
  const handle = document.createElement("span");
  handle.className = "seed-drag-handle";
  handle.title = "Drag to swap seeds";
  handle.setAttribute("aria-hidden", "true");
  button.append(handle);

  button.setAttribute("aria-keyshortcuts", "Alt+ArrowUp Alt+ArrowDown");
  button.addEventListener("keydown", event => {
    if (!event.altKey || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const to = index + (event.key === "ArrowUp" ? -1 : 1);
    const move = seedDropAction(conference, index, to);
    if (!move) return;
    move();
    document.getElementById(`seed-${conference.toLowerCase()}-${to}-button`)?.focus();
  });

  // Touch scrolling works everywhere except the grip.
  let suppressClick = false;
  button.addEventListener("click", event => {
    if (suppressClick && event.detail) event.stopImmediatePropagation();
    suppressClick = false;
  }, true);
  button.addEventListener("pointerdown", start => {
    if (!start.isPrimary || start.button !== 0 || state.predictionsLocked || cancelSeedDrag) return;
    suppressClick = false;
    if (start.pointerType !== "mouse" && start.target !== handle) return;
    const source = button.closest(".seed-row");
    const list = source.closest(".seed-list");
    const targets = new Map();
    const viewportBottom = pickerViewportBottom();
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    let preview, hint, target, frame, x, y;

    function dropTarget(clientX, clientY) {
      const row = document.elementFromPoint(clientX, clientY)?.closest(".seed-row");
      return targets.has(row) ? row : null;
    }

    function draw() {
      frame = null;
      const top = elements.editorTools.offsetHeight + 48;
      const bottom = viewportBottom - 48;
      const bounds = list.getBoundingClientRect();
      const scroll = y < top && bounds.top < top ? -10 : y > bottom && bounds.bottom > bottom ? 10 : 0;
      if (scroll) {
        window.scrollBy({ top: scroll, behavior: "instant" });
        frame = requestAnimationFrame(draw);
      }
      const next = dropTarget(x, y);
      if (next !== target) {
        target?.classList.remove("seed-drop-target");
        target = next;
        target?.classList.add("seed-drop-target");
        hint.textContent = targets.get(target)?.label || "Drag to a highlighted seed";
      }
      const left = Math.max(8, Math.min(x - 36, window.innerWidth - preview.offsetWidth - 8));
      preview.style.transform = `translate(${left}px, ${Math.max(4, y - 76)}px)`;
    }

    function move(event) {
      if (event.pointerId !== start.pointerId) return;
      x = event.clientX;
      y = event.clientY;
      if (!preview) {
        if (Math.hypot(x - start.clientX, y - start.clientY) < 6) return;
        suppressClick = true;
        closeTeamCombobox();
        list.querySelectorAll(".seed-combobox:enabled").forEach(control => {
          const to = Number(control.dataset.seedIndex);
          const action = seedDropAction(conference, index, to);
          if (!action) return;
          const row = control.closest(".seed-row");
          const label = state.seeds[conference][to] ? `Swap with #${to + 1}` : `Move to #${to + 1}`;
          targets.set(row, { action, id: control.id, label });
          row.classList.add("seed-drop-allowed");
        });
        source.classList.add("seed-drag-source");
        preview = document.createElement("div");
        preview.className = "seed-drag-preview";
        preview.setAttribute("aria-hidden", "true");
        const caption = document.createElement("span");
        hint = document.createElement("small");
        caption.append(getTeamNickname(selected), hint);
        preview.append(createTeamLogo(selected, "seed-drag-logo"), caption);
        document.body.append(preview);
      }
      if (!frame) frame = requestAnimationFrame(draw);
    }

    function cancel() {
      listeners.abort();
      cancelSeedDrag = null;
      if (frame) cancelAnimationFrame(frame);
      preview?.remove();
      source.classList.remove("seed-drag-source");
      targets.forEach((_, row) => row.classList.remove("seed-drop-allowed", "seed-drop-target"));
      if (button.hasPointerCapture(start.pointerId)) button.releasePointerCapture(start.pointerId);
    }

    button.setPointerCapture(start.pointerId);
    cancelSeedDrag = cancel;
    button.addEventListener("pointermove", move, options);
    button.addEventListener("pointerup", event => {
      if (event.pointerId !== start.pointerId) return;
      const drop = preview && targets.get(dropTarget(event.clientX, event.clientY));
      cancel();
      if (!drop || !button.isConnected || state.predictionsLocked) return;
      drop.action();
      document.getElementById(drop.id)?.focus({ preventScroll: true });
    }, options);
    button.addEventListener("lostpointercapture", cancel, options);
    button.addEventListener("pointercancel", cancel, options);
    window.addEventListener("blur", cancel, options);
    window.addEventListener("keydown", event => {
      if (event.key === "Escape") cancel();
    }, options);
  });
}

function appendSeedRow({ conference, container, index, selected, groups, disabled, placeholder }) {
  const row = document.createElement("div");
  row.className = "seed-row";
  if (!IS_NBA && index >= 4) row.classList.add("wild-card-seed");
  row.classList.toggle("locked", disabled);
  const number = document.createElement("span");
  number.className = "seed-number";
  number.textContent = index + 1;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "seed-combobox";
  button.dataset.conference = conference;
  button.dataset.seedIndex = index;
  row.append(number);
  completeSeedRow(row, selected, button, placeholder);
  if (selected && !disabled) enableSeedDrag(button, conference, index, selected);
  const available = groups.map(group => ({
    ...group, teams: group.teams.filter(team => !state.seeds[conference].includes(team)),
  }));
  const remaining = available.flatMap(group => group.teams);
  if (!selected && !disabled && remaining.length === 1) {
    const [team] = remaining;
    row.classList.add("seed-confirm");
    row.querySelector(".seed-team-name").textContent = `Pick ${team}`;
    row.querySelector(".seed-logo-slot").append(createTeamLogo(team, "seed-team-logo"));
    row.querySelector(".seed-chevron").remove();
    button.id = `seed-${conference.toLowerCase()}-${index}-button`;
    button.setAttribute("aria-label", `Pick ${team} for ${conference} seed ${index + 1}`);
    button.addEventListener("click", () => {
      handleSeedChange(conference, index, team);
      document.getElementById(button.id)?.focus();
    });
    container.append(row);
    return;
  }
  if (selected && !available.some(group => group.teams.length)) {
    // Fully ranked NFL winners have no replacements. Allow two taps to swap.
    row.querySelector(".seed-chevron").remove();
    button.id = `seed-${conference.toLowerCase()}-${index}-button`;
    button.disabled = disabled;
    button.setAttribute("aria-label", `${conference} seed ${index + 1}: ${selected}. Select two seeds to swap`);
    button.setAttribute("aria-pressed", "false");
    const pending = () => container.querySelector('.seed-combobox[aria-pressed="true"]');
    button.addEventListener("keydown", event => {
      if (event.key === "Escape") pending()?.setAttribute("aria-pressed", "false");
    });
    button.addEventListener("click", () => {
      const first = pending();
      if (!first) {
        button.setAttribute("aria-pressed", "true");
        showToast("Select another division winner to swap, or tap again to cancel.");
      } else if (first === button) {
        button.setAttribute("aria-pressed", "false");
      } else {
        seedDropAction(conference, Number(first.dataset.seedIndex), index)?.();
        document.getElementById(button.id)?.focus();
      }
    });
    container.append(row);
    return;
  }
  createTeamCombobox({
    anchor: row,
    button,
    id: `seed-${conference.toLowerCase()}-${index}`,
    label: `${conference} seed ${index + 1}`,
    placeholder,
    selected,
    groups: available,
    disabled,
    onSelect: (team) => handleSeedChange(conference, index, team),
  });
  container.append(row);
}

function renderNbaSeeds(conference, container) {
  closeTeamCombobox();
  container.replaceChildren();
  state.seeds[conference].forEach((selected, index) => {
    appendSeedRow({
      conference,
      container,
      index,
      selected,
      groups: [{ teams: TEAMS[conference] }],
      disabled: state.predictionsLocked,
      placeholder: `Select seed ${index + 1}`,
    });
  });
}
