import { useCallback, useEffect, useState } from "react";
import { getRoomMap, type Point, type RoomMapState } from "./api";
import Room3D from "./Room3D";
import Room3DEditor from "./Room3DEditor";

type Draft = { id: string; origin: Point | null; aim: Point | null };

export default function RoomMonitor3D({ compact = false }: { compact?: boolean }) {
  const [state, setState] = useState<RoomMapState | null>(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);
  const [enlarged, setEnlarged] = useState(false);
  const [showObjects, setShowObjects] = useState(true);
  const [draft, setDraft] = useState<Draft | undefined>();
  const updateDraft = useCallback((value: Draft | undefined) => setDraft(value), []);
  useEffect(() => {
    let stopped = false;
    const load = async () => {
      try {
        const next = await getRoomMap();
        if (!stopped) { setState(next); setError(""); }
      } catch (e) {
        if (!stopped) setError(e instanceof Error ? e.message : String(e));
      }
    };
    void load();
    const timer = window.setInterval(load, 400);
    return () => { stopped = true; window.clearInterval(timer); };
  }, []);
  if (!state) return <p className="error">{error ? `Room monitor unavailable: ${error}` : "Loading room monitor…"}</p>;
  const missing = state.fixtures.filter(f => !f.origin);
  const missingAim = state.fixtures.filter(f => f.origin && f.kind !== "head" && !f.aim);
  const invalidHaze = state.fixtures.filter(f => f.kind === "haze" && f.origin && f.aim
    && f.origin.x === f.aim.x && f.origin.y === f.aim.y);
  const body = <div className={`room-map room3d-monitor${compact && !enlarged ? " compact" : ""}`}>
    <div className="room-map-head">
      <span className="panel-title">{state.preview_active ? "PREVIEW" : "LIVE"}</span>
      <button type="button" className="map-edit" aria-pressed={showObjects}
        onClick={() => setShowObjects(value => !value)}>{showObjects ? "HIDE OBJECTS" : "SHOW OBJECTS"}</button>
      <button type="button" className="map-edit" onClick={() => { setEditing(!editing); setDraft(undefined); }}>
        {editing ? "DONE" : "EDIT"}
      </button>
      {!enlarged && <button type="button" className="map-edit map-zoom" aria-label="Enlarge room monitor"
        onClick={() => setEnlarged(true)}>⤢</button>}
    </div>
    <Room3D state={state} draft={draft} showObjects={showObjects} />
    {state.fixtures.some(f => f.setup_override) && <p className="error">
      CALIBRATION OVERRIDE active - area blanking bypassed. Disable in Positions after calibration.
    </p>}
    {state.height === null && <p className="muted hint">Room height not measured; displayed height is a placeholder and zones are not drawn.</p>}
    {missing.length > 0 && <div className="room3d-missing">
      <span>{missing.length} fixture{missing.length === 1 ? "" : "s"} need 3D positioning:</span>
      {missing.map(f => {
        const rgb = state.preview_active ? f.preview : f.live;
        const haze = state.preview_active ? f.preview_haze : f.live_haze;
        const ring = state.preview_active ? f.preview_ring : f.live_ring;
        const strobe = state.preview_active ? f.preview_strobe_hz : f.live_strobe_hz;
        const ringStrobe = state.preview_active ? f.preview_ring_strobe_hz : f.live_ring_strobe_hz;
        const swatch = rgb ? `rgb(${rgb.map(value => Math.round(value * 255)).join(",")})` : "#323943";
        return <span key={f.id} title={f.name}><i style={{ background: swatch }} />{f.name} {haze
          ? `pump ${Math.round(haze.pump * 100)}%, fan ${Math.round(haze.fan * 100)}%`
          : strobe ? `${strobe.toFixed(1)} Hz` : ""}
          {ring.length > 0 && <> ring {ring.map((segment, i) => <i key={i}
            style={{ background: `rgb(${segment.map(value => Math.round(value * 255)).join(",")})` }}
            title={`Ring ${i + 1}`} />)}
            {ringStrobe ? ` ${ringStrobe.toFixed(1)} Hz` : ""}</>}
        </span>;
      })}
    </div>}
    {missingAim.length > 0 && <p className="muted hint">Aim not configured: {missingAim.map(f => f.name).join(", ")}.</p>}
    {invalidHaze.length > 0 && <p className="error">Haze direction must point away from the fixture: {invalidHaze.map(f => f.name).join(", ")}.</p>}
    {error && <p className="error" role="alert">Room monitor update failed: {error}</p>}
    {editing && <Room3DEditor state={state} onState={setState} onDraft={updateDraft} />}
  </div>;
  return enlarged
    ? <div className="dialog-backdrop" onClick={() => setEnlarged(false)}>
      <div className="monitor-enlarged" role="dialog" aria-label="Room monitor, enlarged" onClick={event => event.stopPropagation()}>
        {body}
        <button type="button" onClick={() => setEnlarged(false)}>Close</button>
      </div>
    </div>
    : body;
}
