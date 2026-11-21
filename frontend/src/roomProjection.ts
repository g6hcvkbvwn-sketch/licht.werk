import type { Point } from "./api";

export interface Camera {
  angle: number;
  elevation: number;
  zoom: number;
}

export const DEFAULT_CAMERA: Camera = { angle: 0, elevation: 0.6, zoom: 1 };

export function projectRoomPoint(
  point: Point, width: number, depth: number, height: number, camera: Camera,
): { x: number; y: number } {
  const x = point.x - width / 2;
  const y = point.y - depth / 2;
  const horizontal = x * Math.cos(camera.angle) - y * Math.sin(camera.angle);
  const distance = x * Math.sin(camera.angle) + y * Math.cos(camera.angle);
  const scale = 200 * camera.zoom / Math.max(width, depth, height * 2);
  return {
    x: 160 + horizontal * scale,
    y: 120 - (distance * Math.sin(camera.elevation) + (point.z - height / 2) * Math.cos(camera.elevation)) * scale,
  };
}

export function hazeEndpoint(origin: Point, aim: Point, width: number, depth: number): Point | null {
  const dx = aim.x - origin.x;
  const dy = aim.y - origin.y;
  const length = Math.hypot(dx, dy);
  if (length < 1e-9) return null;
  const x = dx / length;
  const y = dy / length;
  const xLimit = x > 0 ? (width - origin.x) / x : x < 0 ? -origin.x / x : Infinity;
  const yLimit = y > 0 ? (depth - origin.y) / y : y < 0 ? -origin.y / y : Infinity;
  const distance = Math.min(width, depth) * 0.45;
  const travel = Math.max(0, Math.min(distance, xLimit, yLimit));
  return { x: origin.x + x * travel, y: origin.y + y * travel, z: origin.z };
}
