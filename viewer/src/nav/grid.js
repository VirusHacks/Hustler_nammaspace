// Walkability grid: row-major, 1 = walkable. Pixel (col,row) centre is at
// x = originX + (col+0.5)*cellSize, z = originZ + (row+0.5)*cellSize.

export function createGrid(meta, walkable) {
  const { cellSize, originX, originZ, width, height } = meta;
  const worldToCell = (x, z) => ({
    col: Math.floor((x - originX) / cellSize),
    row: Math.floor((z - originZ) / cellSize),
  });
  const cellToWorld = (col, row) => ({
    x: originX + (col + 0.5) * cellSize,
    z: originZ + (row + 0.5) * cellSize,
  });
  const isWalkable = (x, z) => {
    const { col, row } = worldToCell(x, z);
    return col >= 0 && col < width && row >= 0 && row < height && walkable[row * width + col] === 1;
  };
  const grid = { meta, walkable, worldToCell, cellToWorld, isWalkable };
  return attachHeights(grid, null, null);
}

/**
 * M7: attach the height field (height.png values, H-1 decode) and the stair areas to a grid. Without them the grid
 * stays flat (floorAt = 0, every step allowed): legacy scenes are unchanged.
 */
export function attachHeights(grid, values, heightMeta, stairs = null, params = {}) {
  const { width, height, cellSize } = grid.meta;
  const p = { maxRise: 0.18, riseWindow: 0.3, ...params };
  const hm = heightMeta ?? { origin: 0, step: 0.02 };
  const cellIndex = (x, z) => {
    const { col, row } = grid.worldToCell(x, z);
    return col >= 0 && col < width && row >= 0 && row < height ? row * width + col : -1;
  };
  grid.heightValues = values;
  grid.heightMeta = hm;
  grid.stairs = stairs ?? new Uint8Array(width * height);
  /** Floor height (m) under (x, z); 0 outside the grid or on a flat scene. */
  grid.floorAt = (x, z) => {
    const i = cellIndex(x, z);
    return values && i >= 0 ? hm.origin + values[i] * hm.step : 0;
  };
  /** H-3 / H-4 for a move between the cells under two positions (the A* edge rule, astar.js stepAllowed). */
  grid.stepOk = (x0, z0, x1, z1) => {
    if (!values) return true;
    const a = cellIndex(x0, z0), b = cellIndex(x1, z1);
    if (a < 0 || b < 0 || a === b) return true;
    const ac = a % width, ar = (a - ac) / width, bc = b % width, br = (b - bc) / width;
    const length = Math.hypot(bc - ac, br - ar) * cellSize;
    const dh = Math.abs(values[b] - values[a]) * hm.step;
    if (grid.stairs[a] === 1 && grid.stairs[b] === 1) return dh <= p.maxRise + 1e-9;
    return dh <= (p.maxRise * length) / p.riseWindow + 1e-9;
  };
  return grid;
}

/** Load height.png (8-bit, same size as the grid) into raw values. */
export async function loadHeightValues(meta, heightMeta, baseUrl) {
  const image = new Image();
  image.src = baseUrl + heightMeta.url;
  await image.decode();
  if (image.width !== meta.width || image.height !== meta.height) throw new Error("height.png size does not match the grid");
  const canvas = document.createElement("canvas");
  canvas.width = meta.width;
  canvas.height = meta.height;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(image, 0, 0);
  const data = ctx.getImageData(0, 0, meta.width, meta.height).data;
  const values = new Uint8Array(meta.width * meta.height);
  for (let i = 0; i < values.length; i++) values[i] = data[i * 4];
  return values;
}

export function gridFromImageData(meta, imageData) {
  const walkable = new Uint8Array(meta.width * meta.height);
  for (let i = 0; i < walkable.length; i++) walkable[i] = imageData.data[i * 4] > 127 ? 1 : 0;
  return createGrid(meta, walkable);
}

export async function loadGrid(meta, baseUrl) {
  const image = new Image();
  image.src = baseUrl + meta.url;
  await image.decode();
  const canvas = document.createElement("canvas");
  canvas.width = meta.width;
  canvas.height = meta.height;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(image, 0, 0);
  const grid = gridFromImageData(meta, ctx.getImageData(0, 0, meta.width, meta.height));
  grid.image = image; // reused by the minimap
  return grid;
}
