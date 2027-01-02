// Two copies of one computer with the same page wrecked, one of them guarded, and what became of every page tried both ways.
import { HEIGHT, WIDTH, draw, loadClip, patient, screen, streamClip } from "./clips.js";

const $ = (id) => document.getElementById(id);
const ENDS = {
  same: { mark: "#6d74a3", says: "Plays on" },
  saved: { mark: "#43c59e", says: "Plays on" },
  picture: { mark: "#ff7a1a", says: "Glitched" },
  game: { mark: "#ee2f78", says: "The game died" },
  linux: { mark: "#59c9ff", says: "Linux died" },
  machine: { mark: "#ffc83d", says: "The machine stopped" },
};
const TICS = 35; // a second, as Doom counts
const HOLD = 900; // how long the last picture stays before both play again
const canvas = $("wall");
const pen = canvas.getContext("2d");
const many = (value) => value.toLocaleString("en");

let pages; // every page tried, in the order of its address
let control = new Map(); // what an undamaged copy drew, as far as it has arrived
let arrived; // the promise of all of it
let filling = true;
let wanted; // the page asked for last, which may still be on its way
let chosen; // the page on the two screens
let began = 0;
let squares = { left: [], above: [], cell: 1, columns: 1 };
let drawn = ""; // what the canvas shows, so that the same is not drawn twice
const clips = new Map(); // the recordings used last: each takes up to 4.5 MB
const KEPT = 12;
const slow = matchMedia("(prefers-reduced-motion: reduce)");
const sides = [
  { name: "Without the guard", end: (page) => page.without, screen: screen() },
  { name: "With the guard", end: (page) => (page.with === "same" && page.without !== "same" ? "saved" : page.with), screen: screen() },
];

