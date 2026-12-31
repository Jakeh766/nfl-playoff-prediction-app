const assert = require("node:assert/strict");
const test = require("node:test");
const vm = require("node:vm");

const { load } = require("./frontend-source.cjs");

function makeElement(id, tagName, inert = false) {
  return { id, tagName, inert, dataset: {} };
}

test("account modal leaves password-manager UI outside the page interactive", () => {
  const header = makeElement("site-header", "HEADER");
  const main = makeElement("", "MAIN");
  const toast = makeElement("toast", "DIV");
  const dialogs = makeElement("site-dialogs", "DIV");
  const footer = makeElement("site-footer", "FOOTER", true);
  const extensionOverlay = makeElement("extension-overlay", "BW-OVERLAY");
  const children = [header, main, toast, dialogs, footer, extensionOverlay];
  const document = {
    querySelectorAll(selector) {
      return children.filter((element) => selector.split(",").some((part) => {
        const rule = part.trim();
        if (rule === "body > :not(#site-dialogs)") return element !== dialogs;
        if (rule === "body > main") return element === main;
        if (rule.startsWith("body > #")) return element.id === rule.slice(8);
        if (rule.startsWith("#")) return element.id === rule.slice(1);
        return false;
      }));
    },
  };
  const context = vm.createContext({ document, elements: { accountDialog: { addEventListener() {} } } });
  load(context, "ui.js");

  vm.runInContext("setAccountModalBackgroundInert(true)", context);
  for (const element of [header, main, toast, footer]) {
    assert.equal(element.inert, true, `${element.id || "main"} is background`);
  }
  assert.equal(dialogs.inert, false, "account dialog remains interactive");
  assert.equal(extensionOverlay.inert, false, "injected autofill suggestion remains clickable");

  vm.runInContext("setAccountModalBackgroundInert(false)", context);
  for (const element of [header, main, toast]) assert.equal(element.inert, false);
  assert.equal(footer.inert, true, "pre-existing inert state is preserved");
  assert.equal(extensionOverlay.inert, false);
});

test("password visibility keeps the password and announces the next action", () => {
  const input = { type: "password", value: "test-password" };
  const attributes = { "aria-controls": "login-password" };
  const toggle = {
    getAttribute: name => attributes[name],
    setAttribute: (name, value) => { attributes[name] = value; },
  };
  const context = vm.createContext({
    document: { getElementById: id => id === "login-password" ? input : null },
    elements: { accountDialog: { addEventListener() {} } },
  });
  load(context, "ui.js");
  for (const visible of [true, false]) {
    context.setPasswordVisibility(toggle, visible);
    assert.equal(input.type, visible ? "text" : "password");
    assert.equal(input.value, "test-password");
    assert.equal(attributes["aria-label"], visible ? "Hide password" : "Show password");
    assert.equal(attributes["aria-pressed"], String(visible));
  }
});
