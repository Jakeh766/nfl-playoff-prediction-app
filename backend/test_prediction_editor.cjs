const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const editorScripts = ["editor-state.js", "seed-picker.js", "bracket-view.js", "picks.js"]
  .map(file => fs.readFileSync(path.join(__dirname, "../frontend", file), "utf8"));
const historySource = fs.readFileSync(`${__dirname}/../frontend/editor-history.js`, "utf8");
const locks = fs.readFileSync(`${__dirname}/../frontend/prediction-window.js`, "utf8");

function control() {
  const attributes = {};
  const classes = new Set();
  return { textContent: "", disabled: false,
    classList: { add: (...values) => values.forEach(value => classes.add(value)),
      remove: (...values) => values.forEach(value => classes.delete(value)),
      contains: value => classes.has(value),
      toggle(value, enabled) { enabled ? classes.add(value) : classes.delete(value); } },
    setAttribute: (key, value) => { attributes[key] = value; },
    getAttribute: key => attributes[key], removeAttribute: key => { delete attributes[key]; },
    focus() {}, scrollIntoView() {} };
}

function boot({ useBracketRules = false } = {}) {
  const record = { seeds: { AFC: ["One", "Two"], NFC: ["Three", "Four"] },
    divisionWinners: { AFC: { North: "One" }, NFC: { South: "Three" } },
    picks: { AFC: { conf: "One" }, NFC: { conf: "Three" }, superBowl: "One" },
    bracketBuilt: true, savedAt: Date.UTC(2026, 9, 8, 14, 57),
    score: { total: 172, possible: 200 } };
  const state = { ...structuredClone(record), savedPrediction: structuredClone(record),
    signedIn: true, leaderboardName: "Player", predictionsLocked: false,
    predictionLoading: false, predictionLoadFailed: false,
    predictionSaving: false, predictionDeleting: false };
  const elements = Object.fromEntries(["saveState", "savePrediction", "bracketShareSlot", "bracketShareHelp",
    "predictionSettings", "deletePrediction", "predictionLoadError", "predictor", "bracketSection",
    "confirmDeletePrediction", "cancelDeletePrediction", "deletePredictionConfirmation", "deletePredictionMessage",
    "afcSeeds", "nfcSeeds", "buildBracket", "randomizeBracket", "seedingMessage"].map(key => [key, control()]));
  const time = control(), share = control();
  elements.saveState.querySelector = () => time;
  elements.bracketShareSlot.querySelector = () => share;
  const calls = [], toasts = [];
  const sandbox = vm.createContext({ state, elements, window: {}, PAGE: "picks", SPORT: "nfl",
    CONFERENCES: ["AFC", "NFC"], TEAM_DIVISIONS: {}, IS_NBA: false,
    document: { addEventListener() {}, body: { classList: control().classList } },
    Intl, Date, clearInterval, setInterval, requestAnimationFrame: action => action(),
    clone: structuredClone, closeAccountModal() {}, renderSeedSelectors() {},
    showToast: message => toasts.push(message),
    apiRequest: async (path, options = {}) => {
      calls.push({ path, options });
      return { ...JSON.parse(options.body), savedAt: record.savedAt + 60_000 };
    } });
  for (const script of editorScripts) vm.runInContext(script, sandbox);
  vm.runInContext(historySource, sandbox);
  vm.runInContext(locks, sandbox);
  sandbox.renderSeedSelectors = () => {};
  if (useBracketRules) {
    vm.runInContext(fs.readFileSync(`${__dirname}/../frontend/bracket.js`, "utf8"), sandbox);
    sandbox.renderConferenceSeeds = () => {};
    sandbox.renderConferenceBracket = () => {};
  } else {
    sandbox.clearInvalidDownstreamPicks = () => {};
    sandbox.renderBracket = () => {};
    sandbox.validateSeeding = () => "";
    sandbox.allGamesPicked = () => true;
    sandbox.getConferenceWinner = conference => state.picks[conference].conf;
  }
  sandbox.renderSuperBowl = () => {};
  sandbox.emptySeeds = () => ({ AFC: [], NFC: [] });
  sandbox.createEmptyPicks = () => ({ AFC: {}, NFC: {}, superBowl: "" });
  sandbox.createEmptyDivisionWinners = () => ({ AFC: {}, NFC: {} });
  return { sandbox, state, elements, time, share, record, calls, toasts };
}

