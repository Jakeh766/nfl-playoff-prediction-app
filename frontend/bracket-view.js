// Render the current editor state. Validating and clearing picks belongs to editor-state.js.

function renderBracket(changedConference = null) {
  for (const conference of CONFERENCES) {
    if (changedConference && changedConference !== conference) continue;
    const games = getConferenceGames(conference);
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
