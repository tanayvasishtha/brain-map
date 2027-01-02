import { HEIGHT, WIDTH, draw, loadClip, loadWall, patient, ramp, screen, streamClip } from "./clips.js";

const TICS_PER_SECOND = 35;
const CALM_S = 0.9; // the captured instant, whole, before the damage
const HOLD_S = 2.2; // the wall rests on the damage before it plays again
const LIVE_FROM = 110; // a tile this wide plays its own recording
const MOST_LIVE = 32; // each recording takes 4.5 MB once unpacked
const NIGHT = "#0d0f22";
const DIM = 0.16; // the screens a filter leaves out

const DOOM = {
  same: { label: "No change", mark: "#6d74a3", verdict: () => "Nothing changed. The game never noticed." },
  picture: { label: "Glitched", mark: "#ff7a1a", tint: ramp([[122, 46, 0], [255, 190, 110]]), verdict: (row) => `The game glitched ${after(row)} and kept playing.` },
  game: { label: "Game died", mark: "#ee2f78", tint: ramp([[112, 6, 52], [255, 140, 184]]), verdict: (row) => `The game died ${lived(row.frame)}. Linux kept running.` },
  linux: { label: "Linux died", mark: "#59c9ff", tint: ramp([[10, 78, 128], [206, 243, 255]]), verdict: (row) => `Linux died ${lived(row.heart)}.` },
  machine: { label: "Machine stopped", mark: "#ffc83d", tint: ramp([[118, 78, 0], [255, 224, 120]]), verdict: (row) => `The whole machine stopped ${lived(row.heart)}.` },
};
const dollars = (value) => `${value < 0 ? "-" : ""}$${Math.abs(value).toLocaleString("en")}`;
const BANK = {
  same: { label: "No change", mark: "#6d74a3", verdict: () => "Nothing changed. The sum stayed right." },
  wrong: { label: "Wrong, no error", mark: "#ff7a1a", tint: ramp([[122, 46, 0], [255, 190, 110]]), verdict: (row) => (row.off.includes("money") ? `It says ${dollars(row.sums[0])}.` : row.off.includes("accounts") ? "The money is in the wrong accounts." : "A customer's name is wrong.") + " SQLite says ok." },
  noticed: { label: "SQLite reported it", mark: "#43c59e", tint: ramp([[6, 84, 66], [176, 245, 220]]), verdict: (row) => `SQLite reported an error ${lived(row.frame)}.` },
  picture: { label: "Screen damaged", mark: "#b893ff", tint: ramp([[62, 34, 128], [222, 204, 255]]), verdict: () => "The screen is damaged. The sum is right." },
  game: { label: "Bank crashed", mark: "#ee2f78", tint: ramp([[112, 6, 52], [255, 140, 184]]), verdict: (row) => `The bank crashed ${lived(row.frame)}. Linux kept running.` },
  linux: DOOM.linux,
  machine: DOOM.machine,
};
// Two programs have been through this, and the bank a second time on an SQLite that checks
// what it reads from its log. The page shows one of the three, and the address says which.
const asked = new URLSearchParams(location.search);
const fixed = asked.has("fixed");
const bank = fixed || asked.has("bank");
const OUTCOMES = bank ? BANK : DOOM;
// These show in their own colours when close: what they drew is the point.
const LOOKED_AT = ["picture", "wrong"];
const QUIET = ramp([[13, 15, 34], [138, 147, 205]]);
const SIGNALS = { 4: "Illegal instruction", 6: "Aborted", 7: "Bus error", 8: "Division by zero", 11: "Segmentation fault" };

const $ = (id) => document.getElementById(id);
const canvas = $("wall");
const pen = canvas.getContext("2d", { alpha: false });
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;

