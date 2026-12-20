import { useEffect, useRef, useState } from "react";
import {
  APC40,
  ConnectionError,
  getApc40,
  getScenes,
  getSequences,
  sendApc40Event,
  setApc40Tempo,
  type Apc40EffectType,
  type Apc40Pad,
  type Apc40State,
  type Apc40Strip,
  type Scene,
  type Sequence,
} from "./api";
import { Fader, Knob } from "./K2Controls";
import RoomMonitor3D from "./RoomMonitor3D";
import PositionDialog from "./PositionDialog";
import SceneDialog from "./SceneDialog";
import SequenceDialog from "./SequenceDialog";
import FxDialog from "./FxDialog";
import ComboDialog from "./ComboDialog";
import { useBeatPulse } from "./beat";
import { FX_FAMILIES, isFxPage, selectComboKnobs, type FxPage, type FxComponent } from "./fxApi";

type Event = { kind: "note" | "cc"; channel: number; number: number; value: number };

function ShapeIndicator({ name }: { name: string }) {
  const paths: Record<string, string> = {
    Legacy: "M 2 22 L 10 22 Q 13 2 18 2 Q 23 2 26 22 L 34 22 Q 37 2 42 2 Q 47 2 50 22",
    Sine: "M 2 12 C 6 -1 10 -1 14 12 S 22 25 26 12 S 34 -1 38 12 S 46 25 50 12",
    Triangle: "M 2 22 L 14 2 L 26 22 L 38 2 L 50 22",
    Square: "M 2 22 L 2 2 L 14 2 L 14 22 L 26 22 L 26 2 L 38 2 L 38 22 L 50 22",
    "Saw Up": "M 2 22 L 26 2 L 26 22 L 50 2",
    "Saw Down": "M 2 2 L 26 22 L 26 2 L 50 22",
    "One By One": "M 2 22 L 10 22 L 10 2 L 18 2 L 18 22 L 34 22 L 34 2 L 42 2 L 42 22 L 50 22",
  };
  return <span className="apc-shape-indicator">
    {paths[name] && <svg viewBox="0 0 52 24" role="img" aria-label={`${name} waveform`}>
      <path d={paths[name]} />
    </svg>}
    <span>{name}</span>
  </span>;
}

/**
 * Sends on-screen events in order. While a request is in flight, newer knob/fader positions
 * replace older ones and relative knob steps (CUE LEVEL, TEMPO) are added up, so dragging never
 * floods the backend.
 */
class Apc40Sender {
  private queue: Event[] = [];
  private latest = new Map<string, Event>();
  private steps = new Map<number, number>(); // relative CC number -> pending steps
  private busy = false;
  constructor(
    private onState: (state: Apc40State) => void,
    private onError: (e: unknown) => void,
  ) {}

  note(channel: number, number: number, velocity: number) {
    this.queue.push({ kind: "note", channel, number, value: velocity });
    void this.pump();
  }
  absolute(channel: number, number: number, value: number) {
    this.latest.set(`${channel}:${number}`, { kind: "cc", channel, number, value });
    void this.pump();
  }
  relative(number: number, steps: number) {
    this.steps.set(number, (this.steps.get(number) ?? 0) + steps);
    void this.pump();
  }

  private next(): Event | null {
    const queued = this.queue.shift();
    if (queued) return queued;
    for (const [key, event] of this.latest) {
      this.latest.delete(key);
      return event;
    }
    for (const [number, pending] of this.steps) {
      const step = Math.max(-63, Math.min(63, pending));
      if (pending - step === 0) this.steps.delete(number);
      else this.steps.set(number, pending - step);
      if (step === 0) continue;
      return { kind: "cc", channel: 1, number, value: step > 0 ? step : 128 + step };
    }
    return null;
  }

  private async pump() {
    if (this.busy) return;
    this.busy = true;
    try {
      for (let e = this.next(); e; e = this.next()) {
        try {
          this.onState(await sendApc40Event(e.kind, e.channel, e.number, e.value));
        } catch (error) {
          this.onError(error);
        }
      }
    } finally {
      this.busy = false;
    }
  }
}

const noSelect = { assignMode: false, selected: false, onSelect: () => {} };

// A strip whose fixtures are currently controlled by the other mode (group vs. single).
const standby = (s: Apc40Strip) => (s.available && !s.active ? "apc-standby" : "");

