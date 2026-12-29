// Optional browser integration checks. No live accounts, AWS, or deployment.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { chromium } = require(process.env.PP_PLAYWRIGHT_MODULE || "playwright");
const root = path.resolve(__dirname, "../frontend");
const output = path.join(root, "screenshots");
fs.mkdirSync(output, { recursive: true });
const server = http.createServer((request, response) => {
  const route = new URL(request.url, "http://localhost").pathname;
  const relative = route === "/" ? "index.html" : route.slice(1);
  const target = path.resolve(root, relative);
  if (!target.startsWith(root + path.sep) || !fs.existsSync(target) || !fs.statSync(target).isFile()) {
    response.writeHead(404).end(); return;
  }
  const ext = path.extname(target);
  const types = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png" };
  // Same CSP restrictions relevant to cards: no inline scripts/styles; blob images only for local PNG previews.
  response.setHeader("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' blob: https://a.espncdn.com; connect-src 'self' https://cognito-idp.us-east-1.amazonaws.com; object-src 'none'; base-uri 'self'");
  response.writeHead(200, { "Content-Type": types[ext] || "application/octet-stream" });
  fs.createReadStream(target).pipe(response);
});

async function checkSeedDragging(page, sport) {
  const rows = page.locator("#afc-seeds .seed-row");
  const first = rows.first();
  const original = await page.evaluate(() => editablePrediction());
  const firstSide = sport === "nba" ? "West" : "AFC";
  const before = original.seeds[firstSide];
  const swapped = [before[1], before[0], ...before.slice(2)];
  const current = () => page.evaluate(() => editablePrediction());
  async function center(locator) {
    const box = await locator.boundingBox();
    return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  }
  for (const cancel of ["escape", "outside", ""]) {
    // The preceding dropdown and cancelled drags can change the scroll position.
    await first.evaluate(row => row.scrollIntoView({ behavior: "instant", block: "center" }));
    await first.scrollIntoViewIfNeeded();
    const start = await center(first);
    const target = await center(cancel === "outside" ? page.locator("#nfc-seeds .seed-row").first() : rows.nth(1));
    await page.mouse.move(start.x, start.y);
    await page.mouse.down();
    await page.mouse.move(target.x, target.y, { steps: 6 });
    await page.locator(".seed-drag-preview").waitFor();
    if (!cancel) await page.locator("#afc-seeds .seed-drop-target [data-seed-index='1']").waitFor();
    if (cancel === "escape") await page.keyboard.press("Escape");
    await page.mouse.up();
    assert.equal(await page.locator(".seed-drag-preview, .seed-drop-allowed, .seed-drop-target").count(), 0);
    assert.equal(await page.locator(".seed-listbox:visible").count(), 0);
    if (cancel) assert.deepEqual(await current(), original);
  }
  assert.deepEqual((await current()).seeds[firstSide], swapped);
  await page.keyboard.press("Control+z");
  assert.deepEqual(await current(), original, "a drop and cleared winners undo together");

  await page.setViewportSize({ width: 390, height: 844 });
  const cdp = await page.context().newCDPSession(page);
  const touch = (type, ...touchPoints) => cdp.send("Input.dispatchTouchEvent", { type, touchPoints });
  try {
    await cdp.send("Emulation.setTouchEmulationEnabled", { enabled: true });
    await first.evaluate(row => row.scrollIntoView({ behavior: "instant", block: "center" }));
    const grip = await center(first.locator(".seed-drag-handle"));
    const destination = await center(rows.nth(1));
    await touch("touchStart", grip);
    await touch("touchMove", { x: grip.x, y: grip.y + 20 });
    await touch("touchMove", destination);
    await page.locator("#afc-seeds .seed-drop-target [data-seed-index='1']").waitFor();
    assert.equal(await page.locator(".seed-drag-preview small").textContent(), "Swap with #2");
    await page.screenshot({ path: path.join(output, `drag-${sport}-mobile.png`) });
    await touch("touchEnd");
    assert.deepEqual((await current()).seeds[firstSide], swapped);
    assert.equal(await page.locator(".seed-listbox:visible").count(), 0);
    await page.locator("#undo-pick").click();
    assert.deepEqual(await current(), original);
    await touch("touchStart", grip);
    await touch("touchMove", destination);
    await touch("touchCancel");
    assert.equal(await page.locator(".seed-drag-preview").count(), 0);
    assert.deepEqual(await current(), original);
  } finally {
    await cdp.send("Emulation.setTouchEmulationEnabled", { enabled: false });
    await cdp.detach();
  }
}

