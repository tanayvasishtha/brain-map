// What a machine was given when it read 2,000 blocks of its disk: each square is one block of the trial in runner/disk.py.
const $ = (id) => document.getElementById(id);
const COLOURS = { right: [93, 100, 143], wrong: [255, 122, 26], mended: [67, 197, 158], refused: [255, 200, 61] };
const SWEEP = 1100;
const canvas = $("wall");
const pen = canvas.getContext("2d");
const many = (value) => value.toLocaleString("en");

let sides; // stock virtax, and virtax with the change
let step = 0;
let began = -Infinity;

/** A number from 0 to 1 for each block, with no pattern to it. */
function odd(block) {
  let mixed = Math.imul(block + 1, 0x9e3779b1);
  mixed = Math.imul(mixed ^ (mixed >>> 15), 0x85ebca77);
  return ((mixed ^ (mixed >>> 13)) >>> 0) / 2 ** 32;
}

/** What each block is at each step, for one side. */
function steps({ hits, reads, pool }) {
  const [first, second, pooled, both] = [hits.first, hits.second, hits.pool, hits.both].map((list) => new Set(list));
  const all = (of) => Array.from({ length: reads.before.length }, (_, block) => of(block));
  const hurt = (before, hit) => all((block) => (hit.has(block) ? "wrong" : before[block]));
  const given = (read, ...hits) => all((block) => (read[block] === "w" ? "wrong" : read[block] === "e" ? "refused" : hits.some((hit) => hit.has(block)) ? "mended" : "right"));
  const one = given(reads.damaged, first);
  // A restart is not harmless to damage: virtax reads back what it wrote last, and checks that.
  const again = all((block) => (first.has(block) ? (reads.restarted[block] === "w" ? "wrong" : "mended") : "right"));
  const two = given(reads.restarted, first, second);
  const hidden = hurt(two, pooled);
  const three = given(reads.patrolled, first, second, pooled);
  return [
    all(() => "right"),
    hurt(all(() => "right"), first),
    one,
    hurt(again, second),
    two,
    hidden,
    all((block) => (pooled.has(block) && pool[block] === "r" ? "mended" : hidden[block])),
    hurt(three, pooled),
    three,
    hurt(three, both),
    given(reads.both, first, second, pooled),
  ];
}

// What the button does next, what just happened, and whether the squares are what the machine read.
const STORY = [
  ["Damage 500 blocks", () => `One virtax disk holds ${many(sides[0].steps[0].length)} known blocks. The server keeps them, and the pool keeps a second copy.`],
  ["Let the machine read", () => "One bit is flipped in each of 500 blocks, in the server's copy. The pool's copy is still good."],
  ["Restart, damage 500 more", () => "virtax keeps a checksum with each write, and its reads do not check it. With the change they do, and the good copy comes from the pool.", true],
  ["Let the machine read", () => "The storage server was started again. virtax checks its newest writes then, and took the first 500 from the pool by itself. Now 500 others are damaged."],
  ["Damage 250 in the pool", () => "So virtax checks after a stop, and not when a machine reads. The change does both.", true],
  ["Wait for the patrol", () => "Now the damage is in the pool's copy only. No machine reads that copy, so nobody would know."],
  ["Damage the server's copy", () => `The change reads the pool in the background. After ${wait()} it had found all 250 and written them there again.`],
  ["Let the machine read", () => "Later the server's copy of the same 250 blocks goes bad too."],
  ["Damage both copies of 100", () => "Stock virtax has no good copy left of them. With the change there is one, because the patrol was there first.", true],
  ["Let the machine read", () => "Last, 100 blocks are damaged in both places at the same moment. No good copy is left."],
  ["Start again", () => "With no good copy, the machine gets an error and not the wrong data.", true],
];

const wait = () => (sides[1].seconds < 90 ? `${sides[1].seconds} seconds` : `${Math.round(sides[1].seconds / 60)} minutes`);