// Shorten strip label to first letter (or first letter + number for groups like B1, B2).
// Examples: "Wash Group" → "W", "Booth A" → "B", "Booth A 1" → "B1", "Booth A 2" → "B2".
const shortLabel = (label: string): string => {
  const parts = label.split(/[\s-]+/);
  const first = parts[0]?.[0]?.toUpperCase() ?? "?";
  // Look for a trailing number
  const lastPart = parts[parts.length - 1] ?? "";
  const number = lastPart.match(/\d+/)?.[0] ?? "";
  return number ? `${first}${number}` : first;
};

function rgbCss(rgb: [number, number, number]): string {
  // Boost low-intensity colors for visibility on dark monitors.
  // Use a logarithmic scale: 1% ≈ 25%, 5% ≈ 44%, 10% ≈ 55%, 20% ≈ 68%, 100% = 100%.
  const BOOST_FLOOR = 0.2;  // Start at 20% brightness (slightly higher than RoomMap's 15%)
  const BOOST_K = 60;
  const boost = (c: number) => {
    if (c <= 0.001) return 0;
    return BOOST_FLOOR + (1 - BOOST_FLOOR) * (Math.log1p(BOOST_K * Math.min(c, 1)) / Math.log1p(BOOST_K));
  };
  const boosted = rgb.map(c => Math.round(Math.min(Math.max(boost(c), 0), 1) * 255));
  return `rgb(${boosted.join(", ")})`;
}

/** Current colour of the strip's fixtures (one segment per fixture), or STANDBY when inactive. */
function StripColour({ strip }: { strip: Apc40Strip }) {
  if (!strip.available) return <div className="apc-colour-bar empty" />;
  if (!strip.active) {
    return (
      <div className="apc-colour-bar standby" title={`${strip.group ? "Single strips" : "Group strip"} in control`}>
        STANDBY
      </div>
    );
  }
  if (strip.ring_selected) {
    return <div className="apc-colour-bar" aria-label={`${strip.label} ring sections`}>
      {strip.ring_colours.map((rgb, i) => <span key={i} className="apc-colour-seg"
        style={{ background: rgbCss(rgb) }} title={`${strip.label} ring section ${i % 6 + 1}`} />)}
    </div>;
  }
  return (
    <div className="apc-colour-bar">
      {strip.colours.map((rgb, i) => {
        const black = !rgb || rgb.every((c) => c < 0.02);
        return (
          <span
            key={i}
            className={black ? "apc-colour-seg black" : "apc-colour-seg"}
            style={black ? undefined : { background: rgbCss(rgb!) }}
            title={`${strip.fixture_names[i]}: ${black ? "no colour set (flash stays dark)" : "current colour"}`}
          >
            {black ? "no colour" : ""}
          </span>
        );
      })}
    </div>
  );
}
// The backend sends palette colours as bare hex ("FF5400").
const css = (hex: string) => `#${hex}`;

/** Momentary hardware button: press on pointer down, release on pointer up. */
function HwButton(props: {
  label: string;
  lit: "off" | "amber" | "green" | "red" | "blue";
  disabled?: boolean;
  title?: string;
  className?: string;
  onPress: (velocity: number) => void;
}) {
  const [pressed, setPressed] = useState(false);
  const release = () => {
    if (!pressed) return;
    setPressed(false);
    props.onPress(0);
  };
  return (
    <button
      type="button"
      title={props.title}
      disabled={props.disabled}
      className={`pad small led-${props.lit}${pressed ? " pressed" : ""} ${props.className ?? ""}`}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        setPressed(true);
        props.onPress(127);
      }}
      onPointerUp={release}
      onPointerCancel={release}
      onLostPointerCapture={release}
    >
      <span className="pad-label">{props.label}</span>
    </button>
  );
}

interface Props {
  scenes: Scene[];
}

