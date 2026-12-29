// History is tab-local and transient. Only the latest editable fields go to storage.
const editorHistory = [];
let draftStore = null;
let pendingDraft = null;
let draftStatus = "";
let draftStored = false;
let editorSession = 0;

function editablePrediction() {
  const { divisionWinners, seeds, picks, bracketBuilt } = state;
  return clone({ divisionWinners, seeds, picks, bracketBuilt });
}

function hasEditorPicks() {
  return CONFERENCES.some(side => state.seeds[side].some(Boolean) ||
    Object.values(state.divisionWinners[side] || {}).some(Boolean));
}

function rememberEditor(action) {
  editorHistory.push({ action, prediction: editablePrediction() });
  if (editorHistory.length > 50) editorHistory.shift();
}

function validDraft(draft) {
  if (!draft || typeof draft.bracketBuilt !== "boolean" || !draft.divisionWinners ||
      typeof draft.picks?.superBowl !== "string") return false;
  for (const side of CONFERENCES) {
    const seeds = draft.seeds?.[side];
    const picks = draft.picks[side];
    if (!Array.isArray(seeds) || seeds.length !== SEED_COUNT ||
        !seeds.every(team => team === "" || TEAMS[side].includes(team)) ||
        new Set(seeds.filter(Boolean)).size !== seeds.filter(Boolean).length ||
        !picks || typeof picks !== "object" || Array.isArray(picks) ||
        !Object.values(picks).every(team => seeds.includes(team) && team)) return false;
    if (draft.bracketBuilt && !seeds.every(Boolean)) return false;
    if (!IS_NBA) {
      const winners = draft.divisionWinners[side];
      if (!winners || !DIVISION_ORDER.every(division => winners[division] === "" ||
        DIVISION_TEAMS[side][division].includes(winners[division]))) return false;
      const selected = Object.values(winners);
      if (seeds.some((team, index) => team && selected.includes(team) !== (index < 4))) return false;
    }
  }
  return !draft.picks.superBowl || CONFERENCES.some(side => draft.picks[side].conf === draft.picks.superBowl);
}

function openDraftStore() {
  const season = state.predictionWindow?.season;
  if (!season || state.predictionsLocked || state.predictionLoadFailed) return null;
  if (!state.signedIn) return { storage: sessionStorage, key: `picks.guest.${SPORT}.${season}` };
  const owner = decodeJwtPayload(loadAuthSession()?.accessToken).sub;
  if (!owner) return null;
  return { storage: localStorage, key: `picks.draft.${owner}.${SPORT}.${season}` };
}

function removeDraft() {
  draftStored = false;
  pendingDraft = null;
  draftStatus = "";
  try {
    draftStore?.storage.removeItem(draftStore.key);
  } catch {
    draftStatus = "Could not clear this browser’s draft.";
  }
}

function persistEditorDraft() {
  if (state.predictionsLocked) return;
  if (!hasEditorPicks() || !predictionHasUnsavedChanges()) {
    removeDraft();
    return;
  }
  pendingDraft = null;
  try {
    if (!draftStore) throw new Error("Storage unavailable");
    draftStore.storage.setItem(draftStore.key, JSON.stringify({
      savedAt: state.savedPrediction?.savedAt ?? null, draft: editablePrediction(),
    }));
    draftStored = true;
    draftStatus = "Draft saved";
  } catch {
    draftStored = false;
    draftStatus = "Draft unavailable. Keep this tab open.";
  }
}

function finishEditorEdit() {
  persistEditorDraft();
  updateSaveState();
}

function resetEditorSession() {
  editorSession++;
  editorHistory.length = 0;
  pendingDraft = null;
  draftStatus = "";
  draftStore = null;
  draftStored = false;
}