function verdict(side) {
  const now = side.steps[step];
  const count = (kind) => now.filter((state) => state === kind).length;
  if (step === 0) return "All right";
  const [wrong, refused] = [count("wrong"), count("refused")];
  if (!STORY[step][2]) return wrong ? `${many(wrong)} damaged` : "All right again";
  if (!refused && count("mended")) return `${many(wrong)} wrong, ${many(count("mended"))} repaired`;
  return `${many(wrong)} wrong, ${many(refused)} ${refused === 1 ? "error" : "errors"}`;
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
  const stacked = width < height * 1.15;
  const edge = Math.max(16, Math.min(width, height) * 0.045);
  const [wide, high] = stacked ? [width - edge * 2, (height - edge * 3) / 2] : [(width - edge * 3) / 2, height - edge * 2];
  const size = Math.max(15, Math.min(34, Math.min(wide / 15, high / 9)));
  const top = size * 2.9;
  const total = sides[0].steps[0].length;
  let columns = 1;
  let cell = 0;
  for (let tried = 20; tried <= 200; tried++) {
    if (total % tried) continue; // whole rows only
    const fits = Math.min(wide / tried, (high - top) / Math.ceil(total / tried));
    if (fits > cell) [columns, cell] = [tried, fits];
  }
  const gap = Math.max(0.6, cell * 0.12);
  const part = Math.min(1, (now - began) / SWEEP);
  sides.forEach((side, index) => {
    const left = edge + (stacked ? 0 : index * (wide + edge));
    const above = edge + (stacked ? index * (high + edge) : 0);
    pen.textBaseline = "top";
    pen.fillStyle = "#aab0cf";
    pen.font = `600 ${size * 0.62}px "Familjen Grotesk"`;
    pen.fillText(side.name, left, above);
    pen.fillStyle = "#fff";
    pen.font = `700 ${size * 1.25}px "Familjen Grotesk"`;
    pen.fillText(verdict(side), left, above + size * 0.95);
    const [is, was] = [side.steps[step], side.steps[Math.max(0, step - 1)]];
    for (let block = 0; block < total; block++) {
      // A read goes through the disk from its first block to its last.
      const since = part * 1.25 - (block / total);
      const turned = step === 0 || since > 0;
      const state = turned ? is[block] : was[block];
      const fresh = step > 0 && is[block] !== was[block] ? Math.max(0, 1 - Math.abs(since) * 6) : 0;
      const [red, green, blue] = COLOURS[state];
      // No two blocks are quite the same shade, as no two hold the same bytes.
      const shade = state === "right" ? 0.52 + odd(block) * 0.3 : 0.86 + odd(block) * 0.14;
      const lit = (value) => Math.round(value * shade + (255 - value * shade) * fresh * 0.8);
      pen.fillStyle = `rgb(${lit(red)} ${lit(green)} ${lit(blue)})`;
      pen.fillRect(left + (block % columns) * cell, above + top + Math.floor(block / columns) * cell, cell - gap, cell - gap);
    }
  });
}

function show(next) {
  step = next;
  began = matchMedia("(prefers-reduced-motion: reduce)").matches ? -Infinity : performance.now();
  $("break").textContent = STORY[step][0];
  $("intro").textContent = STORY[step][1]();
  requestAnimationFrame(frame);
}

function frame(now) {
  paint(now);
  if (now - began < SWEEP) requestAnimationFrame(frame);
}

async function start() {
  const get = () => fetch("disk.json", { signal: AbortSignal.timeout(8000) }).then((answer) => (answer.ok ? answer.json() : Promise.reject(new Error(answer.status))));
  let found;
  try {
    found = await get().catch(() => new Promise((done) => setTimeout(done, 600)).then(get));
  } catch {
    $("intro").textContent = "The blocks did not load. Reload the page to try again.";
    return;
  }
  sides = [
    { name: "virtax 0.1.30", steps: steps(found.stock) },
    { name: "With the change", steps: steps(found.changed), seconds: found.changed.seconds },
  ];
  // A font that is slow to come must not hold the page back.
  await Promise.race([document.fonts.ready, new Promise((done) => setTimeout(done, 1500))]);
  document.fonts.ready.then(() => requestAnimationFrame(frame));
  $("break").disabled = false;
  $("break").addEventListener("click", () => show((step + 1) % STORY.length));
  new ResizeObserver(() => requestAnimationFrame(frame)).observe(canvas);
  const asked = Number(location.hash.slice(1));
  show(Number.isInteger(asked) && asked > 0 && asked < STORY.length ? asked : 0);
}
start();
