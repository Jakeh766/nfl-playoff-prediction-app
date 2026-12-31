const assert = require("node:assert/strict");
const test = require("node:test");
const vm = require("node:vm");

const { load } = require("./frontend-source.cjs");

function boot(environment, hostname, locked = false, sport = "nfl") {
  const classes = new Set();
  let edits = 0;
  const button = { classList: { add: name => classes.add(name) } };
  const context = vm.createContext({
    URLSearchParams,
    window: { AUTH_CONFIG: { environment }, location: { hostname, search: "?sport=" + sport } },
    document: { body: { dataset: { page: "picks" } },
      querySelector: selector => selector === "#randomize-bracket" ? button : null },
    rememberEditor() {},
  });
  load(context, "sports.js", "teams.js", "app.js", "editor-state.js", "picks.js");
  const state = vm.runInContext("state", context);
  state.predictionsLocked = locked;
  state.seeds = { sentinel: "saved picks" };
  // Stop at the first attempted edit; guarded calls must never reach it.
  context.createEmptyDivisionWinners = () => { edits++; throw new Error("randomize attempted"); };
  return { classes, state, context, edits: () => edits };
}

test("production hides randomize and refuses direct calls for NFL and NBA picks", () => {
  for (const environment of ["prod", undefined, "unexpected"]) {
    for (const hostname of ["predictplayoffs.com", "www.predictplayoffs.com"]) {
      for (const sport of ["nfl", "nba"]) {
        const app = boot(environment, hostname, false, sport);
        const before = JSON.stringify(app.state);
        vm.runInContext("randomizeBracket()", app.context);
        assert.ok(app.classes.has("hidden"));
        assert.equal(app.edits(), 0);
        assert.equal(JSON.stringify(app.state), before);
      }
    }
  }
});

test("dev and local preview retain randomize while locked picks reject it", () => {
  for (const [environment, hostname] of [
    ["dev", "dev.example.com"], [undefined, "localhost"], [undefined, "127.0.0.1"],
  ]) {
    const open = boot(environment, hostname);
    assert.equal(open.classes.has("hidden"), false);
    assert.throws(() => vm.runInContext("randomizeBracket()", open.context), /randomize attempted/);
    assert.equal(open.edits(), 1);
    const locked = boot(environment, hostname, true);
    vm.runInContext("randomizeBracket()", locked.context);
    assert.equal(locked.edits(), 0);
  }
});
