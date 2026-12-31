const assert = require("node:assert/strict");
const test = require("node:test");
const vm = require("node:vm");

const { authContext } = require("./frontend-source.cjs");

function boot(blocked) {
  const calls = [];
  const records = { nfl: true, nba: true, profile: true, account: true };
  const elements = {
    deleteAccountConfirmation: { value: "DELETE" },
    confirmDeleteAccount: { setAttribute() {}, removeAttribute() {} },
    deleteAccountMessage: {}, deleteAccountDialog: { close() {} },
  };
  const context = authContext({
    elements, state: {},
    localStorage: { "picks.draft.user.nba.2027": "a", "picks.draft.user.nfl.2026": "b",
      "picks.draft.other.nfl.2026": "c", removeItem(key) { delete this[key]; } },
  }, {
    decodeJwtPayload: () => ({ sub: "user" }),
    getValidAccessToken: async () => "access",
    apiRequest: async (route, options = {}) => {
      calls.push(`${options.method || "GET"} ${route}`);
      // The current NFL page cannot see the NBA-only group this user manages.
      if (route === "/api/groups") return { groups: [] };
      if (route === "/api/prediction") records.nfl = false;
      if (route === "/api/profile") {
        if (blocked) throw new Error("Transfer commissioner for your NBA group first");
        records.nfl = records.nba = records.profile = false;
      }
      return {};
    },
    requestCognito: async operation => { calls.push(operation); records.account = false; },
    clearAuthSession() {}, renderAuthentication() {}, showAuthPanel() {},
  });
  return { context, calls, records, elements };
}

test("blocked account deletion preserves both sports' predictions and the account", async () => {
  const app = boot(true);
  await app.context.submitDeleteAccount({ preventDefault() {} });
  assert.deepEqual(app.records, { nfl: true, nba: true, profile: true, account: true });
  assert.match(app.elements.deleteAccountMessage.textContent, /Transfer commissioner/);
  assert.equal(vm.runInContext("deleteAccountPending", app.context), false);
});

test("account deletion uses the server's cross-sport cleanup before deleting Cognito", async () => {
  const app = boot(false);
  await app.context.submitDeleteAccount({ preventDefault() {} });
  assert.deepEqual(app.calls, ["DELETE /api/profile", "DeleteUser"]);
  assert.deepEqual(app.records, { nfl: false, nba: false, profile: false, account: false });
  assert.equal(app.context.localStorage["picks.draft.user.nba.2027"], undefined);
  assert.equal(app.context.localStorage["picks.draft.user.nfl.2026"], undefined);
  assert.equal(app.context.localStorage["picks.draft.other.nfl.2026"], "c");
  assert.doesNotMatch(app.elements.deleteAccountMessage.textContent, /Could not delete/);
});