function seededEditor(nba = false) {
  const app = boot({ useBracketRules: true });
  const { state, sandbox } = app;
  sandbox.IS_NBA = nba;
  sandbox.SEED_COUNT = nba ? 8 : 7;
  sandbox.CONFERENCES = nba ? ["West", "East"] : ["AFC", "NFC"];
  for (const conference of sandbox.CONFERENCES) {
    const teams = Array.from({ length: sandbox.SEED_COUNT }, (_, i) => conference + (i + 1));
    state.seeds[conference] = teams;
    state.divisionWinners[conference] = nba ? {} : { North: teams[0], South: teams[1], East: teams[2], West: teams[3] };
    state.picks[conference] = {};
    for (const round of ["wildCard", "divisional", "championship"]) {
      for (const game of sandbox.getConferenceGames(conference)[round]) {
        state.picks[conference][game.id] = game.teams[0].name;
      }
    }
  }
  sandbox.TEAMS = structuredClone(state.seeds);
  sandbox.DIVISION_TEAMS = { AFC: { North: ["AFC1", "AFC5", "AFC9"] } };
  state.picks.superBowl = state.seeds[sandbox.CONFERENCES[0]][0];
  state.savedPrediction = structuredClone({ seeds: state.seeds, picks: state.picks,
    bracketBuilt: true, divisionWinners: state.divisionWinners });
  assert.equal(sandbox.allGamesPicked(), true);
  return app;
}

test("a changed pick invalidates downstream winners before the bracket is redrawn", () => {
  for (const nba of [false, true]) {
    const { sandbox, state } = seededEditor(nba);
    const [side, other] = sandbox.CONFERENCES;
    const first = sandbox.getConferenceGames(side).wildCard[0];
    sandbox.recordGameWinner(side, first.id, first.teams[1].name, false);
    assert.equal(state.picks[side][first.id], first.teams[1].name);
    assert.deepEqual(state.picks[other], state.savedPrediction.picks[other]);
    if (nba) {
      assert.equal(state.picks[side].conf, undefined);
      assert.equal(state.picks.superBowl, "");
    } else {
      // The top seed still advances after a change in its opponent.
      assert.equal(state.picks[side].conf, "AFC1");
      assert.equal(state.picks[side]["div-2"], undefined);
    }
  }
});

test("the last NFL winner requires an explicit pick and undoes separately", () => {
  for (let vacant = 0; vacant < 4; vacant++) {
    const { sandbox, state, elements } = seededEditor();
    elements.undoPick = control();
    state.bracketBuilt = false;
    const third = (vacant + 1) % 4;
    const expected = [...state.seeds.AFC];
    state.seeds.AFC[vacant] = "";
    state.seeds.AFC[third] = "";
    const before = [...state.seeds.AFC];
    sandbox.handleSeedChange("AFC", third, expected[third]);
    assert.equal(state.seeds.AFC[vacant], "");
    sandbox.handleSeedChange("AFC", vacant, expected[vacant]);
    assert.deepEqual(state.seeds.AFC, expected);
    sandbox.undoEditorChange();
    assert.equal(state.seeds.AFC[vacant], "");
    assert.equal(state.seeds.AFC[third], expected[third]);
    sandbox.undoEditorChange();
    assert.deepEqual(state.seeds.AFC, before);
  }
});

test("NFL wild cards swap without losing valid winners, and swapping back restores sharing", () => {
  const { state, sandbox, share } = seededEditor();
  sandbox.handleSeedChange("AFC", 4, "AFC7");
  assert.deepEqual(state.seeds.AFC.slice(4), ["AFC7", "AFC6", "AFC5"]);
  assert.equal(sandbox.validateSeeding(), "");
  assert.deepEqual(state.picks, state.savedPrediction.picks);
  assert.equal(share.disabled, true);
  sandbox.handleSeedChange("AFC", 4, "AFC5");
  assert.equal(share.disabled, false);
});

