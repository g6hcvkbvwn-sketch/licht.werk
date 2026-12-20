import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const require = createRequire(import.meta.url);
function load(file, dependencies = {}) {
  const source = readFileSync(new URL(`../src/${file}`, import.meta.url), "utf8");
  const code = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const context = { exports: {}, require: name => dependencies[name] ?? require(name) };
  vm.runInNewContext(code, context);
  return context.exports;
}
const display = load("monitorDisplay.ts");
const projection = load("roomProjection.ts");
const objects = load("roomObjects.ts");
const roomModule = load("Room3D.tsx", {
  "./api": { getXTouchCamera: async () => ({ latest: 0, commands: [] }) },
  "./monitorDisplay": display,
  "./roomProjection": projection,
  "./roomObjects": objects,
});
const Room3D = roomModule.default;
const renderRoom = props => renderToStaticMarkup(React.createElement(roomModule.RoomCameraProvider, null, React.createElement(Room3D, props)));

const fixture = {
  id: "moving-head-1", name: "Head 1", kind: "head", enabled: true,
  origin: { x: 1, y: 1, z: 2 }, live_hit: { x: 2, y: 2, z: 0 },
  preview_hit: { x: 3, y: 2, z: 0 },
  live: [1, 0, 0], preview: [0, 0, 1],
  live_ring: [], preview_ring: [[0, 1, 0]],
  live_strobe_hz: null, preview_strobe_hz: null,
  live_ring_strobe_hz: null, preview_ring_strobe_hz: null,
  live_haze: null, preview_haze: null, guard_reason: null,
};
const state = { width: 5, depth: 4, height: 3, preview_active: false, fixtures: [fixture], zones: [], targets: [] };

test("monitor switches between live and preview output", () => {
  const live = renderRoom({ state });
  const preview = renderRoom({ state: { ...state, preview_active: true } });
  assert.match(live, /Live 3D room monitor/);
  assert.match(live, /rgb\(255,0,0\)/);
  assert.doesNotMatch(live, /ring output/);
  assert.match(preview, /Preview 3D room monitor/);
  assert.match(preview, /rgb\(0,0,255\)/);
  assert.match(preview, /preview ring output/);
});

test("dark output does not draw a beam", () => {
  const dark = { ...fixture, live: [0, 0, 0] };
  const html = renderRoom({ state: { ...state, fixtures: [dark] } });
  assert.doesNotMatch(html, /class="room3d-beam"/);
});

test("beam connects the fixture to its hit without a detached marker or intensity label", () => {
  const html = renderRoom({ state });
  assert.match(html, /class="room3d-beam"/);
  assert.match(html, /<linearGradient/);
  assert.doesNotMatch(html, /<ellipse/);
  assert.doesNotMatch(html, /100%/);
  assert.match(html, /class="room3d-label">M1<\/text>/);
  const points = html.match(/class="room3d-beam"[\s\S]*?<polygon points="([^"]+)"/)?.[1];
  assert.ok(points);
  const [start, left, right] = points.split(" ").map(pair => pair.split(",").map(Number));
  const origin = projection.projectRoomPoint(fixture.origin, 5, 4, 3, projection.DEFAULT_CAMERA);
  const hit = projection.projectRoomPoint(fixture.live_hit, 5, 4, 3, projection.DEFAULT_CAMERA);
  assert.ok(Math.abs(start[0] - origin.x) < 1e-9 && Math.abs(start[1] - origin.y) < 1e-9);
  assert.ok(Math.abs((left[0] + right[0]) / 2 - hit.x) < 1e-9);
  assert.ok(Math.abs((left[1] + right[1]) / 2 - hit.y) < 1e-9);
});

test("fixture names remain distinct when fixtures share a position", () => {
  const second = { ...fixture, id: "moving-head-2", name: "Head 2" };
  const html = renderRoom({ state: { ...state, fixtures: [fixture, second] } });
  const label = name => html.match(new RegExp(`<text x="([^"]+)" y="([^"]+)"[^>]*class="room3d-label">${name}</text>`));
  assert.ok(label("M1"));
  assert.ok(label("M2"));
  assert.notDeepEqual(label("M1").slice(1), label("M2").slice(1));
});

test("default view matches room coordinate orientation and a full orbit returns to it", () => {
  const { projectRoomPoint, DEFAULT_CAMERA } = projection;
  const screen = (x, y, angle = 0, zoom = 1) =>
    projectRoomPoint({ x, y, z: 0 }, 5, 4, 3, { ...DEFAULT_CAMERA, angle, zoom });
  assert.ok(screen(0, 0).x < screen(5, 0).x, "DJ's left is shown on the left");
  assert.ok(screen(2.5, 0).y > screen(2.5, 4).y, "booth is below the far wall");
  assert.ok(Math.abs(screen(1, 2).x - screen(1, 2, 2 * Math.PI).x) < 1e-9);
  assert.ok(Math.abs(screen(1, 2, 0, 2).x - 160) > Math.abs(screen(1, 2).x - 160));
});

