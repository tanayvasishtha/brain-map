// Reads what runner/clips.py packs: gzip over frames of 256 RGB colours and then
// 320 x 200 colour numbers, each frame XORed with the control's frame of that tic.
export const WIDTH = 320;
export const HEIGHT = 200;
const COLOURS = 768;
const FRAME = COLOURS + WIDTH * HEIGHT;
const TILE = { width: WIDTH / 4, height: HEIGHT / 4 };

async function unzip(asked) {
  const answer = await asked;
  if (!answer.ok) throw new Error(`${answer.url}: ${answer.status}`);
  return new Uint8Array(await new Response(answer.body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer());
}

// The undamaged recording, handed over while it still arrives: `first` is called as soon
// as one frame is here, and the wall can be drawn from that.
export async function streamClip(url, first) {
  const answer = await fetch(url);
  if (!answer.ok) throw new Error(`${url}: ${answer.status}`);
  const reader = answer.body.pipeThrough(new DecompressionStream("gzip")).getReader();
  const frames = new Map();
  const [head, record] = [4, 4 + FRAME];
  let bytes = new Uint8Array(head);
  let [filled, count] = [0, 0];
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (let from = 0; from < value.length; ) {
      const part = value.subarray(from, from + bytes.length - filled);
      bytes.set(part, filled);
      filled += part.length;
      from += part.length;
      if (filled < bytes.length) break;
      const number = new DataView(bytes.buffer).getUint32(0, true);
      if (!count) count = number;
      else frames.set(number, bytes.subarray(4));
      if (frames.size === 1) first(frames);
      bytes = new Uint8Array(record);
      filled = 0;
    }
  }
  if (frames.size !== count) throw new Error(`${url}: ${frames.size} of ${count} frames`);
  return frames;
}

export async function loadClip(url, control) {
  const bytes = await unzip(fetch(url));
  const view = new DataView(bytes.buffer);
  const frames = new Map();
  for (let index = 0, count = view.getUint32(0, true); index < count; index++) {
    const at = 4 + index * (4 + FRAME);
    const tic = view.getUint32(at, true);
    const frame = bytes.subarray(at + 4, at + 4 + FRAME);
    const whole = control?.get(tic);
    if (whole) {
      // Four bytes at a time: every frame starts on a multiple of four.
      const [mine, theirs] = [frame, whole].map((part) => new Uint32Array(part.buffer, part.byteOffset, FRAME / 4));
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

// One sheet with the last picture of every copy that changed, written in one go.
export async function loadWall(answer, tints) {
  const bytes = await unzip(answer);
  const record = COLOURS + TILE.width * TILE.height;
  const across = Math.max(1, Math.ceil(Math.sqrt(tints.length)));
  const { canvas: sheet, pen, image } = screen(across * TILE.width, Math.max(1, Math.ceil(tints.length / across)) * TILE.height);
  const out = new Uint32Array(image.data.buffer);
  const places = tints.map((tint, index) => {
    const mixed = colours(bytes.subarray(index * record, index * record + COLOURS), tint);
    const [left, top] = [(index % across) * TILE.width, Math.floor(index / across) * TILE.height];
    let from = index * record + COLOURS;
    for (let row = 0; row < TILE.height; row++) {
      let to = (top + row) * sheet.width + left;
      for (let column = 0; column < TILE.width; column++) out[to++] = mixed[bytes[from++]];
    }
    return [left, top, TILE.width, TILE.height];
  });
  pen.putImageData(image, 0, 0);
  return { sheet, places };
}
