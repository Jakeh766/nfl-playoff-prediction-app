function createPublicTeamPick(team, selected, result) {
  const row = document.createElement("div");
  row.className = "public-team-pick";
  const picked = Boolean(team && team.name === selected);
  row.classList.toggle("selected", picked);

  const seed = document.createElement("span");
  seed.className = "team-seed";
  seed.textContent = team?.seed || "—";

  const logo = team
    ? createTeamLogo(team.name, "bracket-team-logo")
    : document.createElement("span");
  if (!team) logo.className = "bracket-logo-placeholder";

  const name = document.createElement("strong");
  name.className = "team-name";
  name.textContent = team ? getTeamNickname(team.name) : "TBD";
  if (name.textContent.length > 10) name.classList.add("long-name");
  if (team) name.title = team.name;

  const check = document.createElement("span");
  check.className = "pick-check";
  if (picked) {
    check.textContent = result === false ? "×" : "✓";
    if (typeof result === "boolean") check.dataset.result = result ? "correct" : "incorrect";
    check.title = result === false ? "Incorrect pick" : result === true ? "Correct pick" : "Picked to win";
    check.setAttribute("role", "img");
    check.setAttribute("aria-label", check.title);
  }
  row.append(seed, logo, name, check);
  return row;
}

function createPublicGameCard(conference, game, bracket) {
  const card = document.createElement("article");
  card.className = "public-game-card";
  card.setAttribute("aria-label", game.title);
  if (game.bye) {
    const label = document.createElement("div");
    label.className = "public-bye";
    label.textContent = game.title;
    card.append(label, createPublicTeamPick(game.teams[0], game.teams[0]?.name));
    return card;
  }
  const selected = bracket.picks?.[conference]?.[game.id] || "";
  teamsInBracketDisplayOrder(game.teams).forEach((team) => {
    card.appendChild(createPublicTeamPick(team, selected, bracket.pickResults?.[conference]?.[game.id]));
  });
  return card;
}

function publicConferenceGames(conference, bracket) {
  const games = buildConferenceGames(bracket.seeds, bracket.picks, conference);
  if (IS_NBA) return games;

  // Reseeding can move any Wild Card winner opposite the first seed.
  const bye = games.divisional[0].teams[0];
  const opponent = games.divisional[0].teams[1];
  const picks = bracket.picks?.[conference];
  if (opponent) {
    const index = games.wildCard.findIndex(game => picks?.[game.id] === opponent.name);
    if (index > 0) games.wildCard.unshift(...games.wildCard.splice(index, 1));
  }
  games.wildCard.unshift({ bye: true, title: "First-round bye", teams: [bye] });
  return games;
}

function publicConferenceLabel(conference, tag) {
  const heading = document.createElement(tag);
  heading.className = `bracket-conference-label ${conference.toLowerCase()}-label`;
  const logo = document.createElement("img");
  logo.className = "bracket-conference-logo";
  logo.src = IS_NBA
    ? NBA_CONFERENCE_LOGOS[conference]
    : `https://a.espncdn.com/i/teamlogos/nfl/500/${conference.toLowerCase()}.png`;
  logo.alt = "";
  logo.width = 64;
  logo.height = 64;
  logo.decoding = "async";
  const label = document.createElement("span");
  label.textContent = conference;
  heading.append(logo, label);
  return heading;
}

function createPublicConferenceBracket(conference, bracket) {
  const section = document.createElement("section");
  section.className = "public-bracket-conference";
  section.id = `public-${conference}`;
  section.setAttribute("aria-label", conference);
  const rounds = document.createElement("div");
  rounds.className = "public-bracket-rounds";
  const games = publicConferenceGames(conference, bracket);
  [
    { key: "wildCard", label: IS_NBA ? "First Round" : "Wild Card" },
    { key: "divisional", label: IS_NBA ? "Semifinals" : "Divisional" },
    { key: "championship", label: games.championship[0].title },
  ].forEach(({ key, label: roundLabel }) => {
    const round = document.createElement("div");
    round.className = "public-bracket-round";
    const title = document.createElement("div");
    title.className = "round-label";
    title.textContent = roundLabel;
    round.appendChild(title);
    games[key].forEach((game) => {
      round.appendChild(createPublicGameCard(conference, game, bracket));
    });
    rounds.appendChild(round);
  });

  section.append(publicConferenceLabel(conference, "div"), rounds);
  return section;
}

