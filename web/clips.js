// Reads what runner/clips.py packs. A damaged copy: gzip over frames of 256 RGB colours and then
// 320 x 200 colour numbers, each frame XORed with the control's frame of that tic. The control: woven.
export const WIDTH = 320;
export const HEIGHT = 200;
const COLOURS = 768;
const FRAME = COLOURS + WIDTH * HEIGHT;
const TILE = { width: WIDTH / 4, height: HEIGHT / 4 };

// A file can get lost on the way: two more tries, and then it is time to say so.
export async function patient(get) {
  for (const pause of [500, 1500]) {
    try {
      return await get();
    } catch {
      await new Promise((done) => setTimeout(done, pause));
    }
  }
  return get();
}

async function unzip(asked) {
  const answer = await asked;
  if (!answer.ok) throw new Error(`${answer.url}: ${answer.status}`);
  return new Uint8Array(await new Response(answer.body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer());
}

// The undamaged recording, handed over while it still arrives: `more` is called for the first
// frame, which comes alone, and then for every eight.
export async function streamClip(url, more) {
  const answer = await fetch(url);
  if (!answer.ok) throw new Error(`${url}: ${answer.status}`);
  const reader = answer.body.pipeThrough(new DecompressionStream("gzip")).getReader();
  const frames = new Map();
  let bytes = new Uint8Array(4);
  let [filled, count, group] = [0, 0, 0];
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (let from = 0; from < value.length; ) {
      const part = value.subarray(from, from + bytes.length - filled);
      bytes.set(part, filled);
      filled += part.length;
      from += part.length;
      if (filled < bytes.length) break;
      if (!count) count = new DataView(bytes.buffer).getUint32(0, true);
      else {
        unweave(bytes, group, frames);
        more(frames);
      }
      group = frames.size ? Math.min(8, count - frames.size) : 1;
      if (!group) break;
      bytes = new Uint8Array(group * (4 + FRAME));
      filled = 0;
    }
  }
  if (!count || frames.size !== count) throw new Error(`${url}: ${frames.size} of ${count} frames`);
  return frames;
}

// The same column of neighbouring frames lies side by side, because that packs smaller.
function unweave(bytes, many, frames) {
  const view = new DataView(bytes.buffer);
  const pixels = many * (4 + COLOURS);
  for (let place = 0; place < many; place++) {
    const frame = new Uint8Array(FRAME);
    frame.set(bytes.subarray(many * 4 + place * COLOURS, many * 4 + (place + 1) * COLOURS));
    for (let column = 0; column < WIDTH; column++) {
      let from = pixels + (column * many + place) * HEIGHT;
      for (let to = COLOURS + column; to < FRAME; to += WIDTH) frame[to] = bytes[from++];
    }
    frames.set(view.getUint32(place * 4, true), frame);
  }
}

// `whole` is the undamaged recording, or the promise of it.
export async function loadClip(url, whole) {
  const [bytes, control] = await Promise.all([unzip(fetch(url)), whole]);
  const view = new DataView(bytes.buffer);
  const frames = new Map();
  for (let index = 0, count = view.getUint32(0, true); index < count; index++) {
    const at = 4 + index * (4 + FRAME);
    const tic = view.getUint32(at, true);
    const frame = bytes.subarray(at + 4, at + 4 + FRAME);
    const calm = control.get(tic);
    if (calm) {
      // Four bytes at a time: every frame starts on a multiple of four.
      const [mine, theirs] = [frame, calm].map((part) => new Uint32Array(part.buffer, part.byteOffset, FRAME / 4));
      for (let word = 0; word < mine.length; word++) mine[word] ^= theirs[word];
    }
    frames.set(tic, frame);
  }
  return frames;
}

// A tint maps brightness onto a ramp between two colours, so a tile keeps its picture.
export function ramp([from, to]) {
  const table = new Uint8Array(256 * 3);
  for (let level = 0; level < 256; level++)
    for (let part = 0; part < 3; part++) table[level * 3 + part] = from[part] + ((to[part] - from[part]) * level) / 255;
  return table;
}

// Doom is dark: this lifts the middle so that a tinted tile still reads from afar.
const LIFT = Uint8Array.from({ length: 256 }, (_, level) => Math.round(255 * (level / 255) ** 0.72));

function colours(frame, tint) {
  const mixed = new Uint32Array(256);
  for (let index = 0; index < 256; index++) {
    let red = frame[index * 3];
    let green = frame[index * 3 + 1];
    let blue = frame[index * 3 + 2];
    if (tint) {
      const level = LIFT[Math.round(red * 0.3 + green * 0.59 + blue * 0.11)] * 3;
      red = tint[level];
      green = tint[level + 1];
      blue = tint[level + 2];
    }
    mixed[index] = 0xff000000 | (blue << 16) | (green << 8) | red;
  }
  return mixed;
}

export function screen(width = WIDTH, height = HEIGHT) {
  const canvas = new OffscreenCanvas(width, height);
  const pen = canvas.getContext("2d");
  return { canvas, pen, image: pen.createImageData(width, height) };
}

export function draw(target, frame, tint, against) {
  const mixed = colours(frame, tint);
  const out = new Uint32Array(target.image.data.buffer);
  if (against) {
    const other = colours(against);
    for (let at = 0; at < out.length; at++) {
      const pixel = mixed[frame[COLOURS + at]];
      out[at] = pixel === other[against[COLOURS + at]] ? 0xff22100d : pixel;
    }
  } else {
    for (let at = 0; at < out.length; at++) out[at] = mixed[frame[COLOURS + at]];
  }
  target.pen.putImageData(target.image, 0, 0);
}

// One sheet with the last picture of every copy that changed, written in one go. Many ended on
// the same picture, and the file holds each once: the numbers of the pictures come first.
export async function loadWall(answer, tints) {
  const bytes = await unzip(answer);
  const numbers = new Uint16Array(bytes.buffer, 0, tints.length);
  const record = COLOURS + TILE.width * TILE.height;
  // A picture in one tint is on the sheet once too.
  const drawn = new Map();
  const names = new Map();
  const keys = tints.map((tint, index) => {
    const key = `${numbers[index]} ${names.get(tint) ?? names.set(tint, names.size).get(tint)}`;
    if (!drawn.has(key)) drawn.set(key, { number: numbers[index], tint });
    return key;
  });
  const across = Math.max(1, Math.ceil(Math.sqrt(drawn.size)));
  const { canvas: sheet, pen, image } = screen(across * TILE.width, Math.max(1, Math.ceil(drawn.size / across)) * TILE.height);
  const out = new Uint32Array(image.data.buffer);
  [...drawn.values()].forEach((tile, index) => {
    const start = tints.length * 2 + tile.number * record;
    const mixed = colours(bytes.subarray(start, start + COLOURS), tile.tint);
    const [left, top] = [(index % across) * TILE.width, Math.floor(index / across) * TILE.height];
    let from = start + COLOURS;
    for (let row = 0; row < TILE.height; row++) {
      let to = (top + row) * sheet.width + left;
      for (let column = 0; column < TILE.width; column++) out[to++] = mixed[bytes[from++]];
    }
    tile.place = [left, top, TILE.width, TILE.height];
  });
  pen.putImageData(image, 0, 0);
  return { sheet, places: keys.map((key) => drawn.get(key).place) };
}
