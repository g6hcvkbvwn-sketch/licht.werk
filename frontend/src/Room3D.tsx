import { createContext, useContext, useEffect, useId, useRef, useState, type CSSProperties,
  type Dispatch, type PointerEvent, type ReactNode, type SetStateAction } from "react";
import { getXTouchCamera, type MapFixture, type Point, type RoomMapState } from "./api";
import { boostedLevel, shortName } from "./monitorDisplay";
import { DEFAULT_CAMERA, hazeEndpoint, projectRoomPoint, type Camera } from "./roomProjection";
import { objectHit, roomObjects, zoneBox, type RoomObject } from "./roomObjects";

function colour(rgb: [number, number, number] | null): string {
  const max = rgb ? Math.max(...rgb) : 0;
  if (!rgb || max <= 0.001) return "#323943";
  const gain = boostedLevel(max) / max;
  return `rgb(${rgb.map(value => Math.round(Math.min(1, value * gain) * 255)).join(",")})`;
}

const CameraContext = createContext<[Camera, Dispatch<SetStateAction<Camera>>] | null>(null);

export function RoomCameraProvider({ children }: { children: ReactNode }) {
  const camera = useState(DEFAULT_CAMERA);
  return <CameraContext.Provider value={camera}>{children}</CameraContext.Provider>;
}