(async () => {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch({ channel: process.env.PP_BROWSER_CHANNEL || "msedge", headless: true });
  const errors = [];
  const events = [];
  const records = new Map();
  let savedAt = Date.UTC(2026, 9, 8, 14, 57);
  async function boot(signedIn, hasNativeShare = true, device = {}, viewer = "JakeH") {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true, ...device });
    await context.addInitScript(({ signedIn, hasNativeShare }) => {
      if (signedIn) localStorage.setItem("road-to-bowl.auth.session", JSON.stringify({ accessToken: `fixture.${btoa(JSON.stringify({ sub: "test-user" }))}.fixture`, idToken: "", expiresAt: Date.now() + 3600000 }));
      window.shareCalls = 0;
      Object.defineProperty(navigator, "userActivation", { value: { get isActive() { return Boolean(window.nativeActivation); } } });
      Object.defineProperty(navigator, "canShare", { writable: true, configurable: true, value: ({ files }) => !window.disableImageSharing && Boolean(files?.length) });
      Object.defineProperty(navigator, "share", { writable: true, configurable: true, value: hasNativeShare ? async payload => {
        window.shareCalls += 1;
        if (window.holdShare) await new Promise(resolve => { window.finishShare = resolve; });
        if (window.cancelShare) throw new DOMException("Cancelled", "AbortError");
        if (window.failShare) throw new DOMException("Unavailable", "NotAllowedError");
        const bytes = new Uint8Array(await payload.files[0].arrayBuffer());
        window.sharedPayload = { signature: Array.from(bytes.slice(0, 8)), title: payload.title, keys: Object.keys(payload), files: payload.files?.map(file => ({ name: file.name, type: file.type, size: file.size })) };
      } : undefined });
      const encodePng = HTMLCanvasElement.prototype.toBlob;
      HTMLCanvasElement.prototype.toBlob = function (callback, ...args) {
        if (this.width === 2400 && this.height === 1260) window.bracketCanvas = this;
        if (window.failImageEncode) { callback(null); return; }
        return encodePng.call(this, callback, ...args);
      };
      const decodeImage = HTMLImageElement.prototype.decode;
      HTMLImageElement.prototype.decode = async function () {
        await decodeImage.call(this);
        if (this.src.startsWith("blob:") && window.bracketCanvas) {
          for (const property of ["bracketText", "bracketLabels", "bracketLogos", "bracketPaths"]) {
            this[property] = window.bracketCanvas[property];
          }
        }
      };
      const clickAnchor = HTMLAnchorElement.prototype.click;
      HTMLAnchorElement.prototype.click = function () {
        if (this.download && window.failDownload) throw new Error("Download blocked");
        return clickAnchor.call(this);
      };
      const fillText = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function (...args) {
        if (this.canvas.width === 2400 && this.canvas.height === 1260) {
          (this.canvas.bracketText || (this.canvas.bracketText = [])).push(String(args[0]));
          (this.canvas.bracketLabels || (this.canvas.bracketLabels = [])).push({ text: String(args[0]), color: this.fillStyle });
        }
        return fillText.apply(this, args);
      };
      const drawImage = CanvasRenderingContext2D.prototype.drawImage;
      CanvasRenderingContext2D.prototype.drawImage = function (...args) {
        if (this.canvas.width === 2400 && this.canvas.height === 1260) {
          (this.canvas.bracketLogos || (this.canvas.bracketLogos = [])).push({ src: args[0].src || "", x: args[1], y: args[2], width: args[3], height: args[4] });
        }
        return drawImage.apply(this, args);
      };
      for (const method of ["beginPath", "moveTo", "lineTo", "stroke"]) {
        const original = CanvasRenderingContext2D.prototype[method];
        CanvasRenderingContext2D.prototype[method] = function (...args) {
          if (this.canvas.width === 2400 && this.canvas.height === 1260) {
            if (method === "beginPath") this.sharePath = [];
            if (method === "moveTo" || method === "lineTo") this.sharePath?.push(args.slice(0, 2));
            if (method === "stroke" && this.strokeStyle === "#536a84" && this.lineWidth === 2) {
              (this.canvas.bracketPaths || (this.canvas.bracketPaths = [])).push(this.sharePath);
            }
          }
          return original.apply(this, args);
        };
      }
    }, { signedIn, hasNativeShare });
    await context.route("**/auth-config.js", route => route.fulfill({ contentType: "application/javascript", body: 'window.AUTH_CONFIG = {environment:"dev", clientId:"fixture", region:"us-east-1"};' }));
    await context.route("**/api/**", async route => {
      const request = route.request();
      const url = new URL(request.url());
      const sport = url.searchParams.get("sport") === "nba" ? "nba" : "nfl";
      let result = {}, status = 200;
      const record = records.get(sport);
      if (url.pathname === "/api/profile") result = { leaderboardName: viewer };
      else if (url.pathname === "/api/prediction-window") result = { season: sport === "nba" ? 2027 : 2026, locked: false, serverTime: Date.now(), lockAt: "2099-12-31T23:59:59Z", devNflUnlocked: sport === "nfl" };
      else if (url.pathname === "/api/win-totals") result = { totals: {}, source: "Browser fixture" };
      else if (url.pathname === "/api/groups" && request.method() === "POST") result = { groupId: "fixture-group", groupName: "Browser Crew", sports: [sport], isCreator: true };
      else if (url.pathname === "/api/groups") result = { groups: [] };
      else if (url.pathname.endsWith("/invite")) result = { groupId: "fixture-group", groupName: "Browser Crew", inviteCode: "PRIVATE" };
      else if (url.pathname === "/api/analytics") { events.push(JSON.parse(request.postData())); status = 202; }
      else if (url.pathname === "/api/prediction" && request.method() === "PUT") {
        result = { ...JSON.parse(request.postData()), leaderboardName: "JakeH", savedAt: (savedAt += 60000), season: sport === "nba" ? 2027 : 2026,
          score: { status: "Playoffs in progress", regularSeason: 100, playoffs: 72, total: 172, possible: 200, maximum: 300 },
          vegasScore: { possible: 260, total: 181.25 }, championStatus: "alive" };
        if (sport === "nba") result.divisionWinners = {};
        records.set(sport, result);
      } else if (url.pathname === "/api/prediction" && request.method() === "DELETE") {
        records.delete(sport); result = { deleted: true };
      } else if (url.pathname === "/api/prediction" || url.pathname.endsWith("/bracket")) {
        result = record || { message: "No prediction" }; status = record ? 200 : 404;
        if (url.pathname.endsWith("/bracket")) {
          assert.equal(request.headers().authorization, undefined);
          if (record) result = { ...record, pickResults: {
            [sport === "nba" ? "West" : "AFC"]: { "div-1": true, "div-2": false },
          } };
        }
      } else if (url.pathname === "/api/leaderboard") {
        assert.equal(request.headers().authorization, undefined);
        result = { season: sport === "nba" ? 2027 : 2026, entries: record ? [{ leaderboardName: "JakeH", superBowl: record.picks.superBowl,
          scores: { classic: { ...record.score, projected: 217.34, ceiling: 258 }, vegas: { ...record.vegasScore, projected: 230.21, ceiling: 281 } } }] : [],
          forecast: { lines: 8, markets: 3, count: 10000, updatedAt: "2026-12-20T12:00:00Z" } };
      }
      await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(result) });
    });
    const page = await context.newPage();
    page.on("pageerror", error => errors.push(error.message));
    return { context, page };
  }
  try {
    const { context, page } = await boot(true);
    for (const name of ["index", "nba", "groups", "leaderboard", "scoring", "privacy"]) {
      await page.goto(`${origin}/${name}.html`, { waitUntil: "networkidle" });
      if (name === "nba") {
        assert.equal(await page.locator(".sport-selector [aria-pressed=true]").textContent(), "NBA");
        assert.equal(await page.locator("#home-action").getAttribute("href"), "/picks.html?sport=nba");
      }
      await page.screenshot({ path: path.join(output, `site-${name}.png`) });
      await page.setViewportSize({ width: 390, height: 844 });
      await page.emulateMedia({ colorScheme: "dark" });
      assert.equal(await page.locator(".primary-nav a:visible").count(), 4);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, name);
      await page.screenshot({ path: path.join(output, `site-${name}-mobile.png`), animations: "disabled" });
      if (name === "groups") {
        assert.equal(await page.locator(".group-add summary").isVisible(), false);
        await page.locator("#first-create-group").click();
        await page.locator("#cancel-group").click();
        await page.locator("#first-join-group").click();
        await page.locator("#cancel-group").click();
      }
      await page.emulateMedia({ colorScheme: "light" });
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.locator("#header-account").click();
      await page.locator("#close-account-dialog").click();
      assert.deepEqual(errors, [], `${name} page loads without runtime errors`);
    }
    await page.goto(`${origin}/scoring.html`, { waitUntil: "networkidle" });
    await page.evaluate(() => openPrediction());
    await page.waitForURL("**/picks.html");
    await page.goto(`${origin}/index.html`, { waitUntil: "networkidle" });
    await page.locator("#home-create-group").click();
    await page.locator("#group-name").fill("Browser Crew");
    await page.locator("#group-password").fill("fixture-password");
    await page.locator("#submit-group").click();
    await page.locator("#group-invite-link").waitFor({ state: "visible" });
    await page.waitForFunction(() => document.querySelector("#group-invite-link").value.includes("invite="));
    assert.match(await page.locator("#group-invite-link").inputValue(), /invite=/);
    await page.locator("#close-group-invite").click();
    const guest = await boot(false);
    await guest.page.goto(`${origin}/picks.html`, { waitUntil: "networkidle" });
    assert.equal(await guest.page.locator(".seed-row").count(), 0);
    await guest.page.locator("#pick-progress").click();
    assert.ok(await guest.page.locator(".division-combobox").first().evaluate(node => node === document.activeElement));
    await guest.page.locator(".division-combobox").first().click();
    await guest.page.getByRole("option").first().click();
    const division = await guest.page.evaluate(() => state.divisionWinners.AFC.North);
    assert.ok(division);
    assert.equal(await guest.page.locator("#draft-status").textContent(), "Draft saved");
    for (const i of [1, 2, 3]) {
      await guest.page.locator("#afc-seeds .division-combobox").nth(i).click();
      await guest.page.getByRole("option").first().click();
    }
    const ranks = guest.page.locator("#afc-seeds .seed-combobox");
    for (const i of [3, 0, 2]) {
      await ranks.nth(i).click();
      const choices = guest.page.getByRole("option");
      const remaining = await guest.page.evaluate(() =>
        Object.values(state.divisionWinners.AFC).filter(team => !state.seeds.AFC.includes(team)));
      assert.deepEqual((await choices.evaluateAll(nodes => nodes.map(n => n.dataset.team))).sort(), remaining.sort());
      await choices.first().click();
    }
    assert.equal(await guest.page.evaluate(() => state.seeds.AFC.filter(Boolean).length), 3);
    await guest.page.getByRole("button", { name: /Pick .* for AFC seed 2/ }).click();
    assert.equal(await guest.page.evaluate(() => state.seeds.AFC.filter(Boolean).length), 4);
    await guest.page.locator("#undo-pick").click();
    assert.equal(await guest.page.evaluate(() => state.seeds.AFC.filter(Boolean).length), 3);
    await guest.page.locator("#undo-pick").click();
    assert.deepEqual(await guest.page.evaluate(() => state.seeds.AFC.map(Boolean)), [true,false,false,true,false,false,false]);
    await guest.page.reload({ waitUntil: "networkidle" });
    assert.equal(await guest.page.evaluate(() => state.divisionWinners.AFC.North), "");
    await guest.page.locator("#resume-draft").click();
    assert.equal(await guest.page.evaluate(() => state.divisionWinners.AFC.North), division);
    await guest.page.goto(`${origin}/index.html`, { waitUntil: "networkidle" });
    assert.equal(await guest.page.locator("#home-action").textContent(), "Resume draft");
    await guest.page.locator("#home-action").click();
    await guest.page.locator(".division-combobox .select-team-logo").first().waitFor();
    assert.equal(await guest.page.evaluate(() => state.divisionWinners.AFC.North), division);
    await guest.page.reload({ waitUntil: "networkidle" });
    await guest.page.locator("#discard-draft").click();
    await guest.page.reload({ waitUntil: "networkidle" });
    assert.equal(await guest.page.locator("#resume-draft").isVisible(), false);
    await guest.context.close();

    // Complete both sports without the dev randomizer or any saved data.
    for (const sport of ["nfl", "nba"]) {
      const player = await boot(false, false, { viewport: { width: 320, height: 780 }, reducedMotion: "reduce" });
      const editor = player.page;
      await editor.goto(`${origin}/picks.html?sport=${sport}`, { waitUntil: "networkidle" });
      assert.equal(await editor.locator("#step-games").isDisabled(), true);
      assert.equal(await editor.locator("#pick-progress").textContent(), sport === "nba" ? "0 of 16 teams" : "0 of 14 teams");
      await editor.screenshot({ path: path.join(output, `site-start-${sport}.png`) });
      for (const side of ["afc", "nfc"]) {
        const container = editor.locator(`#${side}-seeds`);
        const choose = async selector => {
          await container.locator(selector).click();
          await editor.getByRole("option").first().click();
        };
        if (sport === "nfl") {
          for (const division of ["North", "South", "East", "West"]) await choose(`[data-division="${division}"]`);
        }
        for (let seed = 0; seed < (sport === "nba" ? 8 : 7); seed++) {
          if (sport === "nfl" && seed === 3) {
            await container.locator(".seed-confirm button").click();
            continue;
          }
          await choose(`[data-seed-index="${seed}"]`);
        }
      }
      await editor.locator("#build-bracket").click();
      assert.equal(await editor.locator("#field-step").isVisible(), false);
      assert.equal(await editor.locator("#step-games").getAttribute("aria-current"), "step");
      await editor.locator("#pick-progress").click();
      assert.ok(await editor.evaluate(() => document.activeElement.matches(".team-pick")));
      for (const bracket of ["#afc-bracket", "#nfc-bracket", "#super-bowl-game"]) {
        const matchups = editor.locator(bracket + " .game-card");
        for (const game of await matchups.all()) await game.locator(".team-pick").first().click();
      }
      await editor.locator("#step-review").click();
      await editor.screenshot({ path: path.join(output, `site-review-${sport}.png`) });
      assert.ok(await editor.locator("#save-prediction").isVisible());
      assert.equal(await editor.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await editor.locator("#edit-seeds").click();
      assert.equal(await editor.locator("#field-step").isVisible(), true);
      await editor.locator("#step-games").click();
      assert.ok(await editor.evaluate(() => allGamesPicked()));
      await player.context.close();
    }
    for (const sport of ["nfl", "nba"]) {
      await page.goto(`${origin}/picks.html${sport === "nba" ? "?sport=nba" : ""}`, { waitUntil: "networkidle" });
      await page.screenshot({ path: path.join(output, `site-${sport}-picks.png`) });
      await page.locator("#randomize-bracket").click();
      await page.locator("#step-field").click();
      assert.equal(await page.locator(".seed-option").count(), 0, "closed menus start empty");
      const firstSeed = page.locator("#afc-seeds .seed-combobox").first();
      const picker = page.locator("#afc-seeds .seed-combobox").nth(sport === "nba" ? 0 : 4);
      await picker.click();
      assert.equal(await page.locator(".seed-option").count(), sport === "nba" ? 7 : 9);
      await picker.press("Escape");
      assert.equal(await page.evaluate(() => allGamesPicked()), true);
      assert.equal(await page.evaluate(() => validateSeeding()), "");
      await checkSeedDragging(page, sport);
      const original = await page.evaluate(() => ({
        seeds: state.seeds[CONFERENCES[0]], otherPicks: state.picks[CONFERENCES[1]], picks: state.picks,
      }));
      await page.setViewportSize({ width: 390, height: 844 });
      await firstSeed.scrollIntoViewIfNeeded();
      if (sport === "nba") {
        await firstSeed.press("Alt+ArrowDown");
      } else {
        await firstSeed.click();
        assert.equal(await page.locator(".seed-listbox:visible").count(), 0);
        await page.locator("#afc-seeds .seed-combobox").nth(1).click();
      }
      assert.match(await page.locator("#undo-pick").getAttribute("title"), /^Undo .* and .* swap$/);
      assert.ok(await page.locator("#undo-pick").evaluate(node => {
        const rect = node.getBoundingClientRect();
        return node.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2));
      }), "Undo stays reachable when scrolled to the seeds");
      assert.deepEqual(await page.evaluate(() => state.seeds[CONFERENCES[0]]),
        [original.seeds[1], original.seeds[0], ...original.seeds.slice(2)]);
      assert.deepEqual(await page.evaluate(() => state.picks[CONFERENCES[1]]), original.otherPicks);
      assert.equal(await page.evaluate(() => validateSeeding()), "");
      await firstSeed.press("Alt+ArrowDown");
      assert.deepEqual(await page.evaluate(() => state.seeds[CONFERENCES[0]]), original.seeds);
      await page.keyboard.press("Control+z");
      assert.equal(await page.evaluate(() => state.seeds[CONFERENCES[0]][0]), original.seeds[1]);
      await page.locator("#undo-pick").click();
      assert.deepEqual(await page.evaluate(() => state.picks), original.picks);
      assert.equal(await page.locator("#draft-status").textContent(), "Draft saved");
      const draft = await page.evaluate(() => editablePrediction());
      await page.reload({ waitUntil: "networkidle" });
      assert.equal(await page.locator(".seed-row.has-team").count(), 0);
      await page.locator("#resume-draft").click();
      assert.deepEqual(await page.evaluate(() => editablePrediction()), draft);
      assert.equal(records.has(sport), false, "drafts never modify submitted picks");
      assert.equal(await page.locator("#field-step").isVisible(), false);
      await page.locator("#step-field").click();
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.locator("#randomize-bracket").click();
      await page.locator("#step-review").click();
      assert.equal(await page.locator("#step-review").getAttribute("aria-current"), "step");
      assert.equal(await page.locator("#saved-section, .saved-card").count(), 0);
      assert.equal(await page.locator("#save-state").textContent(), "Not saved yet");
      assert.equal(await page.locator("#share-bracket").isDisabled(), true);
      assert.equal(await page.locator("#save-prediction").textContent(), "Save bracket");
      await page.locator("#save-prediction").click();
      await page.waitForFunction(() => document.querySelector("#share-bracket").disabled === false);
      assert.equal(await page.locator("#toast").textContent(), "Prediction saved");
      assert.equal(await page.locator("#save-prediction").isDisabled(), true);
      const firstSaved = records.get(sport).savedAt;
      assert.equal(await page.locator("#save-state time").getAttribute("datetime"), new Date(firstSaved).toISOString());
      const originalChampion = records.get(sport).picks.superBowl;
      const conferenceCard = await page.locator("#afc-bracket .game-card").first().elementHandle();
      await page.locator("#super-bowl-game .team-pick:not(.selected)").click();
      assert.ok(await conferenceCard.evaluate(node => node.isConnected), "a final pick reuses both conferences");
      assert.equal(await page.locator("#save-state").textContent(), "Unsaved changes");
      assert.equal(await page.locator("#share-bracket").isDisabled(), true);
      assert.equal(await page.locator("#bracket-share-help").textContent(), "Save changes before sharing");
      assert.equal(await page.locator("#save-prediction").textContent(), "Save changes");
      await page.locator(".final-actions").screenshot({ path: path.join(output, `social-bracket-${sport}-dirty-desktop.png`) });
      await page.evaluate(champion => handleGamePick("", "super-bowl", champion, true), originalChampion);
      assert.equal(await page.locator("#share-bracket").isEnabled(), true, "reverting a draft restores the saved state");
      await page.locator("#super-bowl-game .team-pick:not(.selected)").click();
      await page.locator("#save-prediction").click();
      await page.waitForFunction(() => document.querySelector("#share-bracket").disabled === false);
      assert.ok(records.get(sport).savedAt > firstSaved);
      assert.equal(await page.locator("#save-state time").getAttribute("datetime"), new Date(records.get(sport).savedAt).toISOString());
      const shareBracket = page.getByRole("button", { name: "Share bracket", exact: true });
      await shareBracket.waitFor();
      assert.equal(await shareBracket.locator("span").textContent(), "Share bracket");
      assert.equal(await shareBracket.getAttribute("aria-label"), "Share bracket");
      assert.equal(await shareBracket.locator('svg[aria-hidden="true"] circle').count(), 3);
      await page.waitForFunction(() => !document.querySelector("#toast").classList.contains("show"));
      await page.locator("#bracket-section").screenshot({ path: path.join(output, `social-bracket-${sport}-bracket-desktop.png`) });
      await page.locator(".bracket-heading").screenshot({ path: path.join(output, `social-bracket-${sport}-heading-desktop.png`) });
      await page.locator(".final-actions").screenshot({ path: path.join(output, `social-bracket-${sport}-actions-desktop.png`) });
      await shareBracket.focus();
      await shareBracket.press("Enter");
      await page.locator("[data-share-download]:not([disabled])").waitFor();
      assert.equal(await page.locator('.prediction-share-dialog [role="status"]').textContent(), "");
      assert.equal(await page.locator('.prediction-share-dialog [role="status"]').evaluate(node => node.getBoundingClientRect().height), 0);
      assert.doesNotMatch(await page.locator(".prediction-share-dialog").textContent(), /Your full saved bracket|Private group details are excluded|Ready to share your bracket image/);
      assert.equal(await page.evaluate(() => window.shareCalls), 0, "expired activation waits for a fresh click");
      await page.locator('.share-themes [data-theme="light"]').click();
      await page.locator("[data-share-download]:enabled").waitFor();
      const paths = await page.locator(".prediction-share-preview img").evaluate(node => node.bracketPaths);
      assert.equal(paths.length, 14, "every advancement has a connector");
      const centers = new Set([224, 312, 400, 488, 268, 444, 356]);
      for (const points of paths) {
        assert.equal(points.length, 4);
        for (const [, y] of points) assert.ok(centers.has(y), "connector meets the matchup center");
        assert.equal(points[1][0], points[2][0], "connector bend is vertical");
      }
      if (sport === "nba") {
        const firstRound = paths.filter(points => points[0][0] === 176 && points[3][0] === 196)
          .map(points => [points[0][1], points[3][1]]).sort((a, b) => a[0] - b[0]);
        assert.deepEqual(firstRound, [[224, 268], [312, 268], [400, 444], [488, 444]]);
      }
      assert.deepEqual(await page.locator(".prediction-share-preview img").evaluate(node => [node.naturalWidth, node.naturalHeight]), [2400, 1260]);
      const bracketLabel = await page.locator(".prediction-share-preview img").getAttribute("alt");
      assert.match(bracketLabel, /Full playoff bracket/);
      for (const conference of Object.keys(records.get(sport).seeds)) {
        for (const team of records.get(sport).seeds[conference]) assert.ok(bracketLabel.includes(team));
        for (const pick of Object.values(records.get(sport).picks[conference])) assert.ok(bracketLabel.includes(`pick ${pick}`));
      }
      const drawn = await page.locator(".prediction-share-preview img").evaluate(node => node.bracketText);
      const allTeams = Object.values(records.get(sport).seeds).flat();
      for (const team of allTeams) {
        const nickname = team.endsWith("Trail Blazers") ? "Trail Blazers" : team.split(" ").at(-1);
        assert.ok(drawn.includes(nickname), `export draws ${team}`);
      }
      assert.ok(!drawn.includes("Selected winners"));
      assert.ok(!drawn.includes("Fixed playoff bracket"));
      assert.ok(!drawn.some(text => text.includes("?player=") || text.includes("View my bracket")));
      const logos = await page.locator(".prediction-share-preview img").evaluate(node => node.bracketLogos.filter(logo => logo.src.includes("teamlogos")));
      assert.ok(logos.length >= 29, `${sport} export draws logos through every round`);
      assert.ok(logos.some(logo => logo.x > 575 && logo.x < 625 && logo.y > 430), "champion logo is centered");
      const labels = await page.locator(".prediction-share-preview img").evaluate(node => node.bracketLabels);
      assert.ok(labels.some(label => label.color === "#fffefa"), "selected winners use light text on navy");
      assert.ok(labels.some(label => label.color === "#566479"), "non-advanced teams use quieter text");
      assert.equal(drawn.filter(text => text === "First-round bye").length, sport === "nfl" ? 2 : 0);
      await page.screenshot({ path: path.join(output, `social-share-${sport}-desktop.png`), fullPage: true });
      await page.screenshot({ path: path.join(output, `social-share-${sport}-desktop-viewport.png`) });
      await page.locator(".prediction-share-preview img").screenshot({ path: path.join(output, `social-share-${sport}-card.png`) });
      await page.locator('.share-themes [data-theme="dark"]').click();
      await page.locator("[data-share-download]:enabled").waitFor();
      await page.locator(".prediction-share-preview img").screenshot({ path: path.join(output, `social-share-${sport}-dark.png`) });
      assert.ok(await page.locator(".prediction-share-preview img").evaluate(node =>
        node.bracketLabels.some(label => label.color === "#ffbf42")));
      const downloading = page.waitForEvent("download");
      await page.locator("[data-share-download]").click();
      const download = await downloading;
      await download.saveAs(path.join(output, `social-share-${sport}-download.png`));
      const bytes = fs.readFileSync(path.join(output, `social-share-${sport}-download.png`));
      assert.deepEqual(Array.from(bytes.subarray(0, 8)), [137, 80, 78, 71, 13, 10, 26, 10]);
      assert.equal(bytes.readUInt32BE(16), 2400); assert.equal(bytes.readUInt32BE(20), 1260);
      assert.ok(bytes.length < 1024 * 1024, "the full bracket PNG stays below 1 MB");
      assert.match(download.suggestedFilename(), /^predict-playoffs-(nfl-2026|nba-2026-27)-bracket\.png$/);
      assert.equal(await page.locator(".prediction-share-preview img").evaluate(async image => {
        const bitmap = await createImageBitmap(image);
        const surface = document.createElement("canvas"); surface.width = bitmap.width; surface.height = bitmap.height;
        const ctx = surface.getContext("2d"); ctx.drawImage(bitmap, 0, 0);
        const pixels = ctx.getImageData(0, 0, bitmap.width, bitmap.height).data;
        for (let index = 3; index < pixels.length; index += 4) if (pixels[index] !== 255) return false;
        return true;
      }), true, "export has an opaque background throughout");
      assert.equal(await page.locator(".prediction-share-dialog input, .prediction-share-dialog a, [data-share-copy]").count(), 0);
      assert.doesNotMatch(await page.locator(".prediction-share-dialog").textContent(), /share link|public bracket link|copy.*link|copy.*url|view online/i);
      await page.locator("[data-share-native]").click();
      await page.waitForFunction(() => window.sharedPayload);
      assert.equal(await page.evaluate(() => sharedPayload.files[0].type), "image/png");
      assert.deepEqual(await page.evaluate(() => sharedPayload.keys.sort()), ["files", "title"]);
      assert.equal(await page.evaluate(() => sharedPayload.title), "My playoff bracket");
      assert.deepEqual(await page.evaluate(() => sharedPayload.signature), [137, 80, 78, 71, 13, 10, 26, 10]);
      assert.match(await page.evaluate(() => sharedPayload.files[0].name), /^predict-playoffs-(nfl-2026|nba-2026-27)-bracket\.png$/);
      const nativeEvents = events.filter(event => event.event === "share_native_used").length;
      await page.evaluate(() => { window.cancelShare = true; });
      await page.locator("[data-share-native]").click();
      assert.equal(events.filter(event => event.event === "share_native_used").length, nativeEvents);
      assert.equal(await page.locator('.prediction-share-dialog [role="status"]').textContent(), "", "cancellation is quiet");
      await page.evaluate(() => { window.cancelShare = false; window.failShare = true; });
      await page.locator("[data-share-native]").click();
      assert.match(await page.locator('.prediction-share-dialog [role="status"]').textContent(), /download the bracket image/i);
      assert.equal(await page.locator("[data-share-download]").isEnabled(), true);
      await page.evaluate(() => { window.failShare = false; window.failDownload = true; });
      await page.locator("[data-share-download]").click();
      assert.match(await page.locator('.prediction-share-dialog [role="status"]').textContent(), /Download could not start/);
      assert.equal(await page.locator(".prediction-share-preview img").isVisible(), true);
      assert.equal(await page.locator("[data-share-download]").isEnabled(), true);
      await page.evaluate(() => { window.failDownload = false; });
      await page.setViewportSize({ width: 390, height: 844 });
      await page.screenshot({ path: path.join(output, `social-share-${sport}-mobile.png`), fullPage: true });
      await page.screenshot({ path: path.join(output, `social-share-${sport}-mobile-viewport.png`) });
      assert.equal(await page.locator(".prediction-share-dialog").evaluate(node => node.scrollWidth <= node.clientWidth), true);
      await page.getByRole("button", { name: "Close sharing" }).click();
      await page.waitForFunction(() => !document.querySelector("#toast").classList.contains("show"));
      await page.locator(".bracket-heading").screenshot({ path: path.join(output, `social-bracket-${sport}-heading-mobile.png`) });
      await page.locator(".final-actions").screenshot({ path: path.join(output, `social-bracket-${sport}-actions-mobile.png`) });
      await shareBracket.scrollIntoViewIfNeeded();
      await page.screenshot({ path: path.join(output, `social-bracket-${sport}-page-end-mobile.png`) });
      for (const width of [320, 768]) {
        await page.setViewportSize({ width, height: 900 });
        assert.equal(await page.locator(".final-actions").evaluate(node => node.scrollWidth <= node.clientWidth), true);
        assert.equal(await shareBracket.locator("span").isVisible(), true);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
      }
      await page.setViewportSize({ width: 390, height: 844 });
      assert.equal(await page.locator(".final-actions").evaluate(node => node.scrollWidth <= node.clientWidth), true);
      assert.deepEqual(await page.locator(".final-actions button").allTextContents(), ["Share bracket", "Save changes"]);
      await page.evaluate(() => { window.disableImageSharing = true; });
      await shareBracket.click();
      await page.locator("[data-share-download]:not([disabled])").waitFor();
      assert.equal(await page.locator("[data-share-native]").isVisible(), false);
      assert.equal(await page.locator('.prediction-share-dialog [role="status"]').textContent(), "");
      assert.doesNotMatch(await page.locator(".prediction-share-dialog").textContent(), /share link|public bracket link|copy.*link|copy.*url/i);
      const unsupportedDownloading = page.waitForEvent("download");
      await page.locator("[data-share-download]").click();
      await (await unsupportedDownloading).saveAs(path.join(output, `social-share-${sport}-unsupported-download.png`));
      await page.screenshot({ path: path.join(output, `social-share-${sport}-download-only-mobile.png`) });
      await page.getByRole("button", { name: "Close sharing" }).click();
      await page.evaluate(() => { window.disableImageSharing = false; });
      await page.setViewportSize({ width: 1440, height: 1000 });
      // Reload the saved record, then exercise locked/read-only behavior.
      await page.reload({ waitUntil: "networkidle" });
      if (sport === "nfl") {
        assert.equal(await page.locator(".seed-row.has-team").count(), 0, "dev NFL always starts blank");
        await page.locator("#load-saved-bracket").click();
      }
      assert.equal(await page.evaluate(() => allGamesPicked()), true);
      const persistedTime = records.get(sport).savedAt;
      assert.equal(await page.locator("#save-state time").getAttribute("datetime"), new Date(persistedTime).toISOString(), "reload keeps the saved timestamp");
      await page.locator("#super-bowl-game .team-pick:not(.selected)").click();
      const changedChampion = await page.evaluate(() => state.picks.superBowl);
      await page.reload({ waitUntil: "networkidle" });
      await page.locator("#editor-recovery").screenshot({ path: path.join(output, `recover-${sport}.png`) });
      await page.locator("#resume-draft").click();
      assert.equal(await page.evaluate(() => state.picks.superBowl), changedChampion);
      assert.equal(await page.locator("#share-bracket").isDisabled(), true);
      await page.locator("#editor-tools").screenshot({ path: path.join(output, `undo-${sport}.png`) });
      await page.evaluate(() => setPredictionEditingLocked(true));
      assert.equal(await page.locator("#undo-pick").isVisible(), false);
      assert.equal(await page.locator("#save-state time").getAttribute("datetime"), new Date(persistedTime).toISOString());
      assert.equal(await page.evaluate(() => state.picks.superBowl), records.get(sport).picks.superBowl, "locking restores the persisted bracket");
      assert.equal(await page.locator(".team-pick:enabled").count(), 0);
      assert.equal(await page.locator(".seed-drag-handle").count(), 0);
      await page.locator(".final-actions").screenshot({ path: path.join(output, `social-bracket-${sport}-locked-desktop.png`) });
      assert.equal(await page.locator("#save-prediction").isDisabled(), true);
      assert.equal(await shareBracket.isEnabled(), true);
      // Missing/CORS-blocked logos must still yield a downloadable, origin-clean PNG.
      await context.route("https://a.espncdn.com/**", route => sport === "nfl" ? route.abort() : route.fulfill({
        status: 200, contentType: "image/png",
        headers: { "access-control-allow-origin": "https://not-permitted.example" },
        body: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRZkAAAAASUVORK5CYII=", "base64"),
      }));
      await shareBracket.click();
      await page.locator("[data-share-download]:not([disabled])").waitFor();
      assert.equal(await page.locator(".prediction-share-preview img").evaluate(node => (node.bracketLogos || []).filter(logo => logo.src.includes("teamlogos")).length), 0);
      assert.match(await page.locator(".prediction-share-preview img").getAttribute("alt"), /Full playoff bracket/);
      const fallbackDownloading = page.waitForEvent("download");
      await page.locator("[data-share-download]").click();
      await (await fallbackDownloading).saveAs(path.join(output, `social-share-${sport}-fallback-download.png`));
      await page.getByRole("button", { name: "Close sharing" }).click();
      await context.unroute("https://a.espncdn.com/**");
      await page.evaluate(() => { window.failImageEncode = true; });
      await shareBracket.click();
      await page.waitForFunction(() => document.querySelector('.prediction-share-dialog [role="status"]')?.textContent.includes("Could not generate"));
      assert.equal(await page.locator("[data-share-download]").isDisabled(), true);
      assert.equal(await page.locator("[data-share-native]").isVisible(), false);
      await page.getByRole("button", { name: "Close sharing" }).click();
      const callsBeforeAutoShare = await page.evaluate(() => window.shareCalls);
      await page.evaluate(() => { window.failImageEncode = false; window.nativeActivation = true; });
      await shareBracket.click();
      await page.locator("[data-share-native]:enabled").waitFor();
      assert.equal(await page.evaluate(() => window.shareCalls), callsBeforeAutoShare);
      assert.equal(await page.locator('.share-themes [aria-pressed=true]').textContent(), "Dark");
      await page.locator("[data-share-native]").click();
      await page.waitForFunction(count => window.shareCalls > count && window.sharedPayload, callsBeforeAutoShare);
      assert.equal(await page.evaluate(() => window.shareCalls), callsBeforeAutoShare + 1, "explicit gesture shares the chosen image once");
      await page.getByRole("button", { name: "Close sharing" }).click();
      await page.evaluate(() => { window.nativeActivation = false; });
    }
    await page.evaluate(() => setPredictionEditingLocked(false));
    await page.locator("#header-account").click();
    await page.locator("#delete-prediction").click();
    await page.locator("#cancel-delete-prediction").click();
    assert.ok(records.has("nba"));
    await page.locator("#delete-prediction").click();
    await page.locator("#account-settings-view").screenshot({ path: path.join(output, "social-bracket-account-delete-desktop.png") });
    await page.locator("#confirm-delete-prediction").click();
    await page.waitForFunction(() => state.savedPrediction === null && !state.predictionDeleting);
    assert.equal(records.has("nba"), false);
    assert.equal(records.has("nfl"), true, "deletion affects only the selected sport");
    assert.equal(await page.locator("#save-state").textContent(), "Not saved yet");
    await page.locator("#randomize-bracket").click();
    await page.locator("#save-prediction").click();
    await page.waitForFunction(() => document.querySelector("#share-bracket").disabled === false);
    await context.close();
    for (const signedIn of [false, true]) {
      const visitor = await boot(signedIn, false, {}, "Other Player");
      await visitor.page.goto(`${origin}/leaderboard.html?player=JakeH`, { waitUntil: "networkidle" });
      await visitor.page.locator("#public-bracket-content .public-final").waitFor();
      assert.equal(await visitor.page.evaluate(() => state.signedIn), signedIn);
      assert.equal(await visitor.page.locator("#public-bracket-content .saved-card-actions button").count(), 0);
      await visitor.context.close();
    }
    const returning = await boot(true, false, { viewport: { width: 390, height: 844 }, colorScheme: "dark" });
    const home = returning.page;
    await home.route("**/api/groups?*", route => route.fulfill({ json: { groups: [
      { groupId: "crew", groupName: "Sunday Crew", sports: ["nfl", "nba"] },
    ] } }));
    await home.route("**/api/groups/crew/leaderboard*", route => route.fulfill({ json: {
      groupName: "Sunday Crew", scoringOption: "classic", status: "Playoffs in progress",
      members: [{ displayName: "JakeH", hasPrediction: true, isCurrentUser: true, isCommissioner: true }],
      forecast: { lines: 0, markets: 0, count: 10000, updatedAt: "2026-12-20T12:00:00Z" },
      entries: [{ leaderboardName: "JakeH", hasPrediction: true, total: 172, regularSeason: 100, playoffs: 72, projected: 220, ceiling: 255, ceilingProvisional: true, winProbability: 100 }],
    } }));
    for (const sport of ["nfl", "nba"]) {
      const start = `${origin}/${sport === "nba" ? "nba" : "index"}.html`;
      await home.goto(start, { waitUntil: "networkidle" });
      assert.equal(await home.locator("#home-memberships span").textContent(), "#1 of 1");
      assert.equal(await home.locator("#home-action").textContent(), "View my bracket");
      assert.equal(await home.locator("#leaderboard-body tr:first-child > *").count(), 3);
      assert.equal(await home.locator("#home-rank").textContent(), "#1");
      assert.equal(await home.locator("#home-points").textContent(), "172");
      assert.equal(await home.locator("#home-projected").textContent(), "217.3");
      assert.equal(await home.locator(".home-hero .play-guide").isVisible(), false);
      await home.screenshot({ path: path.join(output, `site-returning-${sport}.png`) });
      await home.locator("#home-action").click();
      await home.locator("#champion-display:not(.empty)").waitFor();
      assert.equal(await home.evaluate(() => state.picks.superBowl), records.get(sport).picks.superBowl);
      await home.goto(start, { waitUntil: "networkidle" });
      await home.locator("#home-memberships a").click();
      await home.locator('button[data-sort-key="winProbability"]').click();
      assert.equal(await home.locator(".group-win").textContent(), "100%");
      assert.equal(await home.locator(".forecast-table thead th").count(), 6);
      assert.equal(await home.locator(".leaderboard-champion-heading").isVisible(), false);
      assert.equal(await home.locator(".forecast-help:visible").count(), 0);
      await home.getByRole("button", { name: "About group win probability" }).click();
      const winHelp = home.locator("#winProbability-help");
      assert.equal(await winHelp.isVisible(), true);
      assert.match(await winHelp.textContent(), /split credit for ties/);
      assert.match(await winHelp.textContent(), /preseason estimates only/);
      assert.equal(await home.locator('th[data-sort-key="winProbability"]').getAttribute("aria-sort"), "descending");
      await home.screenshot({ path: path.join(output, `standings-win-${sport}.png`) });
      await home.keyboard.press("Escape");
      assert.equal(await winHelp.isVisible(), false);
      await home.locator("#group-leaderboard-table-shell .score-detail-toggle").click();
      assert.match(await home.locator(".score-detail").textContent(), /Provisional ceiling 255/);
      await home.screenshot({ path: path.join(output, `site-group-${sport}.png`) });
      for (const width of [320, 768, 1280, 390]) {
        await home.setViewportSize({ width, height: 844 });
        assert.equal(await home.locator("#group-leaderboard-table-shell").evaluate(el => el.scrollWidth <= el.clientWidth), true,
          `group standings fit at ${width}px`);
      }
      await home.getByRole("button", { name: "About projected points" }).click();
      await home.locator("#projected-help a").click();
      await home.locator("#projections[open]").waitFor();
      await home.waitForFunction(() => {
        const top = document.getElementById("projections").getBoundingClientRect().top;
        return top >= 0 && top < window.innerHeight / 2;
      });
      assert.equal(await home.evaluate(() => SPORT), sport);
      assert.match(await home.locator("#projection-format").textContent(), sport === "nba" ? /Play-In/ : /Wild Card/);
      await home.screenshot({ path: path.join(output, `standings-guide-${sport}.png`) });
    }
    await returning.context.close();
    const owner = await boot(true, false);
    for (const sport of ["nfl", "nba"]) {
      await owner.page.goto(`${origin}/leaderboard.html?player=JakeH${sport === "nba" ? "&sport=nba" : ""}`, { waitUntil: "networkidle" });
      await owner.page.locator("#public-bracket-content .public-final").waitFor();
      const sides = sport === "nba" ? ["West", "East"] : ["AFC", "NFC"];
      const picks = records.get(sport).picks;
      const final = owner.page.locator(".public-final");
      assert.equal(await final.locator("h3").textContent(), sport === "nba" ? "NBA Finals" : "Super Bowl");
      assert.deepEqual(await final.locator(".team-name").evaluateAll(nodes => nodes.map(n => n.title)),
        sides.map(side => picks[side].conf));
      assert.equal(await final.locator(".selected .team-name").getAttribute("title"), picks.superBowl);
      assert.doesNotMatch(await owner.page.locator(".public-bracket-dialog").innerText(), /public bracket/i);
      assert.doesNotMatch(await owner.page.locator("#public-bracket-status").textContent(), /Saved/);
      assert.equal(await owner.page.locator('.public-team-pick .pick-check[data-result="correct"]').count(), 1);
      assert.equal(await owner.page.locator('.public-team-pick .pick-check[data-result="incorrect"]').textContent(), "×");
      const names = owner.page.locator(".public-team-pick .team-name");
      assert.ok(await names.count() > 0);
      for (const width of [1081, 1440, 1152, 320, 390]) {
        await owner.page.setViewportSize({ width, height: 1000 });
        const dialog = owner.page.locator(".public-bracket-dialog");
        assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth));
        const [left, right] = sides.map(side => owner.page.locator(`#public-${side}`));
        assert.equal(await dialog.locator(".public-champion").isVisible(), width > 1150);
        const center = await final.boundingBox();
        if (width > 1150) {
          assert.ok((await left.boundingBox()).x < center.x && center.x < (await right.boundingBox()).x);
        } else {
          for (const [i, panel] of [left, right].entries()) {
            await owner.page.locator(".public-conference-controls button").nth(i).click();
            assert.ok(await panel.isVisible() && center.y < (await panel.boundingBox()).y);
            assert.equal(await final.locator(".team-name:visible").count(), 2);
          }
        }
        assert.ok(await names.evaluateAll(nodes => nodes.every(node =>
          node.textContent === (node.title.endsWith("Trail Blazers") ? "Trail Blazers" : node.title.split(" ").at(-1))
          && node.scrollWidth <= node.clientWidth)));
      }
      await owner.page.setViewportSize({ width: 1440, height: 1000 });
      await owner.page.locator("#public-bracket-content").screenshot({ path: path.join(output, `public-${sport}.png`) });
      await owner.page.getByRole("button", { name: "Share my results", exact: true }).click();
      await owner.page.locator("[data-share-download]:not([disabled])").waitFor();
      assert.equal(await owner.page.locator("[data-share-native]").isVisible(), false);
      assert.equal(await owner.page.locator(".prediction-share-dialog input, .prediction-share-dialog a, [data-share-copy]").count(), 0);
      const downloading = owner.page.waitForEvent("download");
      await owner.page.locator("[data-share-download]").click();
      await (await downloading).saveAs(path.join(output, `social-share-${sport}-results-download.png`));
      await owner.page.getByRole("button", { name: "Close sharing" }).click();
      await owner.page.locator("#close-public-bracket").click();
      assert.equal(await owner.page.locator(".leaderboard-row.is-me").count(), 1);
      await owner.page.locator('button[data-sort-key="projected"]').click();
      assert.equal(await owner.page.locator(".projected-score").textContent(), "217.3");
      assert.equal(await owner.page.locator(".forecast-table thead th").count(), 5);
      assert.equal(await owner.page.locator('button[data-sort-key="total"]').textContent(), "Points");
      assert.equal(await owner.page.locator(".group-win").count(), 0);
      const helpButton = owner.page.getByRole("button", { name: "About projected points" });
      await helpButton.press("Enter");
      assert.equal(await owner.page.locator("#projected-help").isVisible(), true);
      assert.match(await owner.page.locator("#projected-help").textContent(), /Updated .*ESPN odds/);
      assert.equal(await owner.page.locator('th[data-sort-key="projected"]').getAttribute("aria-sort"), "descending");
      await owner.page.screenshot({ path: path.join(output, `standings-info-${sport}.png`) });
      await owner.page.keyboard.press("Escape");
      await owner.page.locator(".score-detail-toggle").click();
      assert.match(await owner.page.locator(".score-detail").textContent(), /Ceiling 258/);
      assert.match(await owner.page.locator(".score-detail").textContent(), /Field .*100.*Playoffs 72/);
      await owner.page.locator("#upset-leaderboard-mode").click();
      await owner.page.locator("#leaderboard-table-shell").screenshot({ path: path.join(output, `standings-public-${sport}.png`) });
      assert.equal(await owner.page.locator(".projected-score").textContent(), "230.2");
      await owner.page.locator(".leaderboard-player-button").click();
      await owner.page.getByRole("button", { name: "Share my results", exact: true }).click();
      await owner.page.locator("[data-share-download]:not([disabled])").waitFor();
      assert.match(await owner.page.locator(".prediction-share-preview img").getAttribute("alt"), /181.25 points, Upset Edge/);
    }
    assert.deepEqual(errors, []);
    for (const event of events) assert.doesNotMatch(JSON.stringify(event), /JakeH|PRIVATE|fixture|password|invite/);
    for (const name of ["share_card_opened", "share_image_generated", "share_native_used", "share_image_downloaded"]) assert.ok(events.some(event => event.event === name));
    assert.ok(!events.some(event => event.event === "share_link_copied"));
    await owner.context.close();
    // Chromium simulations validate our capability branches and mobile copy.
    // These cannot validate Safari/Android OS sheets or installed social apps.
    const profiles = [
      { name: "iphone-safari", native: true, device: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true,
        userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1" } },
      { name: "android-chrome", native: true, device: { viewport: { width: 393, height: 851 }, isMobile: true, hasTouch: true,
        userAgent: "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130.0.0.0 Mobile Safari/537.36" } },
      { name: "desktop-chrome-no-files", native: true, noFiles: true },
      { name: "desktop-edge-no-share", native: false },
      { name: "desktop-safari", native: true, device: {
        userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15" } },
      { name: "share-without-canShare", native: true, noCanShare: true },
      { name: "unavailable-fonts", native: false, noFonts: true },
    ];
    for (const profile of profiles) {
      const target = await boot(true, profile.native, profile.device);
      await target.page.goto(`${origin}/leaderboard.html?player=JakeH`, { waitUntil: "networkidle" });
      await target.page.locator("#public-bracket-content .public-final").waitFor();
      await target.page.evaluate(({ noFiles, noCanShare, noFonts }) => {
        window.disableImageSharing = Boolean(noFiles);
        if (noCanShare) navigator.canShare = undefined;
        if (noFonts) document.fonts.load = () => Promise.reject(new Error("Fonts unavailable"));
      }, profile);
      await target.page.getByRole("button", { name: "Share bracket", exact: true }).click();
      await target.page.locator("[data-share-download]:not([disabled])").waitFor();
      const supportsFiles = profile.native && !profile.noFiles && !profile.noCanShare;
      assert.equal(await target.page.locator("[data-share-native]").isVisible(), supportsFiles);
      assert.equal(await target.page.locator(".prediction-share-help").isVisible(), profile.name === "iphone-safari");
      assert.equal(await target.page.locator(".prediction-share-preview img").isVisible(), true);
      await target.page.screenshot({ path: path.join(output, `social-compat-${profile.name}-ready.png`) });
      if (profile.name === "iphone-safari") {
        assert.match(await target.page.locator(".prediction-share-help").textContent(), /Downloads go to Files/);
        await target.page.evaluate(() => { window.holdShare = true; });
        await target.page.locator("[data-share-native]").click();
        assert.equal(await target.page.locator("[data-share-native]").isDisabled(), true);
        assert.equal(await target.page.locator("[data-share-download]").isEnabled(), true);
        await target.page.locator("[data-share-native]").evaluate(button => button.dispatchEvent(new Event("click")));
        assert.equal(await target.page.evaluate(() => window.shareCalls), 1, "a pending sheet cannot be opened twice");
        await target.page.evaluate(() => { window.holdShare = false; window.finishShare(); });
        await target.page.waitForFunction(() => window.sharedPayload);
      } else if (supportsFiles) {
        await target.page.locator("[data-share-native]").click();
        await target.page.waitForFunction(() => window.sharedPayload);
      }
      if (supportsFiles) {
        assert.equal(await target.page.evaluate(() => window.sharedPayload.files[0].type), "image/png");
        assert.deepEqual(await target.page.evaluate(() => window.sharedPayload.keys.sort()), ["files", "title"]);
      }
      await target.page.screenshot({ path: path.join(output, `social-compat-${profile.name}.png`) });
      const downloading = target.page.waitForEvent("download");
      await target.page.getByRole("button", { name: "Download bracket image", exact: true }).click();
      const download = await downloading;
      assert.equal(download.suggestedFilename(), "predict-playoffs-nfl-2026-bracket.png");
      assert.doesNotMatch(await target.page.locator(".prediction-share-dialog").textContent(), /copy URL|share link|public bracket link/i);
      await target.page.getByRole("button", { name: "Close sharing" }).click();
      await target.context.close();
    }
    assert.deepEqual(errors, []);
    console.log("Browser checks passed: standings help, responsive scores, league-specific scoring guide, existing pages, persistence/lock/deletion, public scoring, NFL/NBA real opaque PNGs under 1 MB, safe filename/MIME/signature, prepared-file native sharing, explicit theme selection, cancellation/error/retry, pending-share guard, generation/download failures, fallback and privacy. Chromium mobile/desktop capability simulations passed; physical social-app handoff is not tested.");
  } finally {
    await browser.close();
    server.close();
  }
})().catch(error => { console.error(error); server.close(); process.exitCode = 1; });
