// Every keyboard binding in one place (KeyboardEvent.code values). Help text and toolbar tooltips read from here.

// Held keys, polled every frame while walking or flying.
export const MOVE = {
  forward: ["KeyW", "ArrowUp"],
  back: ["KeyS", "ArrowDown"],
  left: ["KeyA", "ArrowLeft"],
  right: ["KeyD", "ArrowRight"],
  sprint: ["ShiftLeft", "ShiftRight"],
  flyUp: ["Space"],
  flyDown: ["KeyC"],
};

// One-shot shortcuts, active in the same context as MOVE.
export const ACTIONS = {
  tour: "KeyT",
  outline: "KeyO",
  plan: "KeyP",
  compare: "KeyV", // V for "versus": real photo vs 3D twin
  minimap: "KeyM",
  game: "KeyG",
  fly: "KeyF",
  reset: "KeyR",
  bob: "KeyB",
  help: "KeyH",
  close: "Escape", // closes the floor plan, then the place card, then ends the route
  search: "Slash", // M1: focus the search box
  labels: "KeyL", // M1: place labels on/off
  rooms: "KeyN", // M1: room and zone outlines (a floor click then selects a room)
};

// Inside the search box / result list (typing never reaches MOVE or ACTIONS).
export const LIST = { next: ["ArrowDown"], prev: ["ArrowUp"], pick: ["Enter", "NumpadEnter"], close: ["Escape"] };

// Only while the compare view is open (walking is paused then, so arrows are free).
export const COMPARE = { next: "ArrowRight", prev: "ArrowLeft", exit: "Escape" };

// Keys bound to more than one action within one context: [{ code, actions }].
/** @param {...Record<string, string | string[]>} contexts @returns {{ code: string, actions: string[] }[]} */
export function duplicateKeys(...contexts) {
  const out = [];
  for (const ctx of contexts) {
    const owners = new Map();
    for (const [action, codes] of Object.entries(ctx)) {
      for (const code of [codes].flat()) owners.set(code, [...(owners.get(code) ?? []), action]);
    }
    for (const [code, actions] of owners) if (actions.length > 1) out.push({ code, actions });
  }
  return out;
}

/** @param {string} code */
export const keyLabel = (code) => (code === "Slash" ? "/" : code.replace(/^Key/, ""));
