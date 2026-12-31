// Coordinate editor actions, navigation and saved predictions.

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

function handleSeedChange(conference, index, team) {
  if (applySeedChange(conference, index, team)) refreshAfterSeeding(conference);
}

function handleDivisionWinnerChange(conference, division, team) {
  if (applyDivisionWinnerChange(conference, division, team)) refreshAfterSeeding(conference);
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

function refreshAfterSeeding(conference) {
  // Reuse the game's normal advancement rules to discard only invalid picks.
  if (state.bracketBuilt) {
    const cleared = clearInvalidDownstreamPicks(conference);
    renderBracket(conference);
    if (cleared) showToast(`Matchups changed. Pick ${cleared} ${cleared === 1 ? "winner" : "winners"} again.`);
  }
  elements.seedingMessage.textContent = "";
  finishEditorEdit();
  renderConferenceSeeds(
    conference,
    conference === CONFERENCES[0] ? elements.afcSeeds : elements.nfcSeeds,
  );
}

function buildBracket() {
  if (state.predictionsLocked) {
    showToast("Brackets are locked for the season.");
    return;
  }
  const error = validateSeeding();
  elements.seedingMessage.textContent = error;
  if (error) return;

  const firstBuild = startBracket();
  if (firstBuild) {
    window.siteAnalytics?.track("bracket_created", { bracketType: SPORT });
  }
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
  if (!fillRandomBracket()) return;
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

function handleGamePick(conference, gameId, teamName, isSuperBowl) {
  if (state.predictionsLocked) return;
  if ((isSuperBowl ? state.picks.superBowl : state.picks[conference][gameId]) === teamName) return;
  const wasComplete = allGamesPicked();
  const pickingFinalist = !isSuperBowl && gameId === "conf";
  const hadBothFinalists = pickingFinalist && CONFERENCES.every(side => getConferenceWinner(side));
  recordGameWinner(conference, gameId, teamName, isSuperBowl);
  if (isSuperBowl) renderSuperBowl();
  else renderBracket(conference);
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
    : saved ? "Save changes" : "Save bracket";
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
  elements.reviewStep.scrollIntoView({ block: "end" });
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
  const wasBuilt = state.bracketBuilt;
  const validBracket = restoreEditorState(stored);
  if (elements.fieldStep && (!state.bracketBuilt || !wasBuilt || stored === state.savedPrediction)) {
    elements.fieldStep.hidden = state.bracketBuilt;
  }

  elements.predictor.classList.remove("hidden");
  renderSeedSelectors();
  if (validBracket) renderBracket();
  elements.bracketSection.classList.toggle("hidden", !validBracket);
  updateSaveState();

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