let folder, page, control, tics, sheet, byMoment;
let arrived; // the promise of the whole undamaged recording: `control` fills up until then
let filling = true;
let columns = 1;
let marked = null; // the tile under the pointer or the keyboard
let open = null; // the tile that fills the view
let only = null; // the outcome to light up
let onlyPart = null; // and the part of the machine
let ready = false;
let busy = false; // an open screen waits for its recording
let unbroken = false;
let difference = false;
let began = performance.now();
let drawn = null;
const view = { x: 0, y: 0, width: 100 }; // the wall's left, top and one tile's width, in CSS pixels
let flight = null;
const live = new Map(); // tile -> { clip, last, screen, used, failed }
const calmScreen = screen();
const trueScreen = screen();

const lived = (ms) => (ms < 30 ? "at once" : `after ${(ms / 1000).toFixed(2)}\u00a0s`);
const after = (row) => (row.differs - row.first <= 1 ? "on the next frame" : `after ${row.differs - row.first} frames`);

// ---- the camera

const tileHeight = () => (view.width * HEIGHT) / WIDTH;
const rows = () => Math.ceil(page.blocks.length / columns);

function whole() {
  const { clientWidth: wide, clientHeight: high } = canvas;
  // As many columns as make the wall the window's own shape.
  const best = Math.max(1, Math.round(Math.sqrt((page.blocks.length * wide * HEIGHT) / (high * WIDTH))));
  // Near that shape, the one whose last row is fullest.
  const holes = (count) => (count - (page.blocks.length % count)) % count;
  columns = best;
  for (let count = Math.ceil(best * 0.9); count <= best * 1.1; count++) if (holes(count) < holes(columns)) columns = count;
  const width = Math.min(wide / columns, (high * WIDTH) / HEIGHT / rows());
  return { x: (wide - width * columns) / 2, y: (high - (width * HEIGHT * rows()) / WIDTH) / 2, width };
}

function closeTo(index) {
  const { clientWidth: wide, clientHeight: high } = canvas;
  const width = Math.min(wide * 0.92, (high * 0.86 * WIDTH) / HEIGHT);
  const height = (width * HEIGHT) / WIDTH;
  return { x: wide / 2 - ((index % columns) + 0.5) * width, y: high / 2 - (Math.floor(index / columns) + 0.5) * height, width };
}

function fly(to) {
  if (calm) return void Object.assign(view, to), (flight = null), (drawn = null);
  // The point that stays still is found from both ends, so the zoom goes straight to the tile.
  flight = { from: { ...view }, to, began: performance.now(), lasts: 520 };
}

function moveCamera(now) {
  if (!flight) return false;
  const part = Math.min(1, (now - flight.began) / flight.lasts);
  const eased = 1 - (1 - part) ** 4;
  const { from, to } = flight;
  view.width = from.width * (to.width / from.width) ** eased;
  const share = to.width === from.width ? eased : (view.width - from.width) / (to.width - from.width);
  view.x = from.x + (to.x - from.x) * share;
  view.y = from.y + (to.y - from.y) * share;
  if (part === 1) flight = null;
  return true;
}

function zoom(factor, x, y) {
  flight = null;
  const least = whole().width;
  const width = Math.min(canvas.clientWidth * 1.5, Math.max(least, view.width * factor));
  if (width === least) return Object.assign(view, whole()), (drawn = null);
  view.x = x - ((x - view.x) * width) / view.width;
  view.y = y - ((y - view.y) * width) / view.width;
  view.width = width;
  keepInSight();
}

// The wall can be dragged, and never out of the window.
function keepInSight() {
  const between = (value, size, room) => Math.min(room / 2, Math.max(room / 2 - size, value));
  view.x = between(view.x, view.width * columns, canvas.clientWidth);
  view.y = between(view.y, tileHeight() * rows(), canvas.clientHeight);
  drawn = null;
}

// ---- the picture

// A copy looks like the undamaged one until its own moment comes.
function momentOf(row) {
  if (row.outcome === "same") return Infinity;
  if (row.outcome === "picture") return row.differs - tics[0];
  if (row.outcome === "wrong") return row.wrong - tics[0];
  return ((["game", "noticed"].includes(row.outcome) ? row.frame : row.heart) * TICS_PER_SECOND) / 1000;
}
const broken = (row, step) => step >= row.moment;