test("changing the NFL bye clears invalid winners and keeps unrelated picks", () => {
  const { state, sandbox, toasts } = seededEditor();
  sandbox.handleSeedChange("AFC", 0, "AFC2");
  assert.equal(state.bracketBuilt, true);
  assert.equal(sandbox.allGamesPicked(), false);
  assert.equal(state.picks.AFC["wc-2-7"], undefined);
  assert.equal(state.picks.AFC["wc-3-6"], "AFC3");
  assert.equal(state.picks.AFC.conf, undefined);
  assert.equal(state.picks.superBowl, "");
  assert.deepEqual(state.picks.NFC, state.savedPrediction.picks.NFC);
  assert.match(toasts[0], /Pick 5 winners again/);
});

test("ordinary seed selections cannot bypass NFL divisions and the winner menu preserves the previous winner's place", () => {
  const { state, sandbox } = seededEditor();
  sandbox.handleSeedChange("AFC", 0, "AFC5");
  sandbox.handleSeedChange("AFC", 4, "AFC1");
  sandbox.handleSeedChange("AFC", 0, "NFC1");
  assert.deepEqual(state.seeds, state.savedPrediction.seeds);
  sandbox.handleDivisionWinnerChange("AFC", "North", "AFC5");
  assert.equal(state.seeds.AFC[0], "AFC5");
  assert.equal(state.seeds.AFC[4], "AFC1");
  assert.equal(sandbox.validateSeeding(), "");
  sandbox.handleDivisionWinnerChange("AFC", "North", "AFC9");
  assert.equal(state.seeds.AFC[0], "AFC9");
  assert.equal(sandbox.validateSeeding(), "");
});

test("dropping a wild card on its division winner swaps roles in either direction as one undoable edit", () => {
  for (const [from, to] of [[0, 4], [4, 0]]) {
    const { sandbox, state, elements } = seededEditor();
    elements.undoPick = control();
    sandbox.seedDropAction("AFC", from, to)();
    assert.equal(state.divisionWinners.AFC.North, "AFC5");
    assert.equal(state.seeds.AFC[0], "AFC5");
    assert.equal(state.seeds.AFC[4], "AFC1");
    assert.equal(sandbox.validateSeeding(), "");
    sandbox.undoEditorChange();
    assert.equal(sandbox.predictionHasUnsavedChanges(), false);
  }
});

test("seed drops reject incompatible divisions, missing teams and locked editors", () => {
  const { sandbox, state } = seededEditor();
  for (const [from, to] of [[0, 5], [5, 0], [1, 1], [0, -1], [0, 7]]) {
    assert.equal(sandbox.seedDropAction("AFC", from, to), null);
  }
  state.seeds.AFC[6] = "";
  assert.equal(sandbox.seedDropAction("AFC", 6, 4), null);
  sandbox.seedDropAction("AFC", 4, 6)();
  assert.deepEqual(state.seeds.AFC.slice(4), ["", "AFC6", "AFC5"]);
  state.predictionsLocked = true;
  assert.equal(sandbox.seedDropAction("AFC", 6, 5), null);
});

test("NBA drag swaps any pair in the conference and preserves the other conference", () => {
  const { sandbox, state } = seededEditor(true);
  sandbox.seedDropAction("West", 0, 7)();
  assert.deepEqual(state.seeds.West, ["West8", "West2", "West3", "West4", "West5", "West6", "West7", "West1"]);
  assert.deepEqual(state.picks.East, state.savedPrediction.picks.East);
  assert.equal(sandbox.validateSeeding(), "");
});

test("NBA swaps respect the fixed bracket and moving to an empty seed leaves no duplicate", () => {
  const { state, sandbox } = seededEditor(true);
  sandbox.handleSeedChange("West", 0, "West2");
  assert.equal(sandbox.validateSeeding(), "");
  assert.equal(state.picks.West["r1-1-8"], undefined);
  assert.equal(state.picks.West["r1-4-5"], "West4");
  assert.equal(state.picks.superBowl, "");
  assert.deepEqual(state.picks.East, state.savedPrediction.picks.East);
  state.bracketBuilt = false;
  state.seeds.West[7] = "";
  sandbox.handleSeedChange("West", 7, "West2");
  assert.equal(state.seeds.West[0], "");
  assert.equal(state.seeds.West[7], "West2");
  assert.equal(state.bracketBuilt, false);
});