const plain = (held) => held.replace("Linux's small records", "small records of Linux's").replace(/^Doom's code: (.*)/, "Doom's code, $1").replace(/^Linux's code: (.*)/, "Linux's code, $1");
const time = (us) => (us < 1000 ? "under a millisecond" : `${Math.round(us / 1000)} ${us < 1500 ? "millisecond" : "milliseconds"}`);

function story(page) {
  const name = plain(page.held || "one page of memory");
  const what = name[0].toUpperCase() + name.slice(1);
  const then = page.after_us === null ? "The guard was too late for this one." : `The guard put it right in ${time(page.after_us)}.`;
  return `${what}: 4 KiB wrecked in both copies at the same instant. ${then}`;
}

/** The newest frame a copy had drawn by this tic. */
function at(frames, tic) {
  let newest = null;
  for (const [number, frame] of frames) if (number <= tic) newest = frame;
  return newest;
}

// The squares stay as they are until the window changes: drawn once, and then copied.
const layer = new OffscreenCanvas(1, 1);
let layered = "";
function drawSquares({ columns, cell, gap, below, left, above, scale }) {
  const key = [canvas.width, canvas.height, columns, cell, ...left, ...above, below].join();
  if (key === layered) return;
  layered = key;
  Object.assign(layer, { width: canvas.width, height: canvas.height });
  const ink = layer.getContext("2d");
  ink.setTransform(scale, 0, 0, scale, 0, 0);
  sides.forEach((side, index) => pages.forEach((page, square) => {
    const kind = side.end(page);
    ink.globalAlpha = kind === "same" ? 0.55 : 1;
    ink.fillStyle = ENDS[kind].mark;
    ink.fillRect(left[index] + (square % columns) * cell, above[index] + Math.floor(square / columns) * cell, cell - gap, cell - gap);
  }));
}

/** The tic both copies are at. */
function ticAt(now) {
  const tics = [...control.keys()];
  const [first, last] = [tics[0], tics.at(-1)];
  if (slow.matches) return last;
  const length = ((last - first) / TICS) * 1000 + HOLD;
  const since = Math.max(0, now - began);
  return Math.min(last, first + Math.floor(((filling ? since : since % length) / 1000) * TICS));
}

const clipOf = (page, index) => clips.get(`${page.block}-${index ? "with" : "without"}`);

function paint(now) {
  const scale = devicePixelRatio || 1;
  const [width, height] = [canvas.clientWidth, canvas.clientHeight];
  const tic = ticAt(now);
  const key = [width, height, scale, tic, chosen.block, clips.size, document.fonts.status].join();
  if (key === drawn) return;
  drawn = key;
  if (canvas.width !== Math.round(width * scale) || canvas.height !== Math.round(height * scale)) {
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
  }
  pen.setTransform(scale, 0, 0, scale, 0, 0);
  pen.clearRect(0, 0, width, height);
  pen.imageSmoothingEnabled = false;
  const stacked = width < height * 0.95;
  const edge = Math.max(14, Math.min(width, height) * 0.035);
  const [wide, high] = stacked ? [width - edge * 2, (height - edge * 3) / 2] : [(width - edge * 3) / 2, height - edge * 2];
  const size = Math.max(14, Math.min(30, Math.min(wide / 16, high / 14)));
  const top = size * 2.7;
  // The squares take a fifth of the height, and the screens what is left.
  const shown = Math.min(wide, (high - top - high * 0.2) * 1.6);
  const below = top + shown / 1.6 + size * 0.7;
  let [columns, cell] = [1, 0];
  for (let tried = 20; tried <= 400; tried++) {
    const fits = Math.min(wide / tried, (high - below) / Math.ceil(pages.length / tried));
    if (fits > cell) [columns, cell] = [tried, fits];
  }
  const gap = Math.max(0.5, cell * 0.12);
  const sideLeft = (index) => edge + (stacked ? 0 : index * (wide + edge));
  const sideTop = (index) => edge + (stacked ? index * (high + edge) : 0);
  squares = { left: [0, 1].map(sideLeft), above: [0, 1].map((index) => sideTop(index) + below), cell, columns };
  drawSquares({ ...squares, gap, below, scale });
  pen.setTransform(1, 0, 0, 1, 0, 0);
  pen.drawImage(layer, 0, 0);
  pen.setTransform(scale, 0, 0, scale, 0, 0);
  sides.forEach((side, index) => {
    const [left, above] = [sideLeft(index), sideTop(index)];
    const end = side.end(chosen);
    pen.textBaseline = "top";
    pen.fillStyle = "#aab0cf";
    pen.font = `600 ${size * 0.66}px "Familjen Grotesk"`;
    pen.fillText(side.name, left, above);
    pen.textAlign = "right";
    pen.fillText(`${many(side.hurt)} of ${many(pages.length)} copies hurt`, left + wide, above + size * 1.35);
    pen.textAlign = "left";
    const frames = ["same", "saved"].includes(end) ? control : clipOf(chosen, index);
    const last = !frames ? Infinity : frames.size ? [...frames.keys()].at(-1) : -Infinity;
    const over = !["same", "saved", "picture"].includes(end) && tic > last + 2;
    pen.fillStyle = frames && (end === "picture" || over) ? ENDS[end].mark : "#fff";
    pen.font = `700 ${size * 1.2}px "Familjen Grotesk"`;
    pen.fillText(!frames ? "Loading" : end === "picture" || over || end === "saved" ? ENDS[end].says : "Playing", left, above + size * 0.95);
    const middle = left + (wide - shown) / 2;
    const frame = frames && at(frames, tic);
    pen.fillStyle = "#06070f";
    pen.fillRect(middle, above + top, shown, shown / 1.6);
    if (frame) {
      draw(side.screen, frame);
      pen.globalAlpha = over ? 0.3 : 1;
      pen.drawImage(side.screen.canvas, 0, 0, WIDTH, HEIGHT, middle, above + top, shown, shown / 1.6);
      pen.globalAlpha = 1;
    }
    if (over || end === "saved" || end === "picture") {
      pen.strokeStyle = ENDS[end].mark;
      pen.lineWidth = 3;
      pen.strokeRect(middle + 1.5, above + top + 1.5, shown - 3, shown / 1.6 - 3);
    }
    const here = pages.indexOf(chosen);
    pen.strokeStyle = "#fff";
    pen.lineWidth = 2;
    pen.strokeRect(left + (here % columns) * cell - 2, above + below + Math.floor(here / columns) * cell - 2, cell - gap + 4, cell - gap + 4);
  });
}

/** The recordings of both copies, where they differ from the undamaged one. */
async function fetchClips(page) {
  await Promise.all([["without", page.without], ["with", page.with]].map(async ([name, end]) => {
    const key = `${page.block}-${name}`;
    if (end === "same") return;
    const clip = clips.get(key) ?? (await patient(() => loadClip(`guard/clips/${key}.gz`, arrived)));
    clips.delete(key);
    clips.set(key, clip); // the newest is last
  }));
  const shown = (key) => [chosen, wanted, page].some((one) => one && key.startsWith(`${one.block}-`));
  for (const key of [...clips.keys()]) if (clips.size > KEPT && !shown(key)) clips.delete(key);
}

async function show(page) {
  wanted = page;
  canvas.setAttribute("aria-busy", "true");
  try {
    await fetchClips(page);
  } catch {
    if (wanted !== page) return;
    wanted = chosen;
    canvas.setAttribute("aria-busy", "false");
    $("intro").textContent = "That recording did not load. Try another.";
    return;
  }
  if (wanted !== page) return; // another was asked for meanwhile
  canvas.setAttribute("aria-busy", "false");
  chosen = page;
  began = performance.now();
  drawn = "";
  $("intro").textContent = story(page);
  history.replaceState(null, "", `#${page.block}`);
  fetchClips(beside(1)).catch(() => {}); // the button is likely to be pressed next
}

function frame(now) {
  if (chosen) paint(now);
  requestAnimationFrame(frame);
}

function beside(move) {
  const filmed = pages.filter((page) => page.filmed);
  return filmed[(filmed.indexOf(wanted) + move + filmed.length) % filmed.length];
}
const next = (move) => show(beside(move));

/** The filmed page nearest to a point, if there is one close by. */
function near({ offsetX, offsetY }) {
  const { left, above, cell, columns } = squares;
  let [best, least] = [null, Math.max(cell * 2, 24) ** 2];
  pages.forEach((page, square) => {
    if (!page.filmed) return;
    for (const side of [0, 1]) {
      const far = (left[side] + ((square % columns) + 0.5) * cell - offsetX) ** 2 + (above[side] + (Math.floor(square / columns) + 0.5) * cell - offsetY) ** 2;
      if (far < least) [best, least] = [page, far];
    }
  });
  return best;
}

async function start() {
  const named = (hash) => pages.find((page) => page.filmed && `#${page.block}` === hash);
  try {
    let told;
    const first = new Promise((done) => (told = done));
    arrived = patient(() => streamClip("guard/clips/whole.gz", (some) => told((control = some))));
    arrived.catch(() => {}).then(() => (filling = false));
    const get = () => fetch("guard/guard.json").then((answer) => (answer.ok ? answer.json() : Promise.reject(new Error(answer.status))));
    const [found] = await Promise.all([patient(get), Promise.race([first, arrived])]);
    pages = found.pages;
  } catch {
    $("intro").textContent = "The recordings did not load. Reload the page to try again.";
    return;
  }
  for (const side of sides) side.hurt = pages.filter((page) => !["same", "saved"].includes(side.end(page))).length;
  // The squares and the undamaged game show at once, and the damaged one joins when it is here.
  chosen = named(location.hash) ?? pages.find((page) => page.first) ?? pages.find((page) => page.filmed);
  began = performance.now();
  $("intro").textContent = story(chosen);
  show(chosen);
  addEventListener("hashchange", () => named(location.hash) && show(named(location.hash)));
  $("break").disabled = false;
  $("break").addEventListener("click", () => next(1));
  canvas.addEventListener("click", (event) => near(event) && show(near(event)));
  canvas.addEventListener("pointermove", (event) => { canvas.style.cursor = near(event) ? "pointer" : "default"; });
  canvas.addEventListener("keydown", (event) => {
    const move = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (move) event.preventDefault(), next(move);
  });
  requestAnimationFrame(frame);
}
start();