function visible() {
  const height = tileHeight();
  const [left, right] = [Math.max(0, Math.floor(-view.x / view.width)), Math.min(columns - 1, Math.floor((canvas.clientWidth - view.x) / view.width))];
  const [top, bottom] = [Math.max(0, Math.floor(-view.y / height)), Math.min(rows() - 1, Math.floor((canvas.clientHeight - view.y) / height))];
  const tiles = [];
  for (let row = top; row <= bottom; row++)
    for (let column = left; column <= right; column++) if (row * columns + column < page.blocks.length) tiles.push(row * columns + column);
  return tiles;
}

function want(index) {
  const row = page.blocks[index];
  if (row.outcome === "same" || live.has(index)) return;
  const entry = { clip: null, last: [], screen: screen(), used: performance.now(), failed: false };
  live.set(index, entry);
  patient(() => loadClip(`${folder}/clips/${row.block}.gz`, arrived)).then((clip) => {
    entry.clip = clip;
    entry.last = [...clip.keys()].sort((one, other) => one - other);
    if (index === open) began = performance.now(); // it plays from its start, however slow the network was
    drawn = null;
  }, () => {
    entry.failed = true; // asked for once, and not again on every frame
    if (index === open) $("verdict").textContent += " Its recording did not load.";
  });
  if (live.size > MOST_LIVE) {
    const [oldest] = [...live].filter(([other]) => other !== open).sort(([, one], [, other]) => one.used - other.used)[0];
    live.delete(oldest);
  }
}

// A copy that never drew again still shows the picture it was captured with.
const frameAt = (entry, tic) => entry.clip.get(tic) ?? entry.clip.get(entry.last.findLast((other) => other <= tic)) ?? control.get(tics[0]);

// One row of calm screens. The far wall is this strip once for every row, and the
// broken screens on top: hundreds of draws a frame, and not thousands.
const strip = new OffscreenCanvas(1, 1);
function drawStrip(width, height, edges, gap) {
  if (strip.width !== width || strip.height !== height) Object.assign(strip, { width, height });
  const ink = strip.getContext("2d", { alpha: false });
  ink.fillStyle = NIGHT;
  ink.fillRect(0, 0, width, height);
  ink.imageSmoothingQuality = "high";
  const [x, end] = edges(0);
  ink.drawImage(calmScreen.canvas, x, 0, end - x - gap, height);
  for (let column = 1; column < columns; column++) {
    const [left, right] = edges(column);
    ink.drawImage(strip, x, 0, end - x - gap, height, left, 0, right - left - gap, height);
  }
}

// The broken screens of the far wall. They do not move, so each is drawn once, when its
// moment comes, and the whole layer again only when the view or the filter changes.
const ruins = new OffscreenCanvas(1, 1);
const drawnRuins = { key: "", count: 0 };
function drawRuins(width, height, step, box) {
  const key = [width, height, view.x, view.y, view.width, columns].join();
  const ink = ruins.getContext("2d");
  const next = byMoment[drawnRuins.count - 1];
  if (drawnRuins.key !== key || (next && next.moment > step)) {
    if (ruins.width !== width || ruins.height !== height) Object.assign(ruins, { width, height });
    else ink.clearRect(0, 0, width, height);
    Object.assign(drawnRuins, { key, count: 0 });
    ink.imageSmoothingQuality = "medium";
  }
  while (drawnRuins.count < byMoment.length && byMoment[drawnRuins.count].moment <= step) {
    const row = byMoment[drawnRuins.count++];
    const [x, y, w, h] = box(row.index);
    if (x > width || y > height || x + w < 0 || y + h < 0) continue;
    ink.fillStyle = NIGHT;
    ink.fillRect(x, y, w, h);
    ink.drawImage(sheet.sheet, ...row.place, x, y, w, h);
  }
}

