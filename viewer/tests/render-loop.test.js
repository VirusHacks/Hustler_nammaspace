import { expect, test } from "vitest";
import { createFpsMeter, createFrameStats, createRenderGate, naturalFov } from "../src/rendering/render-loop.js";

test("natural FOV targets ~90° horizontal", () => {
  expect(naturalFov(16 / 9)).toBeCloseTo(58.7, 1);
  expect(naturalFov(0.46)).toBe(90);
  expect(naturalFov(2.33)).toBe(50);
});
test("renders while moving, settles, then idles", () => {
  const gate = createRenderGate(30);
  expect(gate.shouldRender("a")).toBe(true);
  for (let i = 0; i < 30; i++) expect(gate.shouldRender("a")).toBe(true);
  expect(gate.shouldRender("a")).toBe(false);
  expect(gate.shouldRender("a", true)).toBe(true);
  expect(gate.shouldRender("b")).toBe(true);
});

test("fps meter ignores idle gaps from render-on-demand", () => {
  const meter = createFpsMeter();
  let t = 0;
  for (let i = 0; i < 30; i++) meter.tick((t += 16.7));
  t += 2000; // idle: nothing rendered for 2 s
  let fps = 0;
  for (let i = 0; i < 30; i++) fps = meter.tick((t += 16.7));
  expect(fps).toBeGreaterThan(55);
});

test("frame stats: median / p5 FPS from frame times, idle gaps excluded", () => {
  const stats = createFrameStats();
  expect(stats.summary().frames).toBe(0);
  let t = 0;
  stats.tick(t);
  for (let i = 0; i < 90; i++) stats.tick((t += 16));
  for (let i = 0; i < 10; i++) stats.tick((t += 40)); // 10 slow frames
  t += 3000; // render-on-demand idle: not a frame time
  stats.tick(t);
  const s = stats.summary();
  expect(s.frames).toBe(100);
  expect(s.idleGaps).toBe(1);
  expect(s.medianFps).toBeCloseTo(62.5, 5);
  expect(s.lowFps).toBeCloseTo(25, 5); // p95 interval = 40 ms
  expect(s.maxMs).toBe(40);
  expect(s.histogram["<=16.7"]).toBe(90);
  expect(s.histogram["<=50"]).toBe(10);
  stats.reset();
  expect(stats.summary().frames).toBe(0);
});
