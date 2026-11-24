// Keyboard and mouse state. Yaw convention: camera looks down -Z at yaw 0; +yaw turns left.
import { MOVE } from "./keys.js";

const PITCH_LIMIT = 1.4835; // 85°
const { forward: FORWARD, back: BACK, left: LEFT, right: RIGHT } = MOVE;

// Typing into a text field (search, editor) must never move the player or fire shortcuts.
export const isEditableTarget = (t) =>
  !!t && (t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName));

export function createKeyState(target = globalThis.window, doc = globalThis.document) {
  const pressed = new Set();
  const clear = () => pressed.clear();
  const down = (e) => {
    if (!isEditableTarget(e.target)) pressed.add(e.code);
  };
  const focusIn = (e) => {
    if (isEditableTarget(e.target)) clear(); // a held W must not keep walking while you type
  };
  const up = (e) => pressed.delete(e.code);
  // keyup never arrives after alt-tab or Esc, so drop everything when focus or pointer lock is lost.
  const lockChange = () => {
    if (!doc.pointerLockElement) clear();
  };
  target.addEventListener("keydown", down);
  target.addEventListener("keyup", up);
  target.addEventListener("blur", clear);
  target.addEventListener("focusin", focusIn);
  doc?.addEventListener("pointerlockchange", lockChange);
  const dispose = () => {
    target.removeEventListener("keydown", down);
    target.removeEventListener("keyup", up);
    target.removeEventListener("blur", clear);
    target.removeEventListener("focusin", focusIn);
    doc?.removeEventListener("pointerlockchange", lockChange);
  };
  return { pressed, clear, dispose };
}

const any = (pressed, codes) => (codes.some((c) => pressed.has(c)) ? 1 : 0);
const MOVEMENT = [...FORWARD, ...BACK, ...LEFT, ...RIGHT];

export const hasMovementKey = (pressed) => MOVEMENT.some((c) => pressed.has(c));

export function moveVector(pressed, yaw) {
  const f = any(pressed, FORWARD) - any(pressed, BACK);
  const s = any(pressed, RIGHT) - any(pressed, LEFT);
  const x = f * -Math.sin(yaw) + s * Math.cos(yaw);
  const z = f * -Math.cos(yaw) - s * Math.sin(yaw);
  const len = Math.hypot(x, z);
  return len > 0 ? { x: x / len, z: z / len } : { x: 0, z: 0 };
}

// Analog stick input (fwd/strafe in [-1, 1]) to a world direction whose length is the push strength.
export function analogMove(fwd, strafe, yaw) {
  let x = fwd * -Math.sin(yaw) + strafe * Math.cos(yaw);
  let z = fwd * -Math.cos(yaw) - strafe * Math.sin(yaw);
  const len = Math.hypot(x, z);
  if (len > 1) [x, z] = [x / len, z / len];
  return { x, z };
}

export function applyMouseLook(state, dx, dy, sens = 0.002) {
  state.yaw -= dx * sens;
  state.pitch = Math.max(-PITCH_LIMIT, Math.min(PITCH_LIMIT, state.pitch - dy * sens));
}