// What a filter leaves out lies under this.
const veil = new OffscreenCanvas(1, 1);
let drawnVeil = "";
const lit = (row) => (!only || only === row.outcome) && (!onlyPart || onlyPart === row.part);
function drawVeil(width, height, box) {
  const key = [width, height, view.x, view.y, view.width, columns, only, onlyPart].join();
  if (key === drawnVeil) return;
  drawnVeil = key;
  Object.assign(veil, { width, height });
  const ink = veil.getContext("2d");
  ink.fillStyle = NIGHT;
  ink.globalAlpha = 1 - DIM;
  page.blocks.forEach((row, index) => lit(row) || ink.fillRect(...box(index)));
}

function paint(step) {
  const scale = Math.min(2, devicePixelRatio); // more pixels than this cost time and show nothing
  const [wide, high] = [Math.round(canvas.clientWidth * scale), Math.round(canvas.clientHeight * scale)];
  if (canvas.width !== wide || canvas.height !== high) Object.assign(canvas, { width: wide, height: high });
  pen.setTransform(1, 0, 0, 1, 0, 0);
  pen.fillStyle = NIGHT;
  pen.fillRect(0, 0, wide, high);
  pen.imageSmoothingEnabled = view.width * scale < WIDTH;
  pen.imageSmoothingQuality = "medium";

  const tic = tics[Math.max(0, step)];
  const whole = control.get(tic);
  draw(calmScreen, whole, QUIET);
  const tiles = visible();
  const near = view.width >= LIVE_FROM && tiles.length <= MOST_LIVE;
  const gap = Math.max(1, Math.round(view.width * scale * 0.012));
  const height = tileHeight();
  const across = (column) => [Math.round((view.x + column * view.width) * scale), Math.round((view.x + (column + 1) * view.width) * scale)];
  const down = (row) => [Math.round((view.y + row * height) * scale), Math.round((view.y + (row + 1) * height) * scale)];
  // Edges are rounded one by one, so that no seam opens between tiles.
  const box = (index) => {
    const [x, right] = across(index % columns);
    const [y, bottom] = down(Math.floor(index / columns));
    return [x, y, right - x - gap, bottom - y - gap];
  };
  const far = view.width < LIVE_FROM && view.x >= 0 && open === null;
  if (far) {
    drawStrip(wide, Math.ceil(height * scale) - gap, across, gap);
    for (let row = 0; row < rows(); row++) {
      const [top, bottom] = down(row);
      const count = Math.min(columns, page.blocks.length - row * columns);
      const end = across(count - 1)[1];
      pen.drawImage(strip, 0, 0, end, bottom - top - gap, 0, top, end, bottom - top - gap);
    }
    if (ready) {
      drawRuins(wide, high, step, box);
      pen.drawImage(ruins, 0, 0);
    }
    if (only || onlyPart) {
      drawVeil(wide, high, box);
      pen.drawImage(veil, 0, 0);
    }
  }
  for (const index of far ? [] : tiles) {
    const row = page.blocks[index];
    const calmNow = index !== open && !broken(row, step);
    const [x, y, w, h] = box(index);
    if (live.has(index)) live.get(index).used = performance.now();
    pen.globalAlpha = index === open || lit(row) ? 1 : DIM;
    if (index === open) {
      const entry = live.get(index);
      const frame = !unbroken && entry?.clip ? frameAt(entry, tic) : whole;
      // A frozen picture says little: at its death the screen takes its outcome's colour.
      const dead = !unbroken && !LOOKED_AT.includes(row.outcome) && broken(row, step);
      draw(trueScreen, frame, dead ? OUTCOMES[row.outcome].tint : null, difference && !unbroken && LOOKED_AT.includes(row.outcome) ? whole : null);
      pen.drawImage(trueScreen.canvas, x, y, w, h);
    } else if (calmNow) {
      pen.drawImage(calmScreen.canvas, x, y, w, h);
    } else {
      const entry = near ? live.get(index) : null;
      const frame = entry?.clip && frameAt(entry, tic);
      if (frame) {
        draw(entry.screen, frame, LOOKED_AT.includes(row.outcome) ? null : OUTCOMES[row.outcome].tint); // a glitch is worth its true colours
        pen.drawImage(entry.screen.canvas, x, y, w, h);
      } else {
        pen.drawImage(sheet.sheet, ...row.place, x, y, w, h);
      }
    }
    if (near) want(index);
  }
  pen.globalAlpha = 1;
  if (marked !== null && marked !== open) {
    const [x, y, w, h] = box(marked);
    const line = Math.max(2, Math.round(2.5 * scale));
    pen.lineWidth = line;
    pen.strokeStyle = "#fff";
    pen.strokeRect(x - line / 2, y - line / 2, w + line, h + line);
  }
}

