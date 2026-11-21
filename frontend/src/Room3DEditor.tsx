import { useEffect, useRef, useState, type PointerEvent } from "react";
import { getHeads, getRoomMap, removeFromMap, saveHead, saveMapGeometry, type MapFixture, type Point, type RoomMapState } from "./api";

type Fields = { x: string; y: string; z: string };
const empty: Fields = { x: "", y: "", z: "" };
const fields = (point: Point | null): Fields => point
  ? { x: String(point.x), y: String(point.y), z: String(point.z) } : empty;
const point = (value: Fields): Point | null => {
  if (Object.values(value).some(v => v.trim() === "" || !Number.isFinite(Number(v)))) return null;
  return { x: Number(value.x), y: Number(value.y), z: Number(value.z) };
};

export default function Room3DEditor({ state, onState, onDraft }: {
  state: RoomMapState;
  onState: (state: RoomMapState) => void;
  onDraft: (draft: { id: string; origin: Point | null; aim: Point | null } | undefined) => void;
}) {
  const [selected, setSelected] = useState("");
  const [position, setPosition] = useState<Fields>(empty);
  const [aim, setAim] = useState<Fields>(empty);
  const [tool, setTool] = useState<"position" | "aim">("position");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const svg = useRef<SVGSVGElement>(null);
  const elevation = useRef<SVGSVGElement>(null);
  const fixture = state.fixtures.find(f => f.id === selected);
  const origin = point(position);
  const target = point(fixture?.kind === "haze" ? { ...aim, z: position.z } : aim);
  useEffect(() => {
    onDraft(fixture ? { id: fixture.id, origin, aim: fixture.kind === "head" ? null : target } : undefined);
  }, [fixture?.id, fixture?.kind, position, aim, onDraft]);

  const select = (f: MapFixture) => {
    setSelected(f.id);
    setPosition(f.origin ? fields(f.origin) : {
      x: f.x === null ? "" : String(f.x), y: f.y === null ? "" : String(f.y), z: "",
    });
    setAim(fields(f.aim));
    setTool("position");
    setError("");
  };
  const place = (event: PointerEvent<SVGSVGElement>) => {
    if (!fixture || !svg.current) return;
    const matrix = svg.current.getScreenCTM();
    if (!matrix) return;
    const pos = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    const x = String(Math.round(Math.min(state.width, Math.max(0, pos.x)) * 100) / 100);
    const y = String(Math.round(Math.min(state.depth, Math.max(0, state.depth - pos.y)) * 100) / 100);
    if (tool === "position") setPosition(value => ({ ...value, x, y }));
    else setAim(value => ({ ...value, x, y }));
  };
  const placeElevation = (event: PointerEvent<SVGSVGElement>) => {
    if (!fixture || !elevation.current || state.height === null) return;
    const matrix = elevation.current.getScreenCTM();
    if (!matrix) return;
    const pos = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    const x = String(Math.round(Math.min(state.width, Math.max(0, pos.x)) * 100) / 100);
    const z = String(Math.round(Math.min(state.height, Math.max(0, state.height - pos.y)) * 100) / 100);
    if (tool === "position") setPosition(value => ({ ...value, x, z }));
    else setAim(value => ({ ...value, x, z }));
  };
  const save = async () => {
    if (!fixture || !origin || state.height === null) {
      setError("Enter all three position coordinates and measure the room first.");
      return;
    }
    const inside = (p: Point) => p.x >= 0 && p.x <= state.width && p.y >= 0 &&
      p.y <= state.depth && p.z >= 0 && p.z <= (state.height ?? 0);
    if (!inside(origin) || (target && !inside(target))) {
      setError("Position and aim must be inside the room.");
      return;
    }
    if (fixture.kind !== "head" && !target) {
      setError(fixture.kind === "haze" ? "Enter the haze direction X and Y or use the aim tool." : "Enter all three aim coordinates or use the aim tool.");
      return;
    }
    if (fixture.kind === "haze" && target && target.x === origin.x && target.y === origin.y) {
      setError("The haze direction must point away from the fixture.");
      return;
    }
    if (fixture.kind === "head") {
      if (state.preview_active) {
        setError("Finish Preview before changing a moving-head mounting position.");
        return;
      }
      if (!window.confirm("Changing a moving head's actual mounting position changes aiming and beam protection and can immediately affect real output. Confirm the measured position, use blackout, and check calibration before operating real fixtures. Save this change?")) return;
    }
    setSaving(true);
    setError("");
    try {
      if (fixture.kind === "head") {
        const head = (await getHeads()).find(h => h.id === fixture.id);
        if (!head) throw new Error("Moving-head setup is unavailable.");
        await saveHead(fixture.id, { ...head.setup, position: origin });
        onState(await getRoomMap());
      } else {
        onState(await saveMapGeometry(fixture.id, origin, target));
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };
  const remove = async () => {
    if (!fixture || !window.confirm(`Remove ${fixture.name}'s map position and aim?`)) return;
    setSaving(true);
    setError("");
    try {
      onState(await removeFromMap(fixture.id));
      setSelected("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };
  const values = (label: string, value: Fields, setValue: (fields: Fields) => void, horizontalOnly = false) =>
    <fieldset className="room3d-fields">
      <legend>{label}</legend>
      {(["x", "y", "z"] as const).filter(axis => !horizontalOnly || axis !== "z").map(axis => <label key={axis}>{axis.toUpperCase()}
        <input type="number" step="0.01" min="0" value={value[axis]}
          onChange={event => setValue({ ...value, [axis]: event.target.value })} />
      </label>)}
      <span>metres</span>
    </fieldset>;
  return <section className="room3d-editor">
    <p>Choose a fixture, then click or drag in the top and front views. The yellow test beam is display-only; coordinates can also be edited below.</p>
    <div className="map-chips">{state.fixtures.map(f => <button type="button" key={f.id}
      className={`map-chip ${selected === f.id ? "chosen" : ""}`} onClick={() => select(f)}>{f.name}</button>)}</div>
    {fixture && <>
      <div className="room3d-tools">
        <button type="button" className={tool === "position" ? "active" : ""} onClick={() => setTool("position")}>Place fixture</button>
        {fixture.kind !== "head" &&
          <button type="button" className={tool === "aim" ? "active" : ""} onClick={() => setTool("aim")}>
            {fixture.kind === "haze" ? "Aim haze direction" : "Aim test beam"}
          </button>}
      </div>
      <strong>Top view (X / Y)</strong>
      <svg ref={svg} className="room3d-plan" viewBox={`0 0 ${state.width} ${state.depth}`}
        role="img" aria-label="Top-down fixture placement and aim editor"
        onPointerDown={event => { event.currentTarget.setPointerCapture(event.pointerId); place(event); }}
        onPointerMove={event => { if (event.buttons) place(event); }}>
        <rect width={state.width} height={state.depth} fill="#121d28" stroke="#698094" strokeWidth="0.03" />
        {origin && target && fixture.kind !== "head" && <line x1={origin.x} y1={state.depth - origin.y}
          x2={target.x} y2={state.depth - target.y} stroke="#ffcb63" strokeWidth="0.04" />}
        {state.fixtures.map(f => {
          const x = f.id === selected && position.x !== "" ? Number(position.x) : f.origin?.x ?? f.x;
          const y = f.id === selected && position.y !== "" ? Number(position.y) : f.origin?.y ?? f.y;
          return x === null || y === null || x === undefined || y === undefined ? null
            : <circle key={f.id} cx={x} cy={state.depth - y} r="0.10"
              fill={f.id === selected ? "#ffcb63" : "#8295a5"} />;
        })}
        {target && fixture.kind !== "head" && <circle cx={target.x} cy={state.depth - target.y} r="0.10" fill="#ffcb63" />}
      </svg>
      {state.height !== null && <><strong>Front view (X / Z)</strong><svg ref={elevation} className="room3d-plan room3d-elevation"
        viewBox={`0 0 ${state.width} ${state.height}`} role="img" aria-label="Front view height editor"
        onPointerDown={event => { if (tool !== "aim" || fixture.kind !== "haze") { event.currentTarget.setPointerCapture(event.pointerId); placeElevation(event); } }}
        onPointerMove={event => { if (event.buttons && (tool !== "aim" || fixture.kind !== "haze")) placeElevation(event); }}>
        <rect width={state.width} height={state.height} fill="#121d28" stroke="#698094" strokeWidth="0.03" />
        {origin && target && fixture.kind !== "head" && <line x1={origin.x} y1={state.height - origin.z}
          x2={target.x} y2={state.height - target.z} stroke="#ffcb63" strokeWidth="0.04" />}
        {origin && <circle cx={origin.x} cy={state.height - origin.z} r="0.10" fill="#ffcb63" />}
        {target && fixture.kind !== "head" && <circle cx={target.x} cy={state.height - target.z} r="0.10" fill="#ffcb63" />}
      </svg></>}
      {values("Fixture position", position, setPosition)}
      {fixture.kind !== "head" && values(fixture.kind === "haze" ? "Haze direction" : "Aim point", aim, setAim, fixture.kind === "haze")}
      {fixture.kind === "head" && <p className="error">Saving changes actual aiming and beam protection and can immediately affect real output. Use blackout; check mounting and calibration before real use.</p>}
      <button type="button" disabled={saving} onClick={() => void save()}>{saving ? "Saving…" : "Save position and aim"}</button>
      {fixture.kind !== "head" && (fixture.x !== null || fixture.y !== null) &&
        <button type="button" disabled={saving} onClick={() => void remove()}>Remove from map</button>}
      {error && <p className="error" role="alert">{error}</p>}
    </>}
  </section>;
}