function initializeEditorSession() {
  const guestStore = draftStore;
  const keepEdits = !state.predictionsLocked && hasEditorPicks() && editorHistory.length > 0;
  resetEditorSession();
  try {
    draftStore = openDraftStore();
    const raw = draftStore?.storage.getItem(draftStore.key);
    if (raw) {
      const record = JSON.parse(raw);
      if (record.savedAt === (state.savedPrediction?.savedAt ?? null) && validDraft(record.draft)) {
        pendingDraft = record.draft;
      } else removeDraft();
    }
  } catch {
    removeDraft();
  }

  const intent = window.location?.hash;
  // A guest may have already started picking before signing in to save.
  if (keepEdits) {
    persistEditorDraft();
    if (state.signedIn && draftStored && guestStore?.key.startsWith("picks.guest.")) {
      try { guestStore.storage.removeItem(guestStore.key); } catch { /* tab storage is optional */ }
    }
  } else if (state.savedPrediction && !state.predictionLoadFailed &&
      (state.predictionsLocked || !state.predictionWindow?.devNflUnlocked || intent === "#saved")) {
    loadPredictionIntoEditor(false);
  }
  updateSaveState();
  if (intent === "#resume-draft" && pendingDraft) elements.resumeDraft.click();
  if (intent === "#saved" || intent === "#resume-draft") {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }
}

function updateEditorTools(dirty) {
  if (!elements.editorTools) return;
  const canLoad = state.savedPrediction && dirty && !state.predictionLoadFailed;
  const busy = state.predictionSaving || state.predictionDeleting || state.predictionLoading;
  elements.editorRecovery.classList.toggle("hidden", state.predictionsLocked || (!pendingDraft && !canLoad));
  elements.resumeDraft.classList.toggle("hidden", !pendingDraft);
  elements.discardDraft.classList.toggle("hidden", !pendingDraft);
  elements.loadSavedBracket.classList.toggle("hidden", !canLoad);
  elements.recoveryMessage.textContent = pendingDraft
    ? "Picking again replaces your draft."
    : "You have a saved bracket.";
  elements.draftStatus.textContent = state.predictionsLocked ? "" : draftStatus;
  elements.draftStatus.title = draftStatus === "Draft saved"
    ? state.signedIn ? "Saved on this device" : "Saved in this tab"
    : "";
  elements.undoPick.hidden = state.predictionsLocked || !editorHistory.length;
  const undoLabel = editorHistory.length ? `Undo ${editorHistory.at(-1).action}` : "Undo";
  elements.undoPick.title = undoLabel;
  elements.undoPick.setAttribute("aria-label", undoLabel);
  elements.undoPick.disabled = !editorHistory.length || busy;
  for (const control of [elements.resumeDraft, elements.discardDraft, elements.loadSavedBracket]) {
    control.disabled = busy;
  }
}

function undoEditorChange() {
  if (state.predictionsLocked || !editorHistory.length || elements.undoPick.disabled) return;
  loadPredictionIntoEditor(false, editorHistory.pop().prediction);
  finishEditorEdit();
  showToast("Last change undone.");
}

function initializeEditorTools() {
  elements.undoPick.addEventListener("click", undoEditorChange);
  document.addEventListener("keydown", event => {
    if (event.defaultPrevented || !(event.ctrlKey || event.metaKey) || event.shiftKey || event.altKey ||
        event.key.toLowerCase() !== "z" || elements.undoPick.disabled || state.predictionsLocked ||
        event.target.closest("input, textarea, select, [contenteditable], dialog, #account-dialog") ||
        accountModalIsOpen() || document.querySelector("dialog[open]")) return;
    event.preventDefault();
    undoEditorChange();
  });
  elements.resumeDraft.addEventListener("click", () => {
    if (state.predictionsLocked || !pendingDraft) return;
    rememberEditor("resuming draft");
    loadPredictionIntoEditor(false, pendingDraft);
    finishEditorEdit();
  });
  elements.discardDraft.addEventListener("click", () => {
    removeDraft();
    updateSaveState();
  });
  elements.loadSavedBracket.addEventListener("click", () => {
    if (state.predictionsLocked || !state.savedPrediction) return;
    if (hasEditorPicks()) rememberEditor("loading saved bracket");
    loadPredictionIntoEditor(false);
    if (!pendingDraft) finishEditorEdit();
  });
}