function tick(now) {
  const moved = moveCamera(now);
  const last = tics.length - 1;
  let step = Math.max(-1, Math.floor(((now - began) / 1000 - CALM_S) * TICS_PER_SECOND));
  const waiting = open !== null && live.get(open) && !live.get(open).clip && !live.get(open).failed;
  if (waiting) step = -1;
  if (busy !== Boolean(waiting)) canvas.setAttribute("aria-busy", String((busy = Boolean(waiting))));
  if (step > last + HOLD_S * TICS_PER_SECOND && !filling) {
    began = now;
    step = -1;
  }
  step = calm && open === null ? last : Math.min(step, last);
  if (moved || step !== drawn) {
    paint(step);
    drawn = step;
  }
  requestAnimationFrame(tick);
}

// ---- opening one screen

function show(index) {
  open = marked = index;
  const row = page.blocks[index];
  want(index);
  began = performance.now();
  fly(closeTo(index));
  $("overview").hidden = true;
  $("closeup").hidden = false;
  $("verdict").textContent = OUTCOMES[row.outcome].verdict(row);
  const facts = [[`${page.damage.toLocaleString("en")} ${page.damage === 1 ? "byte" : "bytes"} wrecked at`, `0x${row.at.toString(16).padStart(7, "0")}`]];
  if (row.outcome === "wrong" && row.off.includes("money")) facts.unshift(["The right sum", dollars(row.sums[1])]);
  if (row.outcome === "wrong" && row.who) facts.unshift([`Customer ${row.who[0]} is now`, row.who[1]]);
  if (row.held) facts.push(["Biggest thing in it", row.held]);
  if (row.signal) facts.push(["Killed by", SIGNALS[row.signal] ?? `Signal ${row.signal}`]);
  if (row.said && ["game", "noticed"].includes(row.outcome)) facts.push(["Its last words", row.said]);
  $("facts").replaceChildren(...facts.flatMap((pair) => pair.map((text, part) => {
    const line = document.createElement(part ? "dd" : "dt");
    line.textContent = line.title = text;
    return line;
  })));
  const same = row.outcome === "same";
  $("unbroken").hidden = same;
  $("difference").hidden = !LOOKED_AT.includes(row.outcome) || (row.outcome === "wrong" && !row.off.includes("money"));
  history.replaceState(null, "", `#${row.block}`);
}

function leave() {
  open = null;
  hold(false);
  drawn = null;
  $("overview").hidden = false;
  $("closeup").hidden = true;
  history.replaceState(null, "", location.pathname + location.search);
}

function close() {
  leave();
  if (document.activeElement !== canvas) marked = null; // the keyboard goes on from here, the mouse does not
  began = performance.now();
  fly(whole());
}

function hold(held) {
  unbroken = held;
  $("unbroken").classList.toggle("held", held);
  drawn = null;
}

function breakOne() {
  const among = page.blocks.filter((row) => row.index !== open && lit(row));
  const kinds = (bank ? ["wrong", "wrong", "wrong", "noticed", "game"] : ["picture", "picture", "picture", "game", "linux"]).filter((kind) => among.some((row) => row.outcome === kind));
  const kind = kinds[Math.floor(Math.random() * kinds.length)];
  const some = among.filter((row) => !kind || row.outcome === kind).map((row) => row.index);
  if (some.length) show(some[Math.floor(Math.random() * some.length)]);
}