test("haze direction is fixed in room coordinates across camera rotation", () => {
  const origin = { x: 1, y: 1, z: 1 };
  const end = projection.hazeEndpoint(origin, { x: 3, y: 1, z: 1 }, 5, 4);
  assert.ok(end.x > origin.x);
  assert.equal(end.y, origin.y);
  assert.equal(end.z, origin.z);
  assert.equal(projection.hazeEndpoint(origin, origin, 5, 4), null);
  const screen = (p, angle) => projection.projectRoomPoint(p, 5, 4, 3, { ...projection.DEFAULT_CAMERA, angle });
  assert.ok(screen(end, 0).x > screen(origin, 0).x);
  assert.ok(screen(end, Math.PI).x < screen(origin, Math.PI).x);
});

test("wash uses a diffuse fading volume without a surface hit marker", () => {
  const wash = { ...fixture, id: "led-bar-1", kind: "wash" };
  const html = renderRoom({ state: { ...state, fixtures: [wash] } });
  assert.match(html, /Schematic diffuse wash/);
  assert.match(html, /radialGradient/);
  assert.equal((html.match(/<ellipse/g) ?? []).length, 8);
});

test("haze requires an aim before showing a plume", () => {
  const haze = { ...fixture, id: "hazer-1", kind: "haze", aim: null,
    live: null, live_hit: null, live_haze: { pump: 0.8, fan: 0.5 } };
  const render = f => renderRoom({ state: { ...state, fixtures: [f] } });
  assert.doesNotMatch(render(haze), /room3d-haze/);
  assert.match(render({ ...haze, aim: { x: 4, y: 1, z: 2 } }), /--haze-dx:/);
});

test("zone extrusion follows all six room surfaces and zero thickness stays on the surface", () => {
  const surfaces = [
    ["floor", { x: 1, y: 1 }, "z", 0, 0.5],
    ["ceiling", { x: 1, y: 1 }, "z", 2.5, 3],
    ["booth_wall", { x: 1, z: 1 }, "y", 0, 0.5],
    ["far_wall", { x: 1, z: 1 }, "y", 3.5, 4],
    ["left_wall", { y: 1, z: 1 }, "x", 0, 0.5],
    ["right_wall", { y: 1, z: 1 }, "x", 4.5, 5],
  ];
  for (const [surface, corner, normal, min, max] of surfaces) {
    const zone = { name: surface, surface, corner, length: 1, width: 1, thickness: 0.5 };
    const box = objects.zoneBox(zone, { width: 5, depth: 4, height: 3 });
    assert.equal(box.min[normal], min);
    assert.equal(box.max[normal], max);
    const flat = objects.zoneBox({ ...zone, thickness: 0 }, { width: 5, depth: 4, height: 3 });
    assert.equal(flat.min[normal], flat.max[normal]);
  }
});

test("first intersection handles boxes, spheres, overlap, misses and origins inside", () => {
  const origin = { x: 0, y: 1, z: 1 }, hit = { x: 5, y: 1, z: 1 };
  const box = { kind: "box", name: "box", min: { x: 3, y: 0, z: 0 }, max: { x: 4, y: 2, z: 2 } };
  const sphere = { kind: "sphere", name: "sphere", center: { x: 2, y: 1, z: 1 }, radius: 0.5 };
  assert.equal(objects.objectHit(origin, hit, [box, sphere]).x, 1.5);
  assert.equal(objects.objectHit(origin, hit, [box]).x, 3);
  assert.equal(objects.objectHit({ x: 3.5, y: 1, z: 1 }, hit, [box]).x, 4);
  assert.equal(objects.objectHit({ x: 0, y: 3, z: 1 }, { x: 5, y: 3, z: 1 }, [box, sphere]).x, 5);
  assert.equal(objects.objectHit(origin, { x: 1, y: 1, z: 1 }, [box, sphere]).x, 1);
});

test("hidden objects still shorten beams and flat zones do not obstruct", () => {
  const zone = { id: "z", name: "Zone", surface: "floor", corner: { x: 0, y: 0 }, length: 2, width: 2, thickness: 0 };
  const target = { id: "t", name: "Ball", x: 1.5, y: 1.5, z: 1, object: { shape: "sphere", size: 1 } };
  const data = { ...state, zones: [zone], targets: [target] };
  const shown = renderRoom({ state: data });
  const hidden = renderRoom({ state: data, showObjects: false });
  assert.match(shown, /<title>Ball<\/title>/);
  assert.doesNotMatch(hidden, /<title>Ball<\/title>/);
  assert.equal(objects.roomObjects(data).length, 1);
  const beamPoints = html => html.match(/class="room3d-beam"[\s\S]*?<polygon points="([^"]+)"/)?.[1];
  assert.ok(beamPoints(hidden));
  assert.equal(beamPoints(shown), beamPoints(hidden));
  assert.notEqual(beamPoints(hidden), beamPoints(renderRoom({ state })));
});
