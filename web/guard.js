// Two copies of one computer with the same page wrecked, one of them guarded, and what became of every page tried both ways.
import { HEIGHT, WIDTH, draw, loadClip, screen } from "./clips.js";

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
let control; // what an undamaged copy drew
let chosen; // the page on the two screens
let began = 0;
let squares = { left: [], above: 0, cell: 1, columns: 1 };
const clips = new Map();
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

function paint(now) {
  const scale = devicePixelRatio || 1;
  const [width, height] = [canvas.clientWidth, canvas.clientHeight];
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
  squares = { left: [], above: [], cell, columns };
  const tics = [...control.keys()];
  const length = ((tics.at(-1) - tics[0]) / TICS) * 1000 + HOLD;
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const tic = still ? tics.at(-1) : tics[0] + Math.floor((((now - began) % length) / 1000) * TICS);
  sides.forEach((side, index) => {
    const left = edge + (stacked ? 0 : index * (wide + edge));
    const above = edge + (stacked ? index * (high + edge) : 0);
    squares.left.push(left);
    squares.above.push(above + below);
    const end = side.end(chosen);
    const hurt = pages.filter((page) => !["same", "saved"].includes(side.end(page))).length;
    pen.textBaseline = "top";
    pen.fillStyle = "#aab0cf";
    pen.font = `600 ${size * 0.66}px "Familjen Grotesk"`;
    pen.fillText(side.name, left, above);
    pen.textAlign = "right";
    pen.fillText(`${many(hurt)} of ${many(pages.length)} copies hurt`, left + wide, above + size * 1.35);
    pen.textAlign = "left";
    const frames = ["same", "saved"].includes(end) ? control : clips.get(`${chosen.block}-${index ? "with" : "without"}`);
    const last = frames.size ? [...frames.keys()].at(-1) : -Infinity;
    const over = !["same", "saved", "picture"].includes(end) && tic > last + 2;
    pen.fillStyle = end === "picture" || over ? ENDS[end].mark : "#fff";
    pen.font = `700 ${size * 1.2}px "Familjen Grotesk"`;
    pen.fillText(end === "picture" || over || end === "saved" ? ENDS[end].says : "Playing", left, above + size * 0.95);
    const middle = left + (wide - shown) / 2;
    const frame = at(frames, tic);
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
    pages.forEach((page, square) => {
      const kind = side.end(page);
      pen.globalAlpha = kind === "same" ? 0.55 : 1;
      pen.fillStyle = ENDS[kind].mark;
      pen.fillRect(left + (square % columns) * cell, above + below + Math.floor(square / columns) * cell, cell - gap, cell - gap);
    });
    pen.globalAlpha = 1;
    const here = pages.indexOf(chosen);
    pen.strokeStyle = "#fff";
    pen.lineWidth = 2;
    pen.strokeRect(left + (here % columns) * cell - 2, above + below + Math.floor(here / columns) * cell - 2, cell - gap + 4, cell - gap + 4);
  });
}

async function show(page) {
  canvas.setAttribute("aria-busy", "true");
  try {
    for (const [name, end] of [["without", page.without], ["with", page.with]]) {
      const key = `${page.block}-${name}`;
      if (end !== "same" && !clips.has(key)) clips.set(key, await loadClip(`guard/clips/${key}.gz`, control));
    }
  } catch {
    $("intro").textContent = "That recording did not load. Try another.";
    return;
  } finally {
    canvas.setAttribute("aria-busy", "false");
  }
  chosen = page;
  began = performance.now();
  $("intro").textContent = story(page);
  history.replaceState(null, "", `#${page.block}`);
}

function frame(now) {
  if (chosen) paint(now);
  requestAnimationFrame(frame);
}

function next(move) {
  const filmed = pages.filter((page) => page.filmed);
  show(filmed[(filmed.indexOf(chosen) + move + filmed.length) % filmed.length]);
}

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
  try {
    const [found, drawn] = await Promise.all([fetch("guard/guard.json").then((answer) => (answer.ok ? answer.json() : Promise.reject(new Error(answer.status)))), loadClip("guard/clips/control.gz")]);
    [pages, control] = [found.pages, drawn];
  } catch {
    $("intro").textContent = "The recordings did not load. Reload the page to try again.";
    return;
  }
  await Promise.race([document.fonts.ready, new Promise((done) => setTimeout(done, 1500))]);
  const named = (hash) => pages.find((page) => page.filmed && `#${page.block}` === hash);
  await show(named(location.hash) ?? pages.find((page) => page.first) ?? pages.find((page) => page.filmed));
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