export default function Apc40View({ scenes }: Props) {
  const [state, setState] = useState<Apc40State | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [addingPosition, setAddingPosition] = useState(false);
  const [managingPosition, setManagingPosition] = useState(false);
  const [newPositionKind, setNewPositionKind] = useState<"target" | "zone">("target");
  const [positionItem, setPositionItem] = useState<string | null>(null);
  const [fxDialog, setFxDialog] = useState<{ track: number; page: FxPage | "combo"; stripName: string; component: FxComponent; initialSlot?: number } | null>(null);
  // null until the first state arrives: requests that predate this mount must not reopen dialogs.
  const lastDialogRequest = useRef<number | null>(null);
  const lastShowRequest = useRef<number | null>(null);
  const lastFxRequest = useRef<number | null>(null);
  const [showDialog, setShowDialog] = useState<{
    kind: "scene" | "sequence"; pad: number; scene?: Scene; sequence?: Sequence; captureLive?: boolean;
  } | null>(null);
  const beatOn = useBeatPulse();
  const sender = useRef(
    new Apc40Sender(setState, (e) => {
      if (!(e instanceof ConnectionError)) setError(e instanceof Error ? e.message : String(e));
    }),
  ).current;

  useEffect(() => {
    const shift = (e: KeyboardEvent) => {
      if (e.type === "keydown" && e.target instanceof HTMLElement
        && e.target.closest("input, textarea, select, [role=dialog]")) return;
      if (e.key === "Shift" && !e.repeat) sender.note(1, APC40.shift, e.type === "keydown" ? 127 : 0);
    };
    const release = () => {
      sender.note(1, APC40.shift, 0);
      for (let track = 1; track <= 8; track++) sender.note(track, APC40.recordArm, 0);
    };
    window.addEventListener("keydown", shift);
    window.addEventListener("keyup", shift);
    window.addEventListener("blur", release);
    return () => {
      window.removeEventListener("keydown", shift);
      window.removeEventListener("keyup", shift);
      window.removeEventListener("blur", release);
      release();
    };
  }, [sender]);

  useEffect(() => {
    if (!state) return;
    if (lastDialogRequest.current === null || state.position_dialog_id === 0) {
      lastDialogRequest.current = state.position_dialog_id;
      return;
    }
    if (state.position_dialog_id > lastDialogRequest.current) {
      lastDialogRequest.current = state.position_dialog_id;
      if (state.position_dialog_kind && !state.preview && state.pad_mode === "positions") {
        setNewPositionKind(state.position_dialog_kind);
        setPositionItem(state.position_dialog_item);
        setManagingPosition(Boolean(state.position_dialog_item));
        setAddingPosition(!state.position_dialog_item);
      }
    }
  }, [state]);

  useEffect(() => {
    if (!state) return;
    const request = state.fx_dialog;
    if (lastFxRequest.current === null || request.id < lastFxRequest.current) {
      lastFxRequest.current = request.id;
      return;
    }
    if (request.id === lastFxRequest.current || request.track === null || !request.page
      || (!isFxPage(request.page) && request.page !== "combo")) return;
    lastFxRequest.current = request.id;
    const track = request.track, page = request.page;
    setFxDialog({
      track, page, component: request.component ?? "beam", initialSlot: request.slot,
      stripName: state.strips.find((strip) => strip.track === track)?.label ?? `Strip ${track}`,
    });
  }, [state]);

  useEffect(() => {
    if (!state) return;
    const request = state.show_dialog;
    if (lastShowRequest.current === null || !request.id) {
      lastShowRequest.current = request.id;
      return;
    }
    if (!request.kind || request.id <= lastShowRequest.current) return;
    lastShowRequest.current = request.id;
    const kind = request.kind;
    if (!request.item) {
      setShowDialog({ kind, pad: request.pad, captureLive: !!request.capture_live });
      return;
    }
    if (kind === "scene") {
      void getScenes().then((items) => {
        const scene = items.find((item) => item.id === request.item);
        if (!scene) throw new Error("This look no longer exists. Unassign its pad or choose another look.");
        setShowDialog({ kind, pad: request.pad, scene });
      }).catch((e: Error) => setError(e.message));
    } else {
      void getSequences().then((items) => {
        const sequence = items.find((item) => item.id === request.item);
        if (!sequence) throw new Error("This sequence no longer exists. Unassign its pad or choose another sequence.");
        setShowDialog({ kind, pad: request.pad, sequence });
      }).catch((e: Error) => setError(e.message));
    }
  }, [state]);

  const [stale, setStale] = useState(false);
  const [activeNotice, setActiveNotice] = useState<{ label: string; fixtures: string[] }[] | null>(null);
  const activeKey = state?.strips.filter((s) => s.active).map((s) => s.track).join(",") ?? null;
  const lastActive = useRef<string | null>(null);
  useEffect(() => {
    if (activeKey === null) return;
    const previous = lastActive.current;
    lastActive.current = activeKey;
    if (previous === null || previous === activeKey || !state) return;
    setActiveNotice(state.strips.filter((s) => s.active)
      .map((s) => ({ label: s.label, fixtures: s.group ? s.fixture_names : [] })));
    const timer = window.setTimeout(() => setActiveNotice(null), 6000);
    return () => window.clearTimeout(timer);
    // Only a change of the active strips triggers the notice.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey]);

  useEffect(() => {
    let stop = false;
    const load = async () => {
      try {
        const next = await getApc40();
        if (!stop) { setState(next); setStale(false); }
      } catch {
        // Keep the last values, but mark them stale.
        if (!stop) setStale(true);
      }
    };
    void load();
    const timer = window.setInterval(load, 250);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, []);

  if (!state) return <p className="muted">Loading APC40…</p>;

  const selectedStrip = state.strips.find((s) => s.selected) ?? null;
  const fxOpen = state.pad_mode === "effects" || state.fx_palette;
  const fxStrip = state.strips.find((s) => s.fx_knobs) ?? null;
  const fxType = state.effect_types.find((t) => t.selected) ?? null;
  const positionStrip = state.strips.find((s) => s.position_selected);
  // In preview these controls still act on the real output: mark them.
  const live = state.preview ? "live-control" : "";
  const componentName = (s: Apc40Strip | null) => (s?.ring_selected ? "RING" : "BEAM");
  const contextText = state.pad_mode === "positions"
    ? ["POSITIONS", positionStrip?.label ?? "no strip", state.position_mode === "permissions" ? "PERMISSIONS" : "AIM"].join(" | ")
    : state.pad_mode === "live_colours"
      ? "LIVE TINT COLOUR | choose a palette colour"
    : state.fx_palette
      ? ["FX PALETTE", selectedStrip?.label ?? "-", componentName(selectedStrip), `${state.colour_fx_palette.length}/8 colours`].join(" | ")
    : fxOpen
      ? ["FX", fxType?.label ?? "-", fxStrip ? componentName(fxStrip) : "-", fxStrip?.label ?? "choose a strip"].join(" | ")
      : ["COLOUR", selectedStrip?.label ?? "no strip selected", selectedStrip ? componentName(selectedStrip) : "-"].join(" | ");

  const pressPad = (pad: Apc40Pad) => (velocity: number) => {
    sender.note(1, pad.note, velocity);
  };

  return (
    <>
    <div className={state.connected ? "apc-status ok" : "apc-status"}>
      {state.connected ? "APC40 MKII - connected" : "APC40 MKII - not connected"}
      {stale && <strong className="stale-note"> · backend not responding, values may be stale</strong>}
    </div>
    <div className={stale ? "apc stale" : "apc"}>
      {showDialog?.kind === "scene" && <SceneDialog scene={showDialog.scene} pad={showDialog.pad} captureLive={showDialog.captureLive}
        onClose={() => setShowDialog(null)} onSaved={() => { void getApc40().then(setState); }} />}
      {showDialog?.kind === "sequence" && <SequenceDialog sequence={showDialog.sequence} pad={showDialog.pad}
        onClose={() => setShowDialog(null)} onSaved={() => { void getApc40().then(setState); }} />}
      {fxDialog?.page === "combo" && <ComboDialog {...fxDialog} preview={state.preview}
        stripActive={state.strips.some((strip) => strip.track === fxDialog.track && strip.active)}
        onClose={() => setFxDialog(null)} />}
      {fxDialog && fxDialog.page !== "combo" && <FxDialog {...fxDialog} page={fxDialog.page} preview={state.preview}
        stripActive={state.strips.some((strip) => strip.track === fxDialog.track && strip.active)}
        onClose={() => setFxDialog(null)} />}
      <div className="apc-main">
        <div className="apc-row">
          {state.strips.map((s) => (
            <Knob
              key={s.track}
              {...noSelect}
              className={standby(s)}
              value={s.saturation}
              endless={false}
              label={s.saturation === null ? "" : s.hazer ? "Fan" : s.ring_selected ? "Ring intensity" : "Saturation"}
              sublabel=""
              onValue={(v) => sender.absolute(1, APC40.trackKnobFirst + s.track - 1, v)}
              onSteps={() => {}}
            />
          ))}
          <div />
        </div>

        <div className="apc-pads">
          {state.effect_types.map((t) => (
            <SceneLaunchButton
              key={t.index}
              type={t}
              onPress={(v) => sender.note(1, APC40.sceneLaunchFirst + t.index - 1, v)}
            />
          ))}
          <button
            type="button"
            disabled={!state.next_available}
            className={["apc-launch", "apc-next", state.next_queued ? "apc-queued" : "",
              state.next_waiting && beatOn && !state.next_queued ? "selected" : ""].join(" ")}
            style={{ gridRow: 5 }}
            title="SCENE LAUNCH 5 = NEXT: go to the next sequence step now (flashes on the beat while a step waits; also skips a timed step)"
            onPointerDown={() => sender.note(1, APC40.sceneLaunchFirst + 4, 127)}
            onPointerUp={() => sender.note(1, APC40.sceneLaunchFirst + 4, 0)}
          >
            NEXT
          </button>
          {state.pads.map((pad) => (
            <PadButton
              key={pad.pad}
              pad={pad}
              onPress={pressPad(pad)}
            />
          ))}
        </div>

        <div className="apc-row apc-titles">
          {state.strips.map((s) => (
            <div key={s.track} className={["apc-title", s.available ? "" : "unavailable", standby(s)].join(" ")}>
              <span className="apc-track">{s.track}</span> {s.label}
            </div>
          ))}
          <div className="apc-title">Master</div>
        </div>

        <div className="apc-row">
          {state.strips.map((s) => (
            <HwButton
              key={s.track}
              label={s.selected ? "COLOR ◂" : "COLOR"}
              lit={s.selected || s.colour_set ? "green" : "off"}
              className={s.selected ? "apc-blink" : ""}
              disabled={!s.selectable && !s.selected}
              title="CLIP STOP: select this strip for colour pads and device knobs (press again to go back)"
              onPress={(v) => sender.note(s.track, APC40.clipStop, v)}
            />
          ))}
          <HwButton label="STOP FX" lit="off" disabled={state.fx_track === null}
            title="STOP ALL CLIPS: stop all effects of the chosen FX strip (preview only while previewing)"
            onPress={(v) => sender.note(1, APC40.stopAllClips, v)} />
        </div>

        <div className="apc-row">
          {state.strips.map((s) => (
            <HwButton
              key={s.track}
              label={s.position_selected ? "TARGET/ZONE" : s.fx_knobs ? "FX KNOBS ◂" : "FX"}
              lit={s.fx_knobs || s.fx_running || s.position_selected ? "amber" : "off"}
              className={s.fx_knobs ? "apc-blink fast" : s.fx_running || s.position_selected ? "apc-blink" : ""}
              disabled={!s.available}
              title="TRACK SELECT: choose FX knobs. SHIFT + moving-head track opens target/zone pads. Blinking = FX running, fast = FX editing."
              onPress={(v) => sender.note(s.track, APC40.trackSelect, v)}
            />
          ))}
          <HwButton
            label={state.blackout ? "BLACKOUT ON" : "BLACKOUT"}
            lit={state.blackout ? "red" : "off"}
            className={[state.blackout ? "blackout-pad" : "", live].join(" ")}
            title="MASTER button: blackout on/off"
            onPress={(v) => sender.note(1, APC40.master, v)}
          />
        </div>

        <div className="apc-buttons">
          {state.strips.map((s) => (
            <div className="apc-strip-buttons" key={s.track}>
            <HwButton
              label={String(s.track)}
              lit={s.active ? "amber" : "off"}
              disabled={!s.available}
              title="Track activator: include this strip in faders and colour"
              onPress={(v) => sender.note(s.track, APC40.activator, v)}
            />
            <HwButton label={s.ring_available ? "RING" : "A/B"} lit={s.ring_selected ? "amber" : "off"}
              disabled={!s.ring_available} title="A/B: select ring editing without changing output; fader and FLASH stay beam-only"
              onPress={(v) => sender.note(s.track, APC40.ring, v)} />
            <HwButton label="STROBE" lit={s.strobe_on ? "blue" : "off"}
              className={standby(s)} disabled={!s.available || s.hazer}
              title="SOLO: fixture strobe on/off (rate = CUE LEVEL)"
              onPress={(v) => sender.note(s.track, APC40.solo, v)} />
            <HwButton
              label={s.hazer ? "HAZE" : "FLASH"}
              lit={s.flash_held ? "red" : "off"}
              className={[s.available ? live : "", standby(s)].join(" ")}
              disabled={!s.available}
              title={s.hazer ? "Hold: live pump and fan maximum; release restores live settings" : "RECORD ARM: full brightness while held"}
              onPress={(v) => sender.note(s.track, APC40.recordArm, v)}
            />
            </div>
          ))}
          <div className="apc-master-cell apc-cue">
            <Knob
              {...noSelect}
              value={null}
              endless
              label={`${state.strobe_hz.toFixed(1)} Hz`}
              sublabel="Strobe rate"
              onValue={() => {}}
              onSteps={(s) => sender.relative(APC40.cueLevel, s)}
            />
          </div>
        </div>
        <div className="apc-row apc-colour-row">
          {state.strips.map((s) => (
            s.hazer ? <div key={s.track} /> : <StripColour key={s.track} strip={s} />
          ))}
          <div />
        </div>
        <div className="apc-row apc-faders">
          {state.strips.map((s) => (
            <Fader
              key={s.track}
              {...noSelect}
              className={standby(s)}
              value={s.intensity}
              ghost={s.pickup ? s.level : null}
              label={s.available ? s.hazer ? "Pump" : "Intensity" : ""}
              sublabel={s.pickup ? "PICKUP" : ""}
              onValue={(v) => sender.absolute(s.track, APC40.trackFader, v)}
            />
          ))}
          <div className={["apc-master-fader", live].join(" ")}>
            <Fader
              {...noSelect}
              value={state.master_pickup ? state.master_fader ?? state.master : state.master}
              ghost={state.master_pickup ? state.master : null}
              label="Intensity"
              sublabel={state.master_pickup ? "PICKUP" : ""}
              onValue={(v) => sender.absolute(1, APC40.masterFader, v)}
            />
          </div>
        </div>
      </div>

      <aside className="apc-side">
        <RoomMonitor3D compact />
        <div className="apc-show-transport">
          <HwButton label="▶ ❚❚" lit="off" title="PLAY: sequence pause/resume; SHIFT + PLAY: restart"
            onPress={(v) => sender.note(1, APC40.play, v)} />
          <HwButton label="■" lit="off" title="RECORD: stop sequence at current values (not blackout)"
            onPress={(v) => sender.note(1, APC40.record, v)} />
          <HwButton label={state.preview ? "GO" : "PREVIEW"} lit={state.preview ? "red" : "off"}
            className={state.preview ? "preview-go" : ""} title="SESSION RECORD: preview / Go"
            onPress={(v) => sender.note(1, APC40.sessionRecord, v)} />
        </div>
        {(error || state.error) && (
          <div className="banner error small-banner" onClick={() => setError(null)}>
            {error ?? state.error}
          </div>
        )}
        {state.fx_notice && <div role="status" className="banner small-banner">{state.fx_notice}</div>}

        {state.bpm !== null && (
          <TempoPanel
            bpm={state.bpm}
            beatOn={beatOn}
            quantize={!!state.quantize}
            onQuantize={(v) => sender.note(1, APC40.metronome, v)}
            onTap={(v) => sender.note(1, APC40.tapTempo, v)}
            onSteps={(steps) => sender.relative(APC40.tempo, steps)}
            onBpm={(bpm) =>
              setApc40Tempo(bpm).then(setState, (e) => setError(e instanceof Error ? e.message : String(e)))
            }
          />
        )}

        <div className="apc-context" aria-label={`Context: ${contextText}`}>{contextText}</div>
        {state.combo_status && <p className="apc-palette-help">Combo: {state.combo_status}</p>}
        {state.combo_open && <div className="apc-show-pages" aria-label="Combo device knob family">
          {(Object.keys(FX_FAMILIES) as FxPage[]).filter((page) => state.combo_knob_families.includes(page)).map((page) =>
            <button key={page} disabled={!fxStrip} aria-pressed={state.combo_knob_family === page}
              className={state.combo_knob_family === page ? "active" : ""}
              onClick={() => {
                if (!fxStrip) return;
                void selectComboKnobs(fxStrip.track, page).then(
                  () => getApc40().then(setState),
                ).catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
              }}>{FX_FAMILIES[page].name} knobs</button>,
          )}
          <button disabled={!fxStrip} onClick={() => {
            if (!fxStrip) return;
            setFxDialog({ track: fxStrip.track, page: "combo", stripName: fxStrip.label,
              component: fxStrip.ring_selected ? "ring" : "beam" });
          }}>Edit Combo presets</button>
        </div>}
        {state.fx_palette && <div className="apc-palette-help">
          <div className="apc-palette-swatches">{state.colour_fx_palette.map((colour, index) =>
            <span key={`${index}:${colour}`} style={{ backgroundColor: colour }} title={`${index + 1}: ${colour}`}>{index + 1}</span>
          )}</div>
          Click colours to add/remove (2–8). Selected colours blink; numbers show order.
          Edits use a fixed palette. Store current FX to save. SHIFT+COLOR edits fixture colour.
        </div>}
        <div className="apc-device">
          {state.knobs.map((k) => (
            <Knob
              key={k.knob}
              {...noSelect}
              disabled={k.function === null || (!selectedStrip && !fxOpen)}
              value={k.value}
              endless={false}
              hue={k.function === "hue"}
              label={k.label ?? ""}
              sublabel={k.function === "shape" && k.display
                ? <ShapeIndicator name={k.display} /> : k.display ?? ""}
              onValue={(v) => sender.absolute(1, APC40.deviceKnobFirst + k.knob - 1, v)}
              onSteps={() => {}}
            />
          ))}
        </div>
        <div className="apc-show-pages">
          <HwButton label="LOOKS" lit={state.pad_mode === "scenes" ? "amber" : "off"}
            title="DEVICE < : show the look pads"
            onPress={(v) => sender.note(1, APC40.deviceLeft, v)} />
          <HwButton label="SEQUENCES" lit={state.pad_mode === "sequences" ? "amber" : "off"}
            title="DEVICE > : show the sequence pads"
            onPress={(v) => sender.note(1, APC40.deviceRight, v)} />
          {positionStrip && <>
            <HwButton label="AIM" lit={state.position_mode === "aim" ? "amber" : "off"}
              title="AIM: a pad moves the beam to that target/zone. While a Move FX runs, pads pick its route instead (blinking, numbered in order); Store current FX keeps it"
              onPress={(v) => sender.note(1, APC40.deviceOnOff, v)} />
            <HwButton label="PERMISSIONS" lit={state.position_mode === "permissions" ? "amber" : "off"}
              title="PERMISSIONS: a pad changes where the strip may move; nothing moves"
              onPress={(v) => sender.note(1, APC40.deviceLock, v)} />
          </>}
          <HwButton label="SHIFT" lit={state.shift ? "amber" : "off"} className="apc-shift-btn"
            title="Hold with TRACK SELECT for the target/zone menu, or with a pad to edit it (keyboard Shift also works)"
            onPress={(v) => sender.note(1, APC40.shift, v)} />
        </div>
        {(addingPosition || managingPosition) && <PositionDialog
          key={`${managingPosition ? "edit" : "new"}:${newPositionKind}:${positionItem ?? ""}`}
          initialKind={newPositionKind}
          initialItem={positionItem}
          headIds={state.strips.filter((s) => !s.group && s.family === "heads"
            && (positionStrip?.group || s.track === positionStrip?.track))
            .flatMap((s) => s.target ? [s.target] : [])}
          manage={managingPosition}
          onClose={() => { setAddingPosition(false); setManagingPosition(false); }}
        />}

        {activeNotice && <div role="status" className="active-notice">
          <strong>Now active - remembered values apply</strong>
          <ul>{activeNotice.length === 0 ? <li>none</li> : activeNotice.map((n) => (
            <li key={n.label}>{n.label}{n.fixtures.length > 0 && <small>{n.fixtures.join(", ")}</small>}</li>
          ))}</ul>
        </div>}
      </aside>
    </div>
    </>
  );
}

/** SCENE LAUNCH 1-5: effect type on the effects page (dark when the page is closed or unfit). */
function SceneLaunchButton(props: {
  type: Apc40EffectType;
  onPress: (velocity: number) => void;
}) {
  const { type } = props;
  const lit = type.available;
  return (
    <button
      type="button"
      disabled={!lit}
      className={["apc-launch", lit && type.selected ? "selected" : "", lit && type.running ? "apc-blink" : ""].join(" ")}
      style={{
        gridRow: type.index,
        ...(lit ? { borderColor: css(type.colour), background: type.selected ? css(type.colour) : undefined } : {}),
      }}
      title={`SCENE LAUNCH ${type.index}: show the ${type.label} effects on the pads (press again to close). Blinks while one runs`}
      onPointerDown={() => props.onPress(127)}
      onPointerUp={() => props.onPress(0)}
    >
      {type.label}
    </button>
  );
}

/** Shared effect tempo: TAP TEMPO button, TEMPO knob (0.1 BPM per step) and typed BPM. */
function TempoPanel(props: {
  bpm: number;
  beatOn: boolean;
  quantize: boolean;
  onQuantize: (velocity: number) => void;
  onTap: (velocity: number) => void;
  onSteps: (steps: number) => void;
  onBpm: (bpm: number) => void;
}) {
  const [typed, setTyped] = useState<string | null>(null);
  const submit = () => {
    const value = Number(typed);
    if (typed !== null && Number.isFinite(value)) props.onBpm(value);
    setTyped(null);
  };
  return (
    <div className="apc-tempo">
      <span className={props.beatOn ? "apc-beat on" : "apc-beat"} title="METRONOME: backend-synchronised beat">BEAT</span>
      <HwButton className="apc-tap" label="TAP" lit="off" title="TAP TEMPO: tap on the beat" onPress={props.onTap} />
      <HwButton className="apc-tap" label={props.quantize ? "QUANTIZE ON" : "QUANTIZE"} lit={props.quantize ? "amber" : "off"}
        title="METRONOME = Quantize: looks, accents, sequence pads and NEXT fire on the next beat"
        onPress={props.onQuantize} />
      <Knob
        {...noSelect}
        value={null}
        endless
        label="Tempo"
        sublabel=""
        onValue={() => {}}
        onSteps={props.onSteps}
      />
      <label className="apc-bpm">
        <input
          type="number"
          min={20}
          max={300}
          step={0.1}
          value={typed ?? props.bpm.toFixed(1)}
          onChange={(e) => setTyped(e.target.value)}
          onBlur={submit}
          onKeyDown={(e) => {
            if (e.key === "Enter") submit();
          }}
        />
        BPM
      </label>
    </div>
  );
}

function PadButton(props: { pad: Apc40Pad; onPress: (velocity: number) => void }) {
  const [pressed, setPressed] = useState(false);
  const { pad } = props;
  const release = () => {
    if (!pressed) return;
    setPressed(false);
    props.onPress(0);
  };
  return (
    <button
      type="button"
      className={[
        "apc-pad",
        pad.included ? "included" : "",
        pad.active ? "active" : "",
        ((pad.kind === "fx_colour" || pad.kind === "fixture_colour") && pad.active) || pad.route_order != null
          ? "apc-blink" : "",
        pad.missing ? "missing" : "",
        pad.queued ? "apc-queued" : "",
        pressed ? "pressed" : "",
      ].join(" ")}
      style={{
        gridColumn: pad.pad % 8 + 1,
        gridRow: Math.floor(pad.pad / 8) + 1,
        ...(pad.colour ? { background: css(pad.colour), borderColor: css(pad.colour) } : {}),
      }}
      aria-pressed={pad.kind === "zone" ? pad.included
        : pad.kind === "fx_colour" || pad.kind === "fixture_colour" ? pad.active : undefined}
      title={pad.route_order != null
        ? `${pad.label}: stop ${pad.route_order} of the running Move FX route. Press again to remove it.`
        : pad.kind === "zone"
        ? `${pad.label}: ${pad.included ? "included" : "excluded"}. Use Aim/Permissions mode; SHIFT + press edits.`
        : pad.kind === "fx_colour" ? (pad.active ? `Remove palette colour ${pad.label}` : "Add colour to FX palette") : undefined}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        setPressed(true);
        props.onPress(127);
      }}
      onPointerUp={release}
      onPointerCancel={release}
      onLostPointerCapture={release}
    >
      {(pad.included || (pad.active && pad.kind !== "fixture_colour")) && (
        <span className="apc-pad-play">{pad.included ? "✓" : ""}{pad.active ? " ▶" : ""}</span>
      )}
      <span className="apc-pad-label">{pad.label ?? ""}</span>
      {pad.sequence_loop != null && (
        <span className="apc-pad-mode" title={pad.sequence_loop ? "Loops" : "Plays once"}>
          {pad.sequence_loop ? "↻" : "→"}
        </span>
      )}
      {pad.fixture_badges.length > 0 && <small title={pad.fixture_badges.join(", ")}>
        {pad.fixture_badges.join(" · ")}
      </small>}
      {pad.explicitly_excluded && <span className="apc-pad-play">EXCLUDED</span>}
      {pad.route_order != null && <span className="apc-pad-mode" title="Route order">{pad.route_order}</span>}
      {pad.look && <span className="apc-pad-look" title="Look: recall also sets the FX of its strips">FX</span>}
      {pad.accent && <span className="apc-pad-accent" title={pad.accent === "hold"
        ? "Accent: plays the complete look while held, then everything returns"
        : `Accent: plays the complete look for ${pad.accent_beats} beats, then everything returns`}>
        {pad.accent === "hold" ? "HIT" : `HIT ${pad.accent_beats}`}</span>}
    </button>
  );
}
