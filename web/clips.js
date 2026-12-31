// Reads what runner/clips.py packs: gzip over frames of 256 RGB colours and then
// 320 x 200 colour numbers, each frame XORed with the control's frame of that tic.
export const WIDTH = 320;
export const HEIGHT = 200;
const COLOURS = 768;
const FRAME = COLOURS + WIDTH * HEIGHT;
const TILE = { width: WIDTH / 4, height: HEIGHT / 4 };

async function unzip(url) {
  const answer = await fetch(url);
  if (!answer.ok) throw new Error(`${url}: ${answer.status}`);
  return new Uint8Array(await new Response(answer.body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer());
}

export async function loadClip(url, control) {
  const bytes = await unzip(url);
  const view = new DataView(bytes.buffer);
  const frames = new Map();
  for (let index = 0, count = view.getUint32(0, true); index < count; index++) {
    const at = 4 + index * (4 + FRAME);
    const tic = view.getUint32(at, true);
    const frame = bytes.subarray(at + 4, at + 4 + FRAME);
    const whole = control?.get(tic);
    if (whole) for (let part = 0; part < FRAME; part++) frame[part] ^= whole[part];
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

function colours(frame, tint) {
  const mixed = new Uint32Array(256);
  for (let index = 0; index < 256; index++) {
    let [red, green, blue] = frame.subarray(index * 3, index * 3 + 3);
    if (tint) {
      // Doom is dark: lift the middle so that a tinted tile still reads from afar.
      const level = Math.round(255 * ((red * 0.3 + green * 0.59 + blue * 0.11) / 255) ** 0.72) * 3;
      [red, green, blue] = tint.subarray(level, level + 3);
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

// One sheet with the last picture of every copy that changed.
export async function loadWall(url, tints) {
  const bytes = await unzip(url);
  const record = COLOURS + TILE.width * TILE.height;
  const across = Math.max(1, Math.ceil(Math.sqrt(tints.length)));
  const sheet = new OffscreenCanvas(across * TILE.width, Math.max(1, Math.ceil(tints.length / across)) * TILE.height);
  const pen = sheet.getContext("2d");
  const tile = screen(TILE.width, TILE.height);
  const places = tints.map((tint, index) => {
    draw(tile, bytes.subarray(index * record, (index + 1) * record), tint);
    const place = [(index % across) * TILE.width, Math.floor(index / across) * TILE.height, TILE.width, TILE.height];
    pen.drawImage(tile.canvas, place[0], place[1]);
    return place;
  });
  return { sheet, places };
}
