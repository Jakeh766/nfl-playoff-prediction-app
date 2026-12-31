// Execute the same classic scripts as the page, preserving file names in test failures.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function read(name) {
  return fs.readFileSync(path.join(__dirname, "../frontend", name), "utf8");
}

function load(context, ...files) {
  for (const filename of files) vm.runInContext(read(filename), context, { filename });
}

function authContext({ window, ...globals }, overrides = {}) {
  const context = vm.createContext({
    URLSearchParams, elements: {}, ...globals,
    window: { location: { search: "" }, AUTH_CONFIG: { region: "us-east-1", clientId: "test-client" }, ...window },
  });
  load(context, "auth.js");
  return Object.assign(context, overrides);
}

module.exports = { read, load, authContext };