// ---- hands

function at(event) {
  const box = canvas.getBoundingClientRect();
  const [x, y] = [event.clientX - box.left, event.clientY - box.top];
  const [column, row] = [Math.floor((x - view.x) / view.width), Math.floor((y - view.y) / tileHeight())];
  const index = row * columns + column;
  return { x, y, index: column >= 0 && column < columns && page.blocks[index] ? index : null };
}

function listen() {
  const fingers = new Map();
  let resting;
  let travelled = 0;
  canvas.onpointerdown = (event) => {
    canvas.setPointerCapture(event.pointerId);
    fingers.set(event.pointerId, at(event));
    if (fingers.size === 1) travelled = 0;
  };
  canvas.onpointermove = (event) => {
    const here = at(event);
    const before = fingers.get(event.pointerId);
    if (!before) {
      if (marked === here.index) return;
      marked = here.index;
      drawn = null;
      // A pointer that rests on a screen may open it: its recording is fetched by then.
      clearTimeout(resting);
      if (marked !== null && open === null) resting = setTimeout(() => marked === here.index && want(marked), 90);
      return;
    }
    travelled += Math.hypot(here.x - before.x, here.y - before.y);
    if (fingers.size === 2) {
      const [other] = [...fingers].filter(([id]) => id !== event.pointerId).map(([, place]) => place);
      zoom(Math.hypot(here.x - other.x, here.y - other.y) / Math.max(1, Math.hypot(before.x - other.x, before.y - other.y)), other.x, other.y);
    } else if (travelled > 6 && view.width > whole().width * 1.01) {
      canvas.classList.add("dragging");
      flight = null;
      view.x += here.x - before.x;
      view.y += here.y - before.y;
      keepInSight();
    }
    fingers.set(event.pointerId, here);
  };
  const lift = (event) => {
    const alone = fingers.size === 1;
    if (!fingers.delete(event.pointerId)) return;
    canvas.classList.remove("dragging");
    if (event.type === "pointerup" && alone && travelled <= 6) {
      const { index } = at(event);
      if (index === null || index === open) return open === null ? undefined : close();
      show(index);
    }
  };
  canvas.onpointerup = canvas.onpointercancel = lift;
  canvas.onpointerleave = () => open === null && ((marked = null), (drawn = null));
  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    const { x, y } = at(event);
    zoom(Math.exp(-event.deltaY * 0.0016), x, y);
    if (open !== null && view.width < closeTo(open).width * 0.6) leave();
  }, { passive: false });

  addEventListener("keydown", (event) => {
    if (event.key === "Escape" && open !== null) return close();
    if (event.target !== canvas) return;
    if (event.key === "Enter" && marked !== null) return show(marked);
    const move = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -columns, ArrowDown: columns }[event.key];
    if (!move) return;
    event.preventDefault();
    const next = (marked ?? -move) + move;
    if (!page.blocks[next]) return;
    if (open !== null) return show(next);
    marked = next;
    drawn = null;
  });

  $("break").onclick = $("next").onclick = breakOne;
  $("back").onclick = close;
  $("difference").onclick = (event) => {
    difference = !difference;
    event.currentTarget.setAttribute("aria-pressed", String(difference));
    drawn = null;
  };
  const button = $("unbroken");
  button.onpointerdown = () => hold(true);
  button.onpointerup = button.onpointerleave = button.onpointercancel = button.onblur = button.onkeyup = () => hold(false);
  button.onkeydown = (event) => (event.key === " " || event.key === "Enter") && hold(true);
  button.oncontextmenu = (event) => event.preventDefault(); // a long press on a phone
  new ResizeObserver(() => {
    Object.assign(view, whole());
    if (open !== null) Object.assign(view, closeTo(open));
    flight = null;
    drawn = null;
  }).observe(canvas);
}

// A filter shows its screens as they break, and not the calm before.
function replay() {
  if (open === null) began = performance.now() - CALM_S * 1000;
  drawn = null;
}

// ---- which parts of the machine matter

