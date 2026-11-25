import { expect, test } from "vitest";
import { fitPhotoRect } from "../src/ui/compare.js";

test("landscape canvas: photo fits the height, centred", () =>
  expect(fitPhotoRect(1600, 900, 4 / 3)).toEqual({ left: 200, top: 0, width: 1200, height: 900 }));
test("portrait canvas: photo overflows both sides equally", () =>
  expect(fitPhotoRect(400, 800, 1.5)).toEqual({ left: -400, top: 0, width: 1200, height: 800 }));
