// Bracket edits and validation. No DOM access or network requests.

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

function applySeedChange(conference, index, team) {
  if (state.predictionsLocked || !TEAMS[conference].includes(team)) return false;
  const seeds = state.seeds[conference];
  if (seeds[index] === team) return false;
  if (!IS_NBA) {
    const winner = Object.values(state.divisionWinners[conference]).includes(team);
    if (!divisionWinnersComplete(conference) || winner !== (index < 4)) return false;
  }
  const previousIndex = seeds.indexOf(team);
  const swap = previousIndex >= 0 && seeds[index];
  rememberEditor(swap ? `${team} and ${swap} swap` : `${team} at seed #${index + 1}`);
  if (previousIndex >= 0) seeds[previousIndex] = seeds[index];
  seeds[index] = team;
  return true;
}

function applyDivisionWinnerChange(conference, division, team) {
  if (state.predictionsLocked || IS_NBA || !DIVISION_TEAMS[conference][division].includes(team)) return false;
  const winners = state.divisionWinners[conference];
  const previous = winners[division];
  if (previous === team) return false;
  const seeds = state.seeds[conference];
  const winnerIndex = previous ? seeds.indexOf(previous) : -1;
  const wildCardIndex = seeds.indexOf(team);
  rememberEditor(wildCardIndex >= 4 && winnerIndex >= 0
    ? `${team} and ${previous} swap` : `${team} as ${conference} ${division} winner`);
  winners[division] = team;
  if (winnerIndex >= 0) seeds[winnerIndex] = team;
  if (wildCardIndex >= 4) seeds[wildCardIndex] = previous;
  return true;
}

function getConferenceGames(conference) {
  return buildConferenceGames(state.seeds, state.picks, conference);
}

function clearInvalidDownstreamPicks(conference) {
  let cleared = 0;
  const games = getConferenceGames(conference);
  const picks = state.picks[conference];
  const orderedGames = [...games.wildCard, ...games.divisional, ...games.championship];
  orderedGames.forEach((game) => {
    if (picks[game.id] && !game.teams.some((team) => team?.name === picks[game.id])) {
      delete picks[game.id];
      cleared++;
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
    cleared++;
  }
  return cleared;
}

function startBracket() {
  if (state.bracketBuilt) return false;
  rememberEditor("bracket creation");
  state.picks = createEmptyPicks();
  state.bracketBuilt = true;
  return true;
}

function getConferenceWinner(conference, precomputedGames) {
  const games = precomputedGames || getConferenceGames(conference);
  const final = games.championship[0];
  return final.teams.find((team) => team?.name === state.picks[conference].conf) || null;
}

function recordGameWinner(conference, gameId, teamName, isSuperBowl) {
  rememberEditor(`${teamName} game pick`);
  if (isSuperBowl) {
    state.picks.superBowl = teamName;
  } else {
    state.picks[conference][gameId] = teamName;
    clearInvalidDownstreamPicks(conference);
  }
}

function allGamesPicked() {
  for (const conference of CONFERENCES) {
    const picks = state.picks[conference];
    const required = IS_NBA ? ["r1-1-8", "r1-4-5", "r1-2-7", "r1-3-6", "div-1", "div-2", "conf"] : ["wc-2-7", "wc-3-6", "wc-4-5", "div-1", "div-2", "conf"];
    if (required.some((id) => !picks[id])) return false;
  }
  return Boolean(state.picks.superBowl);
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

function restoreEditorState(stored) {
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
  state.bracketBuilt = Boolean(stored?.bracketBuilt);
  state.savedAt = stored?.savedAt || null;
  const validBracket = state.bracketBuilt && !validateSeeding();
  if (validBracket) CONFERENCES.forEach(clearInvalidDownstreamPicks);
  return validBracket;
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

function fillRandomBracket() {
  if (!TEST_MODE || state.predictionsLocked) return false;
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
  return true;
}
