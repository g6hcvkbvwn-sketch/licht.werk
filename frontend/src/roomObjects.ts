import type { Point, RoomMapState, Surface, Zone } from "./api";

type Box = { kind: "box"; name: string; min: Point; max: Point };
type Sphere = { kind: "sphere"; name: string; center: Point; radius: number };
export type RoomObject = Box | Sphere;

const axes = ["x", "y", "z"] as const;
const surfaces: Record<Surface, { normal: "x" | "y" | "z"; far: boolean; length: "x" | "y"; width: "y" | "z" }> = {
  floor: { normal: "z", far: false, length: "x", width: "y" },
  ceiling: { normal: "z", far: true, length: "x", width: "y" },
  booth_wall: { normal: "y", far: false, length: "x", width: "z" },
  far_wall: { normal: "y", far: true, length: "x", width: "z" },
  left_wall: { normal: "x", far: false, length: "y", width: "z" },
  right_wall: { normal: "x", far: true, length: "y", width: "z" },
};

export function zoneBox(zone: Zone, room: { width: number; depth: number; height: number }): Box {
  const { normal, far, length, width } = surfaces[zone.surface];
  const size = { x: room.width, y: room.depth, z: room.height };
  const min: Point = { x: 0, y: 0, z: 0 };
  const max: Point = { x: 0, y: 0, z: 0 };
  min[length] = zone.corner[length];
  max[length] = min[length] + zone.length;
  min[width] = zone.corner[width];
  max[width] = min[width] + zone.width;
  min[normal] = far ? size[normal] - (zone.thickness ?? 0) : 0;
  max[normal] = far ? size[normal] : (zone.thickness ?? 0);
  return { kind: "box", name: zone.name, min, max };
}

export function roomObjects(state: RoomMapState): RoomObject[] {
  const height = state.height;
  const objects: RoomObject[] = height === null ? [] : state.zones
    .filter(zone => (zone.thickness ?? 0) > 0)
    .map(zone => zoneBox(zone, { width: state.width, depth: state.depth, height }));
  for (const target of state.targets) {
    if (!target.object || target.x === null || target.y === null || target.z === null) continue;
    const center = { x: target.x, y: target.y, z: target.z };
    const radius = target.object.size / 2;
    if (target.object.shape === "sphere") objects.push({ kind: "sphere", name: target.name, center, radius });
    else objects.push({
      kind: "box", name: target.name,
      min: { x: center.x - radius, y: center.y - radius, z: center.z - radius },
      max: { x: center.x + radius, y: center.y + radius, z: center.z + radius },
    });
  }
  return objects;
}

function intersection(origin: Point, direction: Point, object: RoomObject): number | null {
  if (object.kind === "sphere") {
    const offset = { x: origin.x - object.center.x, y: origin.y - object.center.y, z: origin.z - object.center.z };
    const a = axes.reduce((sum, axis) => sum + direction[axis] ** 2, 0);
    if (a < 1e-18) return null;
    const b = 2 * axes.reduce((sum, axis) => sum + offset[axis] * direction[axis], 0);
    const c = axes.reduce((sum, axis) => sum + offset[axis] ** 2, 0) - object.radius ** 2;
    const discriminant = b * b - 4 * a * c;
    if (discriminant < 0) return null;
    const root = Math.sqrt(discriminant);
    const entry = (-b - root) / (2 * a);
    const exit = (-b + root) / (2 * a);
    return entry > 1e-9 ? entry : exit > 1e-9 ? exit : null;
  }
  let entry = -Infinity, exit = Infinity;
  for (const axis of axes) {
    if (Math.abs(direction[axis]) < 1e-12) {
      if (origin[axis] < object.min[axis] || origin[axis] > object.max[axis]) return null;
      continue;
    }
    const a = (object.min[axis] - origin[axis]) / direction[axis];
    const b = (object.max[axis] - origin[axis]) / direction[axis];
    entry = Math.max(entry, Math.min(a, b));
    exit = Math.min(exit, Math.max(a, b));
  }
  if (entry > exit) return null;
  return entry > 1e-9 ? entry : exit > 1e-9 && Number.isFinite(exit) ? exit : null;
}

export function objectHit(origin: Point, hit: Point, objects: RoomObject[]): Point {
  const direction = { x: hit.x - origin.x, y: hit.y - origin.y, z: hit.z - origin.z };
  let nearest = 1;
  for (const object of objects) {
    const t = intersection(origin, direction, object);
    if (t !== null && t < nearest) nearest = t;
  }
  return { x: origin.x + direction.x * nearest, y: origin.y + direction.y * nearest, z: origin.z + direction.z * nearest };
}
