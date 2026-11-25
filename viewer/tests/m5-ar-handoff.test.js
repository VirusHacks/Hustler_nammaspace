// M5-A web -> AR handoff: deep-link builder and parser (shared fixture with the app), when phones offer it, and the
// place card's "Navigate in AR" action. AR guidance itself is M8; nothing here pretends to navigate.
import { readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";
import { DeepLinkError, buildDeepLink, createArHandoff, isIOS, parseDeepLink } from "../src/ui/ar-handoff.js";
import { createInfoCard } from "../src/ui/info-card.js";

const FIX = JSON.parse(readFileSync(new URL("../../shared/fixtures/contracts/deep-links.json", import.meta.url), "utf8"));
const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1";
const IPAD = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15";
const ANDROID = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36";
const HASH = "4ac93cc93bc8edc4cdfad99d92e0748172e477685d324ee4ab92b80f3e92f42b";
const VERSIONED = { name: "campus", path: "campus/v2/", versioned: true, version: 2, active: true, contentHash: HASH, channel: /** @type {const} */ ("production") };

describe("shared deep-link fixture", () => {
  test.each(FIX.build.map((/** @type {any} */ c) => [JSON.stringify(c.input), c]))("build %s", (_n, c) => {
    if (c.error) {
      expect(() => buildDeepLink(c.input)).toThrow(DeepLinkError);
      try { buildDeepLink(c.input); } catch (e) { expect(/** @type {DeepLinkError} */ (e).code).toBe(c.error); }
    } else expect(buildDeepLink(c.input)).toBe(c.url);
  });
  test.each(FIX.parse.map((/** @type {any} */ c) => [c.url, c]))("parse %s", (_n, c) => {
    let got;
    try { got = parseDeepLink(c.url); } catch (e) { got = { error: /** @type {DeepLinkError} */ (e).code }; }
    expect(got).toEqual(c.error ? { error: c.error } : c.expect);
  });
  test("every built link parses back to the same destination", () => {
    for (const c of FIX.build.filter((/** @type {any} */ c) => !c.error)) {
      const p = parseDeepLink(c.url);
      expect(p).toEqual({ scene: c.input.scene, poi: c.input.poi, version: c.input.version ?? null, contentHash: c.input.contentHash ?? null });
    }
  });
});

describe("when the handoff is offered", () => {
  const base = { touch: true, ua: IPHONE, touchPoints: 5, resolved: VERSIONED, cfg: { ar: { zones: [] } } };
  test("iPhone and iPad on a versioned scene; never desktop, Android or legacy scenes", () => {
    expect(createArHandoff(base)).not.toBeNull();
    expect(isIOS(IPAD, 5)).toBe(true);
    expect(isIOS(IPAD, 0)).toBe(false); // a real Mac
    expect(createArHandoff({ ...base, touch: false })).toBeNull();
    expect(createArHandoff({ ...base, ua: ANDROID })).toBeNull();
    expect(createArHandoff({ ...base, resolved: { name: "legacy_room", path: "legacy_room/", versioned: false } })).toBeNull();
  });
  test("the link pins the exact version and content hash this page shows", () => {
    const h = /** @type {NonNullable<ReturnType<typeof createArHandoff>>} */ (createArHandoff(base));
    expect(h.link("main-hall")).toBe(`nammacapture://navigate?scene=campus&poi=main-hall&v=2&hash=${HASH}`);
    expect(h.link("Bad Id")).toBeNull();
    expect(h.note).toContain("iPhone app required");
  });
  test("missing AR metadata is stated, not hidden", () => {
    const h = /** @type {NonNullable<ReturnType<typeof createArHandoff>>} */ (createArHandoff({ ...base, cfg: {} }));
    expect(h.note).toContain("no AR data");
    expect(h.link("main-hall")).toContain("poi=main-hall");
  });
});

describe("place card", () => {
  const fakeRoot = () => {
    const el = /** @type {any} */ ({ innerHTML: "", classList: { remove() {}, add() {} }, setAttribute() {}, addEventListener() {}, replaceChildren() {} });
    return el;
  };
  const data = { id: "main-hall", title: "Main hall", subtitle: "Room", aliases: [], reachable: true };
  test("shows Navigate in AR (escaped) next to Go here only when a link is given", () => {
    const root = fakeRoot();
    const card = createInfoCard(root, { onGo() {}, onClose() {} });
    card.show(data);
    expect(root.innerHTML).not.toContain("Navigate in AR");
    card.show({ ...data, ar: { href: `nammacapture://navigate?scene=campus&poi=main-hall&v=2&hash=${HASH}`, note: "Opens <app>" } });
    expect(root.innerHTML).toContain(`<a class="ar-link" href="nammacapture://navigate?scene=campus&amp;poi=main-hall&amp;v=2&amp;hash=${HASH}">Navigate in AR</a>`);
    expect(root.innerHTML).toContain("Opens &lt;app&gt;");
    expect(root.innerHTML).toContain("Go here");
  });
});
