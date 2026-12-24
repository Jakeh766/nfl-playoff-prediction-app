// Full bracket export using the site's typography, colors, and trophy asset.
import { MAX_SHARE_IMAGE_BYTES } from "./share-model.js";

async function waitForShareAsset(promise, timeoutMs = 4000) {
  let timer;
  try {
    await Promise.race([Promise.resolve(promise).catch(() => {}),
      new Promise(resolve => { timer = setTimeout(resolve, timeoutMs); })]);
  } finally { clearTimeout(timer); }
}

// Only the existing public ESPN logo paths are eligible for export.
export async function loadShareLogos(model, logoUrl, { timeoutMs = 4000 } = {}) {
  const logos = new Map();
  if (typeof logoUrl !== "function") return logos;
  const names = new Set(model.conferences.flatMap(c => c.seeds.filter(Boolean).map(t => t.name)));
  const allowed = new RegExp(`^https://a\\.espncdn\\.com/i/teamlogos/${model.sport.toLowerCase()}/500/[a-z0-9]{2,4}\\.png$`);
  await Promise.all([...names].map(async name => {
    let url;
    try { url = logoUrl(name); } catch (_error) { return; }
    if (typeof url !== "string" || !allowed.test(url)) return;
    const logo = new Image();
    // Anonymous CORS prevents external images from tainting the PNG canvas.
    logo.crossOrigin = "anonymous";
    logo.referrerPolicy = "no-referrer";
    const loaded = await new Promise(resolve => {
      const finish = value => {
        clearTimeout(timer);
        logo.onload = logo.onerror = null;
        resolve(value);
      };
      const timer = setTimeout(() => { finish(false); logo.src = ""; }, timeoutMs);
      logo.onload = () => finish(Boolean(logo.naturalWidth && logo.naturalHeight));
      logo.onerror = () => finish(false);
      logo.src = url;
    });
    if (loaded) logos.set(name, logo);
  }));
  return logos;
}

export function shareTeamName(name) {
  if (!name) return "TBD";
  return name.endsWith("Trail Blazers") ? "Trail Blazers" : name.split(" ").at(-1);
}

// Matchup centers keep the bracket geometry stable when a different team wins.
export function shareConnectorPoints(source, target, side) {
  const fromX = side === 0 ? source.x + source.width : source.x;
  const toX = side === 0 ? target.x : target.x + target.width;
  const fromY = source.y + source.height / 2;
  const toY = target.y + target.height / 2;
  const middle = (fromX + toX) / 2;
  return [[fromX, fromY], [middle, fromY], [middle, toY], [toX, toY]];
}

export async function loadShareAssets(model, logoUrl) {
  const banners = model.conferences.map(({ name }) => {
    const logo = new Image();
    logo.crossOrigin = "anonymous";
    logo.referrerPolicy = "no-referrer";
    logo.src = model.sport === "NBA"
      ? `/assets/nba-${name === "West" ? "western" : "eastern"}-conference.png`
      : `https://a.espncdn.com/i/teamlogos/nfl/500/${name === "AFC" ? "afc" : "nfc"}.png`;
    return logo;
  });
  const mark = new Image();
  mark.src = "/assets/predict-playoffs-mark.svg";
  const [logos] = await Promise.all([
    loadShareLogos(model, logoUrl),
    ...banners.map(logo => waitForShareAsset(logo.decode?.())),
    waitForShareAsset(document.fonts?.load('500 60px "Oswald"')),
    waitForShareAsset(document.fonts?.load('700 32px "DM Sans"')),
    waitForShareAsset(mark.decode?.()),
  ]);
  return { logos, mark, banners };
}