test("a locked bracket rejects seed swaps and division changes", () => {
  const { state, sandbox } = seededEditor();
  state.predictionsLocked = true;
  sandbox.handleSeedChange("AFC", 0, "AFC2");
  sandbox.handleDivisionWinnerChange("AFC", "North", "AFC5");
  assert.equal(sandbox.predictionHasUnsavedChanges(), false);
});

function draftEditor() {
  const app = seededEditor();
  const { sandbox, state, elements } = app;
  const rows = new Map();
  sandbox.localStorage = {
    getItem: key => rows.get(key), setItem: (key, value) => rows.set(key, value),
    removeItem: key => rows.delete(key),
  };
  sandbox.loadAuthSession = () => ({ accessToken: "fixture" });
  sandbox.decodeJwtPayload = () => ({ sub: "viewer" });
  sandbox.DIVISION_ORDER = ["North", "South", "East", "West"];
  sandbox.DIVISION_TEAMS = Object.fromEntries(sandbox.CONFERENCES.map(side =>
    [side, Object.fromEntries(sandbox.DIVISION_ORDER.map((key, index) => [key, [side + (index + 1)]]))]));
  state.savedPrediction.savedAt = 100;
  state.predictionWindow = { season: 2026, devNflUnlocked: true };
  elements.undoPick = control();
  sandbox.initializeEditorSession();
  return { ...app, rows, key: "picks.draft.viewer.nfl.2026" };
}

test("undo restores every affected round and removes a reverted draft", () => {
  const { sandbox, state, share, rows, key } = draftEditor();
  sandbox.handleSeedChange("AFC", 0, "AFC2");
  assert.equal(state.picks.superBowl, "");
  assert.equal(share.disabled, true);
  assert.deepEqual(Object.keys(JSON.parse(rows.get(key)).draft).sort(),
    ["bracketBuilt", "divisionWinners", "picks", "seeds"]);
  sandbox.undoEditorChange();
  assert.deepEqual(state.picks, state.savedPrediction.picks);
  assert.equal(rows.size, 0);
  assert.equal(share.disabled, false);
});

test("drafts are scoped by viewer and season and invalidated by a newer submission", () => {
  const { sandbox, state, rows, key } = draftEditor();
  sandbox.handleGamePick("", "super-bowl", "NFC1", true);
  const recovered = () => vm.runInContext("pendingDraft?.picks.superBowl", sandbox);
  function reopen() {
    sandbox.resetEditorSession();
    sandbox.loadPredictionIntoEditor(false, null);
    sandbox.initializeEditorSession();
    assert.equal(sandbox.hasEditorPicks(), false);
  }
  reopen();
  assert.equal(recovered(), "NFC1");
  sandbox.decodeJwtPayload = () => ({ sub: "other" });
  reopen();
  assert.equal(recovered(), undefined);
  sandbox.decodeJwtPayload = () => ({ sub: "viewer" });
  state.predictionWindow.season = 2027;
  reopen();
  assert.equal(recovered(), undefined);
  assert.ok(rows.has(key));
  state.predictionWindow.season = 2026;
  state.savedPrediction.savedAt++;
  reopen();
  assert.equal(recovered(), undefined);
  assert.equal(rows.size, 0);
});

test("storage errors do not break edits or undo, and corrupt drafts are ignored", () => {
  const { sandbox, rows, key, state } = draftEditor();
  rows.set(key, "{");
  sandbox.initializeEditorSession();
  assert.equal(rows.has(key), false);
  sandbox.localStorage.setItem = () => { throw new Error("storage full"); };
  sandbox.handleSeedChange("AFC", 0, "AFC2");
  assert.equal(state.seeds.AFC[0], "AFC2");
  assert.equal(vm.runInContext("draftStored", sandbox), false);
  sandbox.undoEditorChange();
  assert.equal(state.seeds.AFC[0], "AFC1");
});

test("a temporary loading lock never prefills dev NFL, even when the saved record arrives first", async () => {
  const { sandbox, state, record } = boot();
  state.savedPrediction = null;
  state.predictionsLocked = true;
  sandbox.loadPredictionIntoEditor(false, null);
  sandbox.apiRequest = async () => structuredClone(record);
  await sandbox.refreshSavedPrediction();
  assert.equal(sandbox.hasEditorPicks(), false);
  state.predictionWindow = { season: 2026, devNflUnlocked: true };
  sandbox.setPredictionEditingLocked(false);
  sandbox.initializeEditorSession();
  assert.equal(sandbox.hasEditorPicks(), false);
  assert.deepEqual(state.savedPrediction, record);
  state.predictionWindow.devNflUnlocked = false;
  sandbox.initializeEditorSession();
  assert.deepEqual(state.seeds, record.seeds);
});