const PARTS = bank ? [
  ["The database file", /^The database file/],
  ["The database's log", /^The database's log/],
  ["SQLite's cache", /^SQLite's own page cache/],
  ["The bank's code", /^The bank's code/],
  ["The bank's other data", /^The bank/],
  ["Linux's code", /^Linux's code/],
  ["Page tables", /^A page table/],
  ["Linux's data", /^Linux/],
  ["Other programs", /^(Another program|The process)/],
  ["Other files", /^A piece of a file/],
  ["Free memory", /^Free memory/],
] : [
  ["Doom's code", /^Doom's code/],
  ["Doom's pictures", /^(Picture of|Sprite|Floor picture|Wall picture)/],
  ["The level", /^The level/],
  ["Doom's other data", /^Doom/],
  ["Linux's code", /^Linux's code/],
  ["Page tables", /^A page table/],
  ["Linux's data", /^Linux/],
  ["Other programs", /^(Another program|The process)/],
  ["Files", /^A piece of a file/],
  ["Free memory", /^Free memory/],
];
const partOf = (row) => PARTS.find(([, form]) => form.test(row.held ?? ""))?.[0] ?? null;
const FATAL = ["machine", "linux", "game"];
// What the ranking counts: for the bank, the errors that nobody was told of.
const COUNTED = bank ? ["wrong"] : FATAL;

function parts() {
  const found = PARTS.map(([name]) => ({ name, rows: page.blocks.filter((row) => row.part === name) })).filter(({ rows }) => rows.length);
  if (!found.length) return; // a map from before the pages had names
  for (const part of found) part.fatal = part.rows.filter((row) => COUNTED.includes(row.outcome)).length / part.rows.length;
  found.sort((one, other) => other.fatal - one.fatal);
  const buttons = found.map(({ name, rows, fatal }) => {
    const button = document.createElement("button");
    button.setAttribute("aria-pressed", "false");
    const [title, share, bar, size] = ["b", "strong", "i", "span"].map((tag) => document.createElement(tag));
    title.textContent = name;
    share.textContent = `${(fatal * 100).toFixed(bank ? 1 : 0)}%`;
    size.textContent = `${rows.length.toLocaleString("en")} ${page.places > 1 ? "place" : "page"}${rows.length === 1 ? "" : "s"}`;
    for (const kind of bank ? ["wrong", "noticed", ...FATAL, "picture", "same"] : [...FATAL, "picture", "same"]) {
      const piece = document.createElement("u");
      piece.style.cssText = `flex-grow: ${rows.filter((row) => row.outcome === kind).length}; background: ${OUTCOMES[kind].mark}`;
      bar.append(piece);
    }
    button.append(title, share, bar, size);
    button.onclick = () => {
      onlyPart = onlyPart === name ? null : name;
      for (const other of buttons) other.setAttribute("aria-pressed", String(other === button && onlyPart === name));
      replay();
    };
    return button;
  });
  $("ranks").replaceChildren(...buttons);
  if (bank) {
    $("asks").textContent = "Where do silent errors come from?";
    $("counts").textContent = "How often damage there made the bank's data wrong while SQLite said ok.";
    $("matters").textContent = "Where it hides";
  }
  $("matters").hidden = false;
  $("matters").onclick = () => {
    const shut = ($("parts").hidden = !$("parts").hidden);
    $("matters").setAttribute("aria-expanded", String(!shut));
    if (!shut) return void replay();
    onlyPart = null;
    for (const button of buttons) button.setAttribute("aria-pressed", "false");
    drawn = null;
  };
}

function legend() {
  const buttons = Object.entries(OUTCOMES).flatMap(([kind, { label, mark }]) => {
    const count = page.blocks.filter((row) => row.outcome === kind).length;
    if (!count && kind !== "wrong") return []; // that there are none is worth saying
    const button = document.createElement("button");
    button.style.setProperty("--mark", mark);
    button.setAttribute("aria-pressed", "false");
    button.append(document.createElement("i"), document.createElement("b"), document.createElement("span"));
    button.children[1].textContent = count.toLocaleString("en");
    button.children[2].textContent = label;
    button.onclick = () => {
      if (!ready) return;
      only = only === kind ? null : kind;
      for (const other of buttons) other.setAttribute("aria-pressed", String(other === button && only === kind));
      replay();
    };
    return [button];
  });
  $("legend").replaceChildren(...buttons);
}

// ---- the start

let lost = false; // a file never came, and the page has said so
function shown(map, frames) {
  if (lost) return;
  if (!map || !frames || ready) return;
  // One frame is here: the wall stands still on it until it knows what broke.
  [page, control] = [map, frames];
  tics = [...frames.keys()];
  const count = page.blocks.length.toLocaleString("en");
  $("intro").textContent = page.sample
    ? `Preview from a plain Linux process, not virtax. ${count} runs of one game, each with ${page.damage} bytes of its memory wrecked.`
    : bank
      ? `${count} copies of one computer running a bank on SQLite${fixed ? " that checks what it reads from its log" : ""}. In each, ${page.damage === 1 ? "one byte" : `${page.damage.toLocaleString("en")} bytes`} of memory ${page.damage === 1 ? "is" : "are"} wrecked, each time in a different place.`
      : `${count} copies of one running computer, taken at the same instant. In each, a different 4 KiB page of its memory is wrecked.`;
  legend();
  Object.assign(view, whole());
  paint(-1);
}

async function load(from) {
  let map, frames, told;
  const first = new Promise((done) => (told = done));
  const stream = () => streamClip(`${from}/clips/whole.gz`, (some) => {
    frames = some;
    if (ready) [control, tics] = [some, [...some.keys()]];
    shown(map, frames);
    told();
  });
  const whole = patient(stream);
  let tell;
  const tints = new Promise((done) => (tell = done));
  const wall = patient(async () => loadWall(await fetch(`${from}/clips/tiles.gz`), await tints));
  for (const other of [whole, wall]) other.catch(() => {}); // told below, once
  const answer = await patient(() => fetch(`${from}/map.json`));
  if (!answer.ok) return false;
  map = await answer.json();
  shown(map, frames);
  folder = from;
  const changed = map.blocks.filter((row) => row.outcome !== "same");
  tell(changed.map((row) => OUTCOMES[row.outcome].tint));
  [sheet] = await Promise.all([wall, Promise.race([first, whole])]);
  changed.forEach((row, index) => (row.place = sheet.places[index]));
  // The wall plays what has arrived of the recording, and the rest as it comes.
  [control, tics, arrived] = [frames, [...frames.keys()], whole];
  whole.catch(() => {}).then(() => ((filling = false), (drawn = null)));
  map.blocks.forEach((row, index) => Object.assign(row, { index, moment: momentOf(row), part: partOf(row) }));
  byMoment = changed.sort((one, other) => one.moment - other.moment);
  ready = true;
  return true;
}

async function start() {
  // The real map if there is one, and the preview if not.
  document.querySelector(`#which a:nth-child(${fixed ? 4 : bank ? 3 : 1})`).setAttribute("aria-current", "page");
  let found;
  try {
    found = (await load(fixed ? "fixed" : bank ? "bank" : "data")) || (!bank && (await load("preview")));
  } catch {
    lost = true;
    return void ($("intro").textContent = "The wall did not load. Reload the page to try again.");
  }
  if (!found)
    return void ($("intro").textContent = "There is no map here yet. Run runner/brainmap.py map to make one.");
  parts();
  $("break").disabled = false;
  listen();
  began = performance.now();
  requestAnimationFrame(tick);
  const asked = () => page.blocks.findIndex((row) => `#${row.block}` === location.hash);
  if (asked() >= 0) show(asked());
  addEventListener("hashchange", () => {
    if (asked() >= 0) show(asked());
    else if (open !== null) close();
  });
}

start().catch((error) => {
  console.error(error);
  $("intro").textContent = "The wall did not load. Reload the page to try again.";
});