export default function Room3D({ state, draft, showObjects = true }: {
  state: RoomMapState;
  draft?: { id: string; origin: Point | null; aim: Point | null };
  showObjects?: boolean;
}) {
  const cameraState = useContext(CameraContext);
  if (!cameraState) throw new Error("Room3D requires RoomCameraProvider.");
  const [camera, setCamera] = cameraState;
  const drag = useRef<{ x: number; y: number; angle: number; elevation: number } | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const gradientPrefix = useId().replace(/:/g, "");
  const zoomBy = (factor: number) => setCamera(value => ({
    ...value, zoom: Math.min(3, Math.max(0.5, value.zoom * factor)),
  }));
  const lastCameraCommand = useRef<number | null>(null);
  useEffect(() => {
    let stopped = false;
    const load = async () => {
      try {
        const result = await getXTouchCamera(lastCameraCommand.current);
        if (stopped) return;
        if (lastCameraCommand.current !== null) {
          for (const command of result.commands) {
            setCamera(current => {
              switch (command.action) {
                case "left": return { ...current, angle: current.angle - 0.08 * command.steps };
                case "right": return { ...current, angle: current.angle + 0.08 * command.steps };
                case "up": return {
                  ...current,
                  elevation: Math.min(1.45, current.elevation + 0.06 * command.steps),
                };
                case "down": return {
                  ...current,
                  elevation: Math.max(0.2, current.elevation - 0.06 * command.steps),
                };
                case "zoom": return {
                  ...current,
                  zoom: Math.min(
                    3,
                    Math.max(0.5, current.zoom * Math.pow(1.12, command.steps)),
                  ),
                };
              }
            });
          }
        }
        lastCameraCommand.current = result.latest;
      } catch {
        // Camera hardware is optional; mouse and touch controls remain available.
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), 100);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [setCamera]);
  useEffect(() => {
    const element = svg.current;
    if (!element) return;
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      zoomBy(event.deltaY < 0 ? 1.12 : 1 / 1.12);
    };
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  }, []);
  const height = state.height ?? 2.5;
  const project = (point: Point) => projectRoomPoint(point, state.width, state.depth, height, camera);
  const p = (point: Point) => {
    const { x, y } = project(point);
    return `${x},${y}`;
  };
  const corner = (x: number, y: number, z: number): Point => ({ x, y, z });
  const floor = [
    corner(0, 0, 0), corner(state.width, 0, 0),
    corner(state.width, state.depth, 0), corner(0, state.depth, 0),
  ];
  const ceiling = floor.map(point => ({ ...point, z: height }));
  const objects = roomObjects(state);
  const surfaceZones = state.height === null ? [] : state.zones.filter(zone => !(zone.thickness ?? 0))
    .map(zone => zoneBox(zone, { width: state.width, depth: state.depth, height }));
  const mode = state.preview_active ? "preview" : "live";
  const ordered = [...state.fixtures].sort((a, b) => {
    const depth = (f: MapFixture) => f.origin
      ? (f.origin.x - state.width / 2) * Math.sin(camera.angle) + (f.origin.y - state.depth / 2) * Math.cos(camera.angle)
      : 0;
    return depth(b) - depth(a);
  });
  const positions = ordered.flatMap(f => {
    const origin = draft?.id === f.id && draft.origin ? draft.origin : f.origin;
    return origin ? [{ fixture: f, point: project(origin) }] : [];
  });
  const labels = new Map<string, { x: number; y: number }>();
  const occupied: { left: number; right: number; top: number; bottom: number }[] = [];
  const offsets = [[0, 19], [0, -16], [20, 4], [-20, 4], [20, 19], [-20, 19], [0, 32], [0, -29]];
  for (const { fixture: f, point } of positions) {
    const halfWidth = Math.max(6, shortName(f).length * 3.5);
    const placement = offsets.map(([x, y]) => ({
      x, y,
      box: { left: point.x + x - halfWidth, right: point.x + x + halfWidth,
        top: point.y + y - 10, bottom: point.y + y + 2 },
    })).find(({ box }) =>
      box.left >= 0 && box.right <= 320 && box.top >= 0 && box.bottom <= 240
      && !occupied.some(other => box.left < other.right && box.right > other.left
        && box.top < other.bottom && box.bottom > other.top)
      && !positions.some(({ point: other }) => box.left < other.x + 9 && box.right > other.x - 9
        && box.top < other.y + 9 && box.bottom > other.y - 9),
    );
    if (placement) {
      labels.set(f.id, { x: placement.x, y: placement.y });
      occupied.push(placement.box);
    }
  }
  const onDown = (event: PointerEvent<SVGSVGElement>) => {
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { x: event.clientX, y: event.clientY, angle: camera.angle, elevation: camera.elevation };
  };
  const onMove = (event: PointerEvent<SVGSVGElement>) => {
    const start = drag.current;
    if (start) setCamera(value => ({
      ...value,
      angle: start.angle + (event.clientX - start.x) * 0.01,
      elevation: Math.max(0.2, Math.min(1.45, start.elevation + (event.clientY - start.y) * 0.008)),
    }));
  };
  const beam = (origin: Point, hit: Point, color: string, id: string, test = false) => {
    const start = project(origin);
    const end = project(hit);
    const dx = end.x - start.x;
    const dy = end.y - start.y;
    const length = Math.hypot(dx, dy) || 1;
    const width = 8 * camera.zoom;
    const wx = -dy / length * width;
    const wy = dx / length * width;
    const gradient = `${gradientPrefix}-${id}`;
    return <g className={test ? "room3d-beam room3d-test-beam" : "room3d-beam"}>
      <defs><linearGradient id={gradient} gradientUnits="userSpaceOnUse"
        x1={end.x - wx} y1={end.y - wy} x2={end.x + wx} y2={end.y + wy}>
        <stop offset="0" stopColor={color} stopOpacity="0" />
        <stop offset="0.35" stopColor={color} stopOpacity="0.18" />
        <stop offset="0.5" stopColor={color} stopOpacity="0.48" />
        <stop offset="0.65" stopColor={color} stopOpacity="0.18" />
        <stop offset="1" stopColor={color} stopOpacity="0" />
      </linearGradient></defs>
      <polygon points={`${start.x},${start.y} ${end.x + wx},${end.y + wy} ${end.x - wx},${end.y - wy}`}
        fill={`url(#${gradient})`} stroke={test ? color : "none"} strokeOpacity={test ? 0.5 : 0} />
    </g>;
  };
  const drawObject = (object: RoomObject, key: string) => {
    if (object.kind === "sphere") {
      const center = project(object.center);
      const edge = project({
        ...object.center,
        x: object.center.x + object.radius * Math.cos(camera.angle),
        y: object.center.y - object.radius * Math.sin(camera.angle),
      });
      return <circle key={key} cx={center.x} cy={center.y} r={Math.hypot(edge.x - center.x, edge.y - center.y)}
        className="room3d-object"><title>{object.name}</title></circle>;
    }
    const { min, max } = object;
    const vertices = [
      corner(min.x, min.y, min.z), corner(max.x, min.y, min.z),
      corner(max.x, max.y, min.z), corner(min.x, max.y, min.z),
      corner(min.x, min.y, max.z), corner(max.x, min.y, max.z),
      corner(max.x, max.y, max.z), corner(min.x, max.y, max.z),
    ];
    const faces = min.z === max.z ? [[0, 1, 2, 3]]
      : min.y === max.y ? [[0, 1, 5, 4]] : min.x === max.x ? [[0, 3, 7, 4]]
      : [[0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]];
    return <g key={key} className="room3d-object"><title>{object.name}</title>
      {faces.map((face, i) => <polygon key={i} points={face.map(index => p(vertices[index])).join(" ")} />)}
    </g>;
  };
  const wash = (origin: Point, hit: Point, color: string, id: string) => {
    const start = project(origin);
    const end = project(hit);
    const gradient = `${gradientPrefix}-${id}-wash`;
    return <g aria-label="Schematic diffuse wash">
      <defs><radialGradient id={gradient}>
        <stop offset="0" stopColor={color} stopOpacity="0.5" />
        <stop offset="1" stopColor={color} stopOpacity="0" />
      </radialGradient></defs>
      {Array.from({ length: 8 }, (_, i) => {
        const t = (i + 1) / 9;
        const radius = (8 + 22 * t) * camera.zoom;
        return <ellipse key={i} cx={start.x + (end.x - start.x) * t}
          cy={start.y + (end.y - start.y) * t} rx={radius} ry={radius * 0.7}
          fill={`url(#${gradient})`} opacity={0.8 * (1 - 0.7 * t)} />;
      })}
    </g>;
  };
  const fixture = (f: MapFixture) => {
    if (!f.origin) return null;
    const origin = draft?.id === f.id && draft.origin ? draft.origin : f.origin;
    const pos = project(origin);
    const rgb = mode === "live" ? f.live : f.preview;
    const surfaceHit = mode === "live" ? f.live_hit : f.preview_hit;
    const hit = surfaceHit ? objectHit(origin, surfaceHit, objects) : null;
    const ring = mode === "live" ? f.live_ring : f.preview_ring;
    const hz = mode === "live" ? f.live_strobe_hz : f.preview_strobe_hz;
    const ringHz = mode === "live" ? f.live_ring_strobe_hz : f.preview_ring_strobe_hz;
    const haze = mode === "live" ? f.live_haze : f.preview_haze;
    const aim = draft?.id === f.id ? draft.aim : f.aim;
    const plumeEnd = f.kind === "haze" && aim ? hazeEndpoint(origin, aim, state.width, state.depth) : null;
    const output = colour(rgb);
    const lit = rgb !== null && Math.max(...rgb) > 0.001;
    const strobe = (rate: number | null) => rate ? {
      className: "map-strobe",
      style: { animationDuration: `${1 / Math.min(rate, 8)}s` },
    } : {};
    return <g key={f.id}>
      {lit && hit && <g {...strobe(hz)}>{f.kind === "wash" ? wash(origin, hit, output, f.id) : beam(origin, hit, output, `fixture-${f.id}-beam`)}</g>}
      {f.kind === "haze" && plumeEnd && haze && haze.pump > 0 && <g opacity={Math.min(1, haze.pump)}
        transform={`translate(${pos.x} ${pos.y})`} className="room3d-haze">
        {Array.from({ length: 12 }, (_, i) => {
          const end = project(plumeEnd);
          const dx = end.x - pos.x;
          const dy = end.y - pos.y;
          const duration = 4 / Math.max(haze.fan, 0.1);
          const spread = ((i % 3) - 1) * 0.25;
          return <circle key={i} cx="0" cy="0" r={12 * camera.zoom} style={{
            "--haze-duration": `${duration}s`,
            "--haze-play-state": haze.fan > 0 ? "running" : "paused",
            "--haze-delay": `${-duration * i / 12}s`,
            "--haze-dx": `${dx - dy * spread}px`,
            "--haze-dy": `${dy + dx * spread}px`,
          } as CSSProperties} />;
        })}
        <title>Commanded haze illustration; not a physical fog prediction.</title>
      </g>}
      <g transform={`translate(${pos.x} ${pos.y})`}>
        <title>{`${f.name} — ${mode}${f.guard_reason ? `\n${f.guard_reason}` : ""}`}</title>
        <g {...strobe(hz)}>
          {f.kind === "wash"
            ? <rect x="-7" y="-3" width="14" height="6" rx="1" fill={output} stroke="#b3bfca" />
            : <circle r="5" fill={output} stroke="#b3bfca" />}
        </g>
        {ring.length > 0 && <g {...strobe(ringHz)} aria-label={`${f.name} ${mode} ring output`}>
          {ring.length === 1 ? <circle r="8" fill="none" stroke={colour(ring[0])} strokeWidth="3" /> : ring.map((segment, i) => {
            const a = i * Math.PI * 2 / ring.length - Math.PI / 2;
            return <circle key={i} cx={Math.cos(a) * 8} cy={Math.sin(a) * 8} r="2" fill={colour(segment)} />;
          })}
        </g>}
        <text x={labels.get(f.id)?.x ?? 0} y={labels.get(f.id)?.y ?? 19}
          textAnchor="middle" className="room3d-label">{shortName(f)}</text>
        {hz && <text x="0" y="-13" textAnchor="middle" className="room3d-label">{hz < 10 ? hz.toFixed(1) : Math.round(hz)} Hz</text>}
      </g>
    </g>;
  };
  return <div className="room3d-wrap">
    <svg ref={svg} viewBox="0 0 320 240" className="room3d" role="img"
      aria-label={`${mode === "live" ? "Live" : "Preview"} 3D room monitor. Drag to orbit, scroll to zoom.`}
      onPointerDown={onDown} onPointerMove={onMove} onPointerUp={() => { drag.current = null; }}
      onPointerCancel={() => { drag.current = null; }}>
      <polygon points={floor.map(p).join(" ")} className="room3d-floor" />
      <polygon points={ceiling.map(p).join(" ")} className="room3d-ceiling" />
      {floor.map((point, i) => <line key={i} x1={project(point).x} y1={project(point).y}
        x2={project(ceiling[i]).x} y2={project(ceiling[i]).y} className="room3d-edge" />)}
      <text x={project(corner(state.width / 2, 0, 0)).x} y={project(corner(state.width / 2, 0, 0)).y + 13}
        textAnchor="middle" className="room3d-caption">DJ BOOTH</text>
      {showObjects && [...surfaceZones, ...objects].map((object, i) => drawObject(object, String(i)))}
      {ordered.map(fixture)}
      {draft?.origin && draft.aim && beam(draft.origin, objectHit(draft.origin, draft.aim, objects), "#ffcb63", "draft-beam", true)}
    </svg>
    <div className="room3d-camera-controls">
      <button type="button" className="map-edit" aria-label="Zoom out" onClick={() => zoomBy(1 / 1.25)}>−</button>
      <button type="button" className="map-edit" aria-label="Zoom in" onClick={() => zoomBy(1.25)}>+</button>
      <button type="button" className="map-edit" onClick={() => setCamera(DEFAULT_CAMERA)}>Reset view</button>
    </div>
  </div>;
}