export async function renderShareCard(model, { logoUrl, assets, theme = "light" } = {}) {
  const { logos, mark, banners } = await (assets || loadShareAssets(model, logoUrl));
  const canvas = document.createElement("canvas");
  // Keep the established 1200 × 630 layout, with sharper text/logos in apps
  // that resize or compress attachments. This is independent of device DPR.
  const exportScale = 2;
  canvas.width = 1200 * exportScale;
  canvas.height = 630 * exportScale;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Your browser could not generate an image. Please try again.");
  ctx.scale(exportScale, exportScale);
  const dark = theme === "dark";
  const ink = dark ? "#fffefa" : "#10223a";
  const muted = dark ? "#c0cee0" : "#566479";
  const line = dark ? "#59728e" : "#c4d1df";
  const gold = dark ? "#ffbf42" : "#945700";
  ctx.fillStyle = dark ? "#0f1b29" : "#f4f7fb";
  ctx.fillRect(0, 0, 1200, 630);
  function text(value, x, y, size, color = ink, maxWidth = 1136, display = false) {
    ctx.fillStyle = color;
    let fitted = size;
    do {
      ctx.font = display ? `500 ${fitted}px "Oswald", sans-serif` : `700 ${fitted}px "DM Sans", sans-serif`;
      if (ctx.measureText(value).width <= maxWidth || fitted <= 10) break;
      fitted -= 1;
    } while (true);
    ctx.fillText(value, x, y, maxWidth);
  }
  function box(x, y, width, height, fill = "#fffefa") {
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, width, height, 6);
    else ctx.rect(x, y, width, height);
    ctx.fillStyle = fill;
    ctx.fill();
  }
  text(model.player, 24, 40, 27, ink, 560, true);
  text("My playoff bracket", 24, 66, 16, muted, 560);
  ctx.textAlign = "right";
  text(`${model.sport} · ${model.season}`, 1176, 41, 22, ink, 400);
  if (model.kind === "results") {
    const total = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(model.total);
    text(`${model.rank ? `#${model.rank} overall · ` : ""}${total} points · ${model.mode}`, 1176, 66, 17, muted, 570);
  }
  ctx.textAlign = "left";
  for (const x of [18, 682]) box(x, 88, 500, 456, dark ? "#19293b" : "#e6eef7");
  box(520, 88, 160, 456, dark ? "#10223a" : "#fffefa");
  const width = 144, height = 72;
  const columns = [[32, 196, 360], [1024, 860, 696]];
  const roundCenters = [[224, 312, 400, 488], [268, 444], [356]];
  const positioned = model.conferences.map((conference, side) => {
    const first = conference.rounds[0].games;
    const bye = model.sport === "NFL" ? { id: "bye", teams: [null, conference.seeds[0]],
      selected: conference.seeds[0]?.name || "", bye: true } : null;
    return [bye ? [bye, ...first] : first, conference.rounds[1].games, conference.rounds[2].games]
      .map((games, round) => games.map((game, index) => ({ ...game, x: columns[side][round],
        y: roundCenters[round][index] - height / 2, side, width, height })));
  });
  const finalTeams = model.matchup.map((name, side) =>
    model.conferences[side].seeds.find(t => t?.name === name) || (name ? { name, seed: null } : null));
  const final = { teams: finalTeams, selected: model.champion, x: 522, y: 320, width: 156, height };
  function connect(source, target, side) {
    const points = shareConnectorPoints(source, target, side);
    ctx.beginPath();
    ctx.moveTo(...points[0]);
    points.slice(1).forEach(point => ctx.lineTo(...point));
    ctx.strokeStyle = "#536a84";
    ctx.lineWidth = 2;
    ctx.stroke();
  }
  positioned.forEach((rounds, side) => {
    rounds.slice(1).forEach((targets, index) => targets.forEach(target => target.teams.forEach(team => {
      if (!team) return;
      const source = rounds[index].find(game => game.selected === team.name);
      if (source) connect(source, target, side);
    })));
    const source = rounds[2][0];
    if (source && finalTeams[side]?.name === source.selected) connect(source, final, side);
  });

  function drawLogo(name, x, y, size) {
    const logo = logos.get(name);
    if (!logo) return false;
    // A light halo keeps dark marks legible without a white tile.
    ctx.save();
    ctx.shadowColor = "rgba(255,255,255,.85)";
    ctx.shadowBlur = 4;
    const inset = 1;
    const scale = Math.min((size - inset * 2) / logo.naturalWidth, (size - inset * 2) / logo.naturalHeight);
    const w = logo.naturalWidth * scale, h = logo.naturalHeight * scale;
    ctx.drawImage(logo, x + (size - w) / 2, y + (size - h) / 2, w, h);
    ctx.restore();
    return true;
  }

  function drawGame(game, title = false) {
    box(game.x, game.y, game.width, height, dark ? "#21344a" : "#ffffff");
    ctx.save();
    ctx.clip();
    game.teams.forEach((team, row) => {
      const top = game.y + row * 36;
      const selected = Boolean(team && team.name === game.selected);
      if (selected) {
        ctx.fillStyle = dark ? "#0b1d34" : "#143558";
        ctx.fillRect(game.x, top, game.width, 36);
      }
      if (game.bye && row === 0) {
        text("First-round bye", game.x + 10, top + 23, 13, muted, game.width - 20);
        return;
      }
      const color = selected ? "#fffefa" : muted;
      box(game.x + 5, top + 6, 18, 24, selected ? "#fffefa" : dark ? "#364c65" : "#e7eef5");
      ctx.textAlign = "center";
      text(String(team?.seed || "–"), game.x + 14, top + 23, 13, selected ? "#10223a" : muted, 14);
      ctx.textAlign = "left";
      const hasLogo = drawLogo(team?.name, game.x + 25, top + 6, 24);
      const nameX = game.x + (hasLogo ? 51 : 27);
      text(shareTeamName(team?.name), nameX, top + 23, 15,
        color, game.x + game.width - nameX - (selected ? 20 : 6), true);
      if (selected) text("✓", game.x + game.width - 17, top + 24, 15, color, 14);
    });
    ctx.restore();
    boxOutline(game, title);
    ctx.beginPath();
    ctx.moveTo(game.x, game.y + 36);
    ctx.lineTo(game.x + game.width, game.y + 36);
    ctx.strokeStyle = line;
    ctx.lineWidth = 1;
    ctx.stroke();
  }
  function boxOutline(game, title) {
    ctx.beginPath();
    ctx.roundRect(game.x, game.y, game.width, height, 6);
    ctx.strokeStyle = title ? "#e6a021" : line;
    ctx.lineWidth = title ? 2 : 1;
    ctx.stroke();
  }
  model.conferences.forEach((conference, side) => {
    const x = side ? 682 : 18;
    const logo = banners[side];
    box(x, 88, 500, 50, side ? "#1859a9" : "#d93440");
    ctx.textAlign = "center";
    if (logo.naturalWidth) {
      ctx.fillStyle = "#19293b";
      ctx.beginPath();
      ctx.arc(x + 221, 113, 18, 0, Math.PI * 2);
      ctx.fill();
      ctx.drawImage(logo, x + 208, 100, 26, 26);
    }
    text(conference.name.toUpperCase(), x + (logo.naturalWidth ? 266 : 250), 121, 21, "#fffefa", width, true);
    const labels = model.sport === "NBA" ? ["First Round", "Semifinals", `${conference.name} Finals`]
      : ["Wild Card", "Divisional", `${conference.name} Champion`];
    labels.forEach((label, round) => text(label.toUpperCase(), columns[side][round] + width / 2,
      168, 14, round === 2 ? gold : muted, width, true));
    ctx.textAlign = "left";
    positioned[side].forEach((games, round) => games.forEach(game => drawGame(game, round === 2)));
  });
  if (mark.naturalWidth) {
    const trophy = document.createElement("canvas");
    trophy.width = trophy.height = 132;
    const icon = trophy.getContext("2d");
    icon.drawImage(mark, 0, 0, 132, 132);
    icon.globalCompositeOperation = "source-in";
    icon.fillStyle = "#f4ab21";
    icon.fillRect(0, 0, 132, 132);
    ctx.drawImage(trophy, 567, 168, 66, 66);
  }
  ctx.textAlign = "center";
  text(model.final.toUpperCase(), 600, 278, 24, ink, 144, true);
  ctx.textAlign = "left";
  drawGame(final, true);
  ctx.textAlign = "center";
  text("CHAMPION PICK", 600, 422, 12, muted, 148);
  const championLogo = drawLogo(model.champion, 576, 433, 48);
  text(shareTeamName(model.champion).toUpperCase(), 600, championLogo ? 509 : 470, 25, gold, 144, true);
  const statuses = { alive: "Still in contention", eliminated: "Eliminated", won: "Champion confirmed" };
  if (model.kind === "results" && model.championStatus) {
    ctx.textAlign = "center";
    text(statuses[model.championStatus], 600, championLogo ? 536 : 500, 13,
      model.championStatus === "eliminated" ? (dark ? "#ff9999" : "#b7202d") : ink, 156);
  }
  ctx.textAlign = "left";
  ctx.fillStyle = line;
  ctx.fillRect(32, 556, 1136, 1);
  if (mark.naturalWidth) {
    if (dark) box(30, 573, 36, 36);
    ctx.drawImage(mark, 32, 575, 32, 32);
  }
  text("PREDICT PLAYOFFS", mark.naturalWidth ? 76 : 32, 602, 25, ink, 350, true);
  ctx.textAlign = "right";
  text("predictplayoffs.com", 1168, 601, 20, ink, 245);
  ctx.textAlign = "left";
  canvas.setAttribute("role", "img");
  const description = model.conferences.map(c => `${c.name}: ${c.seeds.filter(Boolean).map(t => `seed ${t.seed} ${t.name}`).join(", ")}. ${c.rounds.map(round => `${round.key}: ${round.games.map(g => `${g.teams.map(t => t?.name || "TBD").join(" versus ")}, pick ${g.selected || "TBD"}`).join("; ")}`).join(". ")}`).join(". ");
  canvas.setAttribute("aria-label", `${model.player}, ${model.sport} ${model.season}. Full playoff bracket. ${model.kind === "results" ? `${model.rank ? `Rank ${model.rank} overall. ` : ""}${model.total} points, ${model.mode}. ` : ""}${description}. ${model.final} champion pick: ${model.champion}. ${model.championStatus || ""} Predict Playoffs.`);
  return canvas;
}

export async function canvasPng(canvas) {
  const blob = await new Promise((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob)
    : reject(new Error("Image generation failed. Please try again.")), "image/png"));
  if (blob.type !== "image/png" || blob.size < 45 || blob.size > MAX_SHARE_IMAGE_BYTES) {
    throw new Error("The bracket image could not be exported as a PNG.");
  }
  const header = new Uint8Array(await blob.slice(0, 24).arrayBuffer());
  const signature = [137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82];
  const dimensions = new DataView(header.buffer);
  if (!signature.every((value, index) => header[index] === value) ||
      dimensions.getUint32(16) !== canvas.width || dimensions.getUint32(20) !== canvas.height) {
    throw new Error("The bracket image could not be exported as a PNG.");
  }
  return blob;
}