test("first-save state and saved timestamps use persisted metadata and locale date/time", () => {
  const { sandbox, state, elements, time, share, record } = boot();
  state.savedPrediction = null;
  sandbox.updateSaveState();
  assert.equal(time.textContent, "Not saved yet");
  assert.equal(elements.savePrediction.textContent, "Save bracket");
  assert.equal(share.disabled, true);
  state.savedPrediction = record;
  sandbox.updateSaveState();
  assert.equal(time.dateTime, new Date(record.savedAt).toISOString());
  assert.equal(time.textContent, "Saved " + new Intl.DateTimeFormat(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  }).format(new Date(record.savedAt)));
  assert.equal(share.disabled, false);
  assert.equal(elements.savePrediction.disabled, true);
  sandbox.loadPredictionIntoEditor(false);
  assert.equal(state.savedAt, record.savedAt, "loading never generates a new saved timestamp");
});

test("pick, seed and division changes gate sharing; reverting restores the saved state", () => {
  const { sandbox, state, elements, time, share, record } = boot();
  sandbox.handleGamePick("", "super-bowl", "Three", true);
  assert.equal(time.textContent, "Unsaved changes");
  assert.equal(share.disabled, true);
  assert.equal(elements.bracketShareHelp.textContent, "Save changes before sharing");
  assert.equal(elements.savePrediction.textContent, "Save changes");
  assert.equal(state.savedAt, record.savedAt);
  sandbox.handleGamePick("", "super-bowl", "One", true);
  assert.equal(share.disabled, false);
  for (const change of [() => { state.seeds.AFC.reverse(); },
    () => { state.divisionWinners.AFC.North = "Two"; }]) {
    change(); sandbox.updateSaveState();
    assert.equal(share.disabled, true);
    sandbox.loadPredictionIntoEditor(false);
    assert.equal(share.disabled, false);
  }
});

test("comparison ignores scores and object key order, and supports older records without divisions", () => {
  const { sandbox, state } = boot();
  state.savedPrediction.score = { total: 999 };
  state.picks = { superBowl: "One", NFC: { conf: "Three" }, AFC: { conf: "One" } };
  assert.equal(sandbox.predictionHasUnsavedChanges(), false);
  delete state.savedPrediction.divisionWinners;
  assert.equal(sandbox.predictionHasUnsavedChanges(), false);
});

test("NBA's canonical empty division object does not disable sharing after a successful save", async () => {
  const { sandbox, state, share, elements } = boot();
  sandbox.IS_NBA = true;
  state.divisionWinners = { West: {}, East: {} };
  state.savedPrediction.divisionWinners = {};
  sandbox.updateSaveState();
  assert.equal(share.disabled, false);
  assert.equal(elements.savePrediction.disabled, true);
  state.picks.superBowl = "Three";
  sandbox.apiRequest = async (_path, options) => ({ ...JSON.parse(options.body),
    divisionWinners: {}, savedAt: Date.UTC(2026, 9, 8, 15, 14) });
  await sandbox.savePrediction();
  assert.equal(share.disabled, false);
  assert.equal(elements.savePrediction.disabled, true);
});

test("saving changes updates the timestamp and avoids duplicate writes", async () => {
  const { sandbox, state, time, share, calls, toasts } = boot();
  await sandbox.savePrediction();
  assert.equal(calls.length, 0);
  state.picks.superBowl = "Three";
  await sandbox.savePrediction();
  assert.equal(calls.length, 1);
  assert.equal(time.dateTime, new Date(state.savedPrediction.savedAt).toISOString());
  assert.equal(share.disabled, false);
  assert.deepEqual(toasts, ["Prediction saved"]);
});

