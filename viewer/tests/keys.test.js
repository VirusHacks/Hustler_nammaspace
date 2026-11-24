import { readdirSync, readFileSync } from "node:fs";
import { expect, test } from "vitest";
import { ACTIONS, COMPARE, MOVE, duplicateKeys, keyLabel } from "../src/controls/keys.js";

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");

test("no key is bound to two actions while walking", () => expect(duplicateKeys({ ...MOVE, ...ACTIONS })).toEqual([]));
test("no key is bound to two actions in the compare view", () => expect(duplicateKeys(COMPARE)).toEqual([]));
test("the duplicate check catches a clash", () =>
  expect(duplicateKeys({ flyDown: ["KeyC"], compare: "KeyC" })).toEqual([{ code: "KeyC", actions: ["flyDown", "compare"] }]));

test("the desktop help card shows every shortcut", () => {
  const help = read("../index.html");
  for (const code of Object.values(ACTIONS).filter((c) => c !== "Escape")) {
    expect(help, code).toContain(`<kbd>${keyLabel(code)}</kbd>`);
  }
  expect(help).toContain(`<kbd>Space</kbd> up, <kbd>${keyLabel(MOVE.flyDown[0])}</kbd> down`);
});

test("key codes are only spelled out in keys.js", () => {
  // Recurses into src/<group>/ (since M0.1 the sources live in subfolders; a flat scan would check nothing).
  const files = readdirSync(new URL("../src/", import.meta.url), { recursive: true })
    .map(String).filter((f) => f.endsWith(".js") && !f.endsWith("keys.js"));
  expect(files.length).toBeGreaterThan(20);
  for (const file of files) {
    expect(read(`../src/${file}`), file).not.toMatch(/"(Key[A-Z]|Space|Slash|Shift(Left|Right)|Arrow\w+)"/);
  }
});