function createPublicFinal(bracket) {
  const final = document.createElement("section");
  final.className = "public-final";
  const title = document.createElement("h3");
  title.textContent = FINAL_NAME;
  const matchup = document.createElement("div");
  matchup.className = "public-final-game";
  const winner = bracket.picks?.superBowl;
  for (const conference of CONFERENCES) {
    const name = bracket.picks?.[conference]?.conf;
    const seed = (bracket.seeds?.[conference] || []).indexOf(name) + 1;
    const pick = createPublicTeamPick(name ? { name, seed } : null, winner, bracket.pickResults?.superBowl);
    const label = document.createElement("span");
    label.className = "final-conference";
    label.textContent = conference;
    pick.prepend(label);
    if (name && name === winner) pick.setAttribute("aria-label", `Champion pick: ${name}`);
    matchup.appendChild(pick);
  }
  const champion = document.createElement("div");
  champion.className = "public-champion";
  const kicker = document.createElement("span");
  kicker.textContent = bracket.pickResults?.superBowl === false ? "Champion pick" : "Champion";
  champion.appendChild(kicker);
  if (winner) champion.appendChild(createTeamLogo(winner, "champion-logo"));
  const name = document.createElement("strong");
  name.textContent = winner ? getTeamNickname(winner) : "TBD";
  champion.appendChild(name);
  final.append(title, matchup, champion);
  return final;
}

function createPublicBracketGrid(bracket) {
  const grid = document.createElement("div");
  grid.className = "public-bracket-grid";
  const controls = document.createElement("div");
  controls.className = "public-conference-controls";
  controls.setAttribute("role", "group");
  controls.setAttribute("aria-label", "Conference");
  const panels = CONFERENCES.map(c => createPublicConferenceBracket(c, bracket));
  const buttons = CONFERENCES.map(c => publicConferenceLabel(c, "button"));
  function selectConference(index) {
    panels.forEach((panel, i) => {
      panel.classList.toggle("active", index === i);
      buttons[i].setAttribute("aria-pressed", String(index === i));
    });
  }
  buttons.forEach((button, index) => {
    button.type = "button";
    button.setAttribute("aria-controls", panels[index].id);
    button.addEventListener("click", () => selectConference(index));
  });
  selectConference(0);
  controls.append(...buttons);
  grid.append(createPublicFinal(bracket), controls, ...panels);
  return grid;
}

function renderPublicBracket(bracket, scoringMode = "classic") {
  elements.publicBracketContent.innerHTML = "";
  const score = scoringMode === "vegas" ? bracket.vegasScore || {} : bracket.score || {};
  const scoreLabel = scoringMode === "vegas" ? "Upset Edge" : "Classic";
  elements.publicBracketStatus.textContent = scoringMode === "vegas"
    ? `${scoreLabel}: ${formatLeaderboardScore(score.total, 2)} points`
    : `${scoreLabel}: ${formatLeaderboardScore(score.total)} / ${CLASSIC_MAXIMUM}`;

  elements.publicBracketContent.appendChild(createPublicBracketGrid(bracket));
  const actions = document.createElement("div");
  actions.className = "saved-card-actions";
  actions.dataset.owner = bracket.leaderboardName || "";
  actions.dataset.mode = scoringMode;
  actions.dataset.hasResults = String(score.possible > 0);
  elements.publicBracketContent.appendChild(actions);
  updatePublicBracketSharing();
}

// A direct bracket link can finish loading before the signed-in profile.
function updatePublicBracketSharing() {
  const actions = elements.publicBracketContent?.querySelector(".saved-card-actions");
  if (!actions) return;
  const { owner, mode, hasResults } = actions.dataset;
  const canShare = () => Boolean(owner && state.signedIn && state.leaderboardName === owner &&
    actions.isConnected && elements.publicBracketDialog.open);
  actions.replaceChildren();
  actions.hidden = !canShare();
  if (actions.hidden) return;
  actions.appendChild(createPredictionShareButton(owner, "picks", mode, "Share bracket", { canShare }));
  if (hasResults === "true") {
    actions.appendChild(createPredictionShareButton(owner, "results", mode, "Share my results", { canShare }));
  }
}

async function openPublicBracket(entry) {
  const requestId = ++publicBracketRequest;
  const scoringMode = entry.scoringMode || state.leaderboardScoringMode || "classic";
  elements.publicBracketTitle.textContent = `${entry.leaderboardName}’s bracket`;
  elements.publicBracketStatus.textContent = "Loading saved bracket…";
  elements.publicBracketContent.innerHTML = "";
  elements.publicBracketDialog.showModal();

  try {
    const bracket = entry.bracket || await apiRequest(
      `/api/leaderboard/${encodeURIComponent(entry.leaderboardName)}/bracket`,
    );
    if (
      !elements.publicBracketDialog.open ||
      requestId !== publicBracketRequest
    ) {
      return;
    }
    renderPublicBracket(bracket, scoringMode);
  } catch (error) {
    if (requestId !== publicBracketRequest) return;
    elements.publicBracketStatus.textContent =
      "This bracket could not be loaded. Please try again.";
    elements.publicBracketStatus.title = error.message;
  }
}

async function openPublicPredictionFromUrl() {
  if (PAGE !== "leaderboard") return;
  const player = new URLSearchParams(window.location.search).get("player");
  if (!player) return;
  if (player.length < 3 || player.length > 24 ||
      !/^[A-Za-z0-9][A-Za-z0-9 ._'’\-]*[A-Za-z0-9]$/.test(player)) {
    showToast("This public bracket link is invalid.");
    return;
  }
  await openPublicBracket({ leaderboardName: player });
}