test("failed saves preserve the draft and saved timestamp; load failures prevent overwrites", async () => {
  const { sandbox, state, share, record, elements } = boot();
  state.picks.superBowl = "Three";
  sandbox.apiRequest = async () => { throw new Error("Service unavailable"); };
  await sandbox.savePrediction();
  assert.equal(state.savedPrediction.savedAt, record.savedAt);
  assert.equal(state.picks.superBowl, "Three");
  assert.equal(share.disabled, true);
  await sandbox.refreshSavedPrediction();
  assert.equal(state.predictionLoadFailed, true);
  assert.equal(elements.savePrediction.disabled, true);
  assert.match(elements.predictionLoadError.textContent, /Refresh before saving or sharing/);
});

test("edits during an in-flight save remain dirty instead of sharing an older snapshot", async () => {
  const { sandbox, state, share, elements, time } = boot();
  state.picks.superBowl = "Three";
  let finish;
  sandbox.apiRequest = (_path, options) => new Promise(resolve => {
    finish = () => resolve({ ...JSON.parse(options.body), savedAt: Date.UTC(2026, 9, 8, 15, 14) });
  });
  const saving = sandbox.savePrediction();
  assert.equal(elements.savePrediction.textContent, "Saving…");
  assert.equal(share.disabled, true);
  state.picks.superBowl = "One";
  finish(); await saving;
  assert.equal(state.savedPrediction.picks.superBowl, "Three");
  assert.equal(state.picks.superBowl, "One");
  assert.equal(time.textContent, "Unsaved changes");
  assert.equal(share.disabled, true);
});

test("locking restores the persisted bracket, preserves its timestamp, and keeps sharing available", async () => {
  const { sandbox, state, elements, share, record, time, calls } = boot();
  state.picks.superBowl = "Three";
  sandbox.setPredictionEditingLocked(true);
  assert.equal(state.picks.superBowl, record.picks.superBowl);
  assert.equal(time.dateTime, new Date(record.savedAt).toISOString());
  assert.equal(elements.savePrediction.disabled, true);
  assert.equal(share.disabled, false);
  sandbox.handleGamePick("", "super-bowl", "Three", true);
  await sandbox.savePrediction();
  assert.equal(state.picks.superBowl, record.picks.superBowl);
  assert.equal(calls.length, 0);
});

test("a picks page left open locks at the deadline without a homepage countdown", () => {
  const { sandbox, state, record, share } = boot();
  state.predictionWindow = { lockAt: new Date(Date.now() - 1000).toISOString(), devNflUnlocked: true };
  state.predictionClockOffset = 0;
  state.picks.superBowl = "Three";
  sandbox.renderPredictionCountdown();
  assert.equal(state.predictionsLocked, false);
  state.predictionWindow.devNflUnlocked = false;
  sandbox.renderPredictionCountdown();
  assert.equal(state.predictionsLocked, true);
  assert.equal(state.picks.superBowl, record.picks.superBowl);
  assert.equal(share.disabled, false);
});

test("a saved prediction loaded after the deadline replaces any earlier local draft", async () => {
  const { sandbox, state, share, record } = boot();
  state.savedPrediction = null;
  state.predictionsLocked = true;
  state.predictionWindow = { locked: true };
  state.picks.superBowl = "Three";
  sandbox.apiRequest = async () => structuredClone(record);
  await sandbox.refreshSavedPrediction();
  assert.equal(state.picks.superBowl, record.picks.superBowl);
  assert.equal(state.savedAt, record.savedAt);
  assert.equal(share.disabled, false);
});

test("prediction deletion uses only the existing sport-specific endpoint and handles failure", async () => {
  const { sandbox, state, calls, share, elements } = boot();
  sandbox.apiRequest = async (path, options) => { calls.push({ path, options }); throw new Error("Try again"); };
  await sandbox.deletePrediction();
  assert.ok(state.savedPrediction);
  assert.match(elements.deletePredictionMessage.textContent, /Try again/);
  sandbox.apiRequest = async (path, options) => { calls.push({ path, options }); return { deleted: true }; };
  await sandbox.deletePrediction();
  assert.equal(state.savedPrediction, null);
  assert.equal(share.disabled, true);
  assert.equal(state.bracketBuilt, false);
  assert.deepEqual(calls.map(call => [call.path, call.options.method]), [
    ["/api/prediction", "DELETE"], ["/api/prediction", "DELETE"],
  ]);
});
