import { expect, test } from "vitest";
import { parseViewBox, viewBoxToWorld } from "../src/ui/plan-view.js";
import { near } from "./helpers.js";

const vb = { x: 0, y: 0, width: 10, height: 5 };
test("parses an SVG viewBox", () => expect(parseViewBox("-1.1 -1.1 7.2 6.2")).toEqual({ x: -1.1, y: -1.1, width: 7.2, height: 6.2 }));
test("maps a click in a matching rect", () =>
  near(viewBoxToWorld(vb, { left: 0, top: 0, width: 1000, height: 500 }, 500, 250), { x: 5, z: 2.5 }));
test("accounts for letterboxing (xMidYMid meet)", () =>
  near(viewBoxToWorld(vb, { left: 0, top: 0, width: 1000, height: 1000 }, 500, 250), { x: 5, z: 0 }));
