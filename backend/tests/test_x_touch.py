import pytest
import mido

from lichtwerk import apc40 as apc_hw
from lichtwerk import x_touch as hw
from lichtwerk.apc40_control import Strip
from lichtwerk.midi_control import MidiEvent
from lichtwerk.midi_adapter import MidoOutput
from lichtwerk.x_touch_control import BankChannel, XTouchControl
from lichtwerk.x_touch_feedback import XTouchFeedback


class FakeFixture:
    def __init__(self, fixture_id: str) -> None:
        self.patch = type("Patched", (), {"id": fixture_id})()
        self.mode = type(
            "Mode", (),
            {"attributes": lambda self: ("pan", "tilt", "ring_intensity")},
        )()


class FakeController:
    def __init__(self) -> None:
        self.transitioning = False
        self.output = 0.0

    def transition_active(self) -> bool:
        return self.transitioning

    def output_state(self, fixture_id: str) -> dict[str, float]:
        return {"intensity": self.output, "pump": self.output}


class FakeModifiers:
    def __init__(self) -> None:
        self.values = {1: 0.5, 2: 0.5, 3: 1.0, 4: 1.0, 5: 1.0}

    def faders(self) -> dict[int, float]:
        return dict(self.values)

    def set_fader(self, number: int, level: float) -> None:
        if number in self.values:
            self.values[number] = level


class FakeApc:
    def __init__(self) -> None:
        self.strips = [Strip(1, "Bar", "bar")]
        self.controller = FakeController()
        self.events: list[tuple[MidiEvent, bool]] = []
        self.active = True
        self.level_value = 0.4
        self.inactive_value = 0.2
        self.master_level = 0.5
        self.blackout = False
        self.selected_track = None
        self.fx_selected = 1
        self.fx_runs = False
        self.held = False
        self.strobe = False
        self.preview = False
        self._bpm = 128.0
        self._beats = 0.0
        self._quantize = False
        self.blackout_commands = 0
        self.fx_selections: list[int] = []
        self.scene = None
        self.sequence = None
        self.fx_fader_values: dict[int, dict[int, tuple]] = {}
        self.live_picker = False
        self.strobe_hz = 10.0
        self.encoder_values: dict[int, float] = {}
        self.component_values: dict[tuple[int, bool], float] = {}
        self.component_strobes: dict[tuple[int, bool], bool] = {}
        self.flash_components: list[tuple[int, bool, bool]] = []
        self.colour_components: list[tuple[int, bool]] = []
        self.colour_component_open = None

    def handle(self, event: MidiEvent, virtual: bool = False) -> None:
        self.events.append((event, virtual))
        if event.number == apc_hw.NOTE_MASTER:
            self.blackout = not self.blackout

    def select_fx_track(self, track: int) -> None:
        self.fx_selected = track
        self.fx_selections.append(track)

    def is_active(self, track: int) -> bool:
        return self.active

    def label(self, track: int) -> str:
        return "Long Bar"

    def level(self, track: int, attribute: str) -> float:
        return self.level_value

    def fader(self, track: int) -> float:
        return self.inactive_value

    def strobe_on(self, track: int) -> bool:
        return self.strobe

    def flash_held(self, track: int, *, ring=None) -> bool:
        return self.held

    def selected(self):
        return self.selected_track

    def fx_track(self):
        return self.fx_selected

    def effect_running(self, track: int) -> bool:
        return self.fx_runs

    def master(self) -> float:
        return self.master_level

    def blackout_active(self) -> bool:
        return self.blackout

    def preview_active(self) -> bool:
        return self.preview

    def bpm(self) -> float:
        return self._bpm

    def tempo_beats(self) -> float:
        return self._beats

    def set_bpm(self, bpm: float) -> float:
        self._bpm = bpm
        return bpm

    def adjust_bpm(self, delta: float) -> float:
        self._bpm = round(self._bpm + delta, 1)
        return self._bpm

    def adjust_strobe_hz(self, delta: float) -> float:
        self.strobe_hz = min(20.0, max(1.0, self.strobe_hz + delta))
        return self.strobe_hz

    def reset_beat_grid(self) -> float:
        self._beats = 0.0
        return self._bpm

    def quantize_enabled(self) -> bool:
        return self._quantize

    def set_quantize(self, enabled: bool) -> None:
        self._quantize = enabled

    def active_scene(self):
        return self.scene

    def sequence_status(self):
        return self.sequence

    def running_fx_tracks(self):
        return [1] if self.fx_runs else []

    def track_activity_label(self, track: int) -> str:
        if self.fx_runs and track == 1:
            return "FX"
        if self.sequence:
            return "SEQU"
        if self.scene:
            return "LOOK"
        return "ACTIVE" if self.active else "STANDBY"

    def fx_faders(self, track=None):
        selected = self.fx_selected if track is None else track
        return self.fx_fader_values.get(selected, {})

    def set_fx_fader(self, track: int, fader: int, level: float) -> None:
        current = self.fx_fader_values.setdefault(track, {})
        name, label, _, text = current.get(fader, ("size", "SIZE", 0.0, "0%"))
        current[fader] = (name, label, level, text)

    def open_live_colour_picker(self, callback):
        self.live_picker = callback is not None

    def live_colour_picker_active(self) -> bool:
        return self.live_picker

    def saturation(self, track: int) -> float:
        return self.encoder_values.get(track, 0.25)

    def set_track_encoder(self, track: int, level: float) -> None:
        self.encoder_values[track] = level

    def set_component_intensity(self, track: int, level: float, *, ring: bool) -> None:
        self.component_values[track, ring] = level

    def nudge_move(self, track: int, axis: str, delta: float) -> None:
        self.events.append((
            MidiEvent("cc", track, 80 if axis == "pan" else 81, round(delta * 64)),
            True,
        ))

    def component_level(self, track: int, *, ring: bool):
        return self.component_values.get((track, ring), self.level_value)

    def component_strobe_on(self, track: int, *, ring: bool) -> bool:
        return self.strobe

    def any_strobe_active(self) -> bool:
        return self.strobe

    def toggle_component_strobe(self, track: int, *, ring: bool) -> None:
        self.component_strobes[track, ring] = not self.component_strobes.get((track, ring), False)
        self.events.append((
            MidiEvent("note", track, apc_hw.NOTE_SOLO, 127), True
        ))

    def flash_component(self, track: int, pressed: bool, *, ring: bool) -> None:
        self.flash_components.append((track, ring, pressed))
        self.events.append((
            MidiEvent(
                "note", track, apc_hw.NOTE_RECORD_ARM, 127 if pressed else 0
            ),
            True,
        ))

    def open_component_colour(self, track: int, *, ring: bool) -> None:
        self.colour_components.append((track, ring))
        self.colour_component_open = (
            None if self.colour_component_open == (track, ring) else (track, ring)
        )
        self.events.append((
            MidiEvent("note", track, apc_hw.NOTE_CLIP_STOP, 127), True
        ))

    def select_component(self, track: int, *, ring: bool) -> None:
        pass

    def ring_available(self, track: int) -> bool:
        return 2 <= track <= 4

    def fixtures(self, track: int) -> list[FakeFixture]:
        return [FakeFixture("bar")]


def test_scribble_uses_documented_full_x_touch_sysex() -> None:
    message = hw.scribble(1, "Moving Heads", "GROUP", "green")
    assert message[:7] == [0x00, 0x20, 0x32, 0x14, 0x4C, 0, 2]
    assert bytes(message[7:14]) == b"Moving "
    assert bytes(message[14:21]) == b"GROUP  "
    assert hw.meter_value(1, 0.0) == 0
    assert hw.meter_value(1, 1e-12) == 0
    assert hw.meter_value(1, 0.01) == 1
    assert hw.meter_value(1, 0.05) == 1
    assert hw.meter_value(5, 0.5) == 0x47
    assert hw.meter_value(8, 1.0) == 0x7E
    assert hw.midi_meter_value(0.0) == 0
    assert hw.midi_meter_value(0.01) == 16
    assert hw.midi_meter_value(0.5) == 64
    assert hw.midi_meter_value(1.0) == 127
    segment = hw.segment_display(128.4, 0.0)
    assert segment[:5] == [0, 0x20, 0x32, 0x14, 0x37]
    assert [x for x in segment[5:17]] == [
        hw.SEGMENT_DIGITS[" "], hw.SEGMENT_DIGITS[" "],
        hw.SEGMENT_DIGITS["1"], hw.SEGMENT_DIGITS["2"], hw.SEGMENT_DIGITS["8"],
        hw.SEGMENT_DIGITS["4"], hw.SEGMENT_DIGITS[" "],
        hw.SEGMENT_DIGITS[" "], hw.SEGMENT_DIGITS["1"],
        hw.SEGMENT_DIGITS[" "], hw.SEGMENT_DIGITS[" "], hw.SEGMENT_DIGITS["1"],
    ]
    assert segment[-2:] == [0b00010000, 0]
    assert hw.segment_display(128.4, 0.0, tap_on=False)[-2:] == [0, 0]
    assert hw.segment_display(120.0, 31.1)[12:17] == [
        0x00, 0x7F, 0x00, 0x00, 0x66
    ]  # bar 8, beat 4
    sequence = hw.sequence_segment_display({
        "step_index": 0, "step_count": 3, "timing": "beats",
        "until_next": 4, "waiting": False,
    }, 120)
    assert sequence[5:17] == [
        0x00, 0x00, hw.SEGMENT_DIGITS["0"], hw.SEGMENT_DIGITS["1"], 0x08,
        hw.SEGMENT_DIGITS["0"], hw.SEGMENT_DIGITS["3"], 0x00, 0x00,
        hw.SEGMENT_DIGITS["0"], hw.SEGMENT_DIGITS["0"], hw.SEGMENT_DIGITS["4"],
    ]
    assert hw.marquee_text("Washlight", 0.0) == "Washlig"
    assert hw.marquee_text("Washlight", 0.7) == "ashligh"
    assert hw.marquee_text("Washlight", 1.4) == "shlight"
    assert hw.marquee_text("Short", 10.0) == "Short"
    with pytest.raises(ValueError):
        hw.scribble(0, "Bad")
    assert hw.mcu_scribble_line(1, "TEST 3") == [
        0x00, 0x00, 0x66, 0x14, 0x12, 0, *b"TEST 3 "
    ]
    assert hw.mcu_scribble_line(8, "BOTTOM", lower=True) == [
        0x00, 0x00, 0x66, 0x14, 0x12, 105, *b"BOTTOM "
    ]


def test_mido_sends_14_bit_motor_positions_on_each_fader_channel() -> None:
    class Port:
        def __init__(self) -> None:
            self.sent = []

        def send(self, message) -> None:
            self.sent.append(message)

        def close(self) -> None:
            pass

    port = Port()
    output = MidoOutput(port, mido)
    output.send_pitchwheel(1, -8192)
    output.send_pitchwheel(9, 8191)
    output.send_aftertouch(1, 0x48)
    assert [message.bytes() for message in port.sent] == [
        [0xE0, 0, 0], [0xE8, 127, 127], [0xD0, 0x48]
    ]


def test_channel_buttons_translate_to_shared_apc_commands() -> None:
    apc = FakeApc()
    control = XTouchControl(apc)

    control.handle(MidiEvent("note", 1, hw.NOTE_SELECT_FIRST + 2, 127))
    control.handle(MidiEvent("note", 1, hw.NOTE_REC_FIRST + 4, 127))
    control.handle(MidiEvent("note", 1, hw.NOTE_SOLO_FIRST + 4, 127))
    control.handle(MidiEvent("note", 1, hw.NOTE_SELECT_FIRST + 6, 127))
    control.handle(MidiEvent("note", 1, hw.NOTE_ENCODER_PUSH_FIRST + 1, 127))
    control.handle(MidiEvent("note", 1, hw.NOTE_DROP, 127))
    control.handle(MidiEvent("note", 1, hw.NOTE_STOP, 127))

    assert [item[0] for item in apc.events] == [
        MidiEvent("note", 3, apc_hw.NOTE_ACTIVATOR, 127),
        MidiEvent("note", 5, apc_hw.NOTE_CLIP_STOP, 127),
        MidiEvent("note", 5, apc_hw.NOTE_SOLO, 127),
        MidiEvent("note", 7, apc_hw.NOTE_ACTIVATOR, 127),
        MidiEvent("note", 1, apc_hw.NOTE_MASTER, 127),
        MidiEvent("note", 1, apc_hw.NOTE_STOP_ALL_CLIPS, 127),
    ]
    assert apc.fx_selections == [2]
    assert all(virtual for _, virtual in apc.events)


def test_flash_and_faders_are_gated_by_physical_touch() -> None:
    apc = FakeApc()
    control = XTouchControl(apc)

    control.handle(MidiEvent("pitch", 1, 0, 12913))
    assert apc.events == []
    control.handle(MidiEvent("note", 1, hw.NOTE_FADER_TOUCH_FIRST, 127))
    control.handle(MidiEvent("pitch", 1, 0, 12913))
    control.handle(MidiEvent("note", 1, hw.NOTE_FADER_TOUCH_FIRST, 0))
    control.handle(MidiEvent("pitch", 1, 0, 2580))
    assert apc.events == [
        (MidiEvent("cc", 1, apc_hw.CC_TRACK_FADER, 100), True)
    ]

    control.handle(MidiEvent("note", 1, hw.NOTE_MUTE_FIRST, 127))
    control.handle(MidiEvent("note", 1, hw.NOTE_MUTE_FIRST, 0))
    assert apc.events[-2:] == [
        (MidiEvent("note", 1, apc_hw.NOTE_RECORD_ARM, 127), True),
        (MidiEvent("note", 1, apc_hw.NOTE_RECORD_ARM, 0), True),
    ]


def test_feedback_keeps_motor_static_but_meter_uses_fx_output() -> None:
    apc = FakeApc()
    control = XTouchControl(apc)
    apc.controller.output = 0.8
    frame = control.feedback()

    assert frame[("pitch", 1, 0)] == hw.pitch_value(0.4)
    assert frame[("aftertouch", 1, 1)] == 6
    assert bytes(frame[("mcu-lcd", 1, 0)][6:13]) in (b"Long Ba", b"ong Bar")
    assert bytes(frame[("mcu-lcd", 1, 1)][6:13]) == b"ACTIVE "

    apc.controller.output = 0.2
    changed = control.feedback()
    assert changed[("pitch", 1, 0)] == hw.pitch_value(0.4)
    assert changed[("aftertouch", 1, 1)] == 2

    apc.controller.transitioning = True
    assert ("pitch", 1, 0) not in control.feedback()
    assert ("pitch", 9, 0) in control.feedback()

    apc.blackout = True
    assert control.feedback()[("aftertouch", 1, 1)] == 0


def test_scribble_family_colour_is_shared_only_while_family_is_active() -> None:
    apc = FakeApc()
    apc.strips = [
        Strip(2, "Heads", "moving-heads", "heads", group=True),
        Strip(3, "Head 1", "moving-head-1", "heads"),
    ]
    control = XTouchControl(apc)
    active = control.feedback()
    assert bytes(active[("mcu-lcd", 2, 0)][6:13]) in (b"Long Ba", b"ong Bar")
    assert bytes(active[("mcu-lcd", 3, 1)][6:13]) == b"ACTIVE "

    apc.active = False
    inactive = control.feedback()
    assert bytes(inactive[("mcu-lcd", 2, 1)][6:13]) == b"STANDBY"
    assert bytes(inactive[("mcu-lcd", 3, 1)][6:13]) == b"STANDBY"


def test_feedback_resends_everything_after_reconnect() -> None:
    desired = {
        ("pitch", 1, 0): 10,
        ("note", 1, hw.NOTE_REC_FIRST): 127,
        ("sysex", 1, 0): tuple(hw.scribble(1, "Bar")),
    }
    sent: list[tuple] = []
    connection = 1
    feedback = XTouchFeedback(
        lambda: desired,
        lambda *values: sent.append(("note", *values)) or True,
        lambda *values: sent.append(("cc", *values)) or True,
        lambda values: sent.append(("sysex", values)) or True,
        lambda *values: sent.append(("pitch", *values)) or True,
        lambda *values: sent.append(("aftertouch", *values)) or True,
        lambda: connection,
    )
    feedback.update()
    assert len(sent) == 3
    feedback.update()
    assert len(sent) == 3
    connection = 2
    feedback.update()
    assert len(sent) == 6


def test_midi_mode_uses_cc_faders_and_colored_scribbles() -> None:
    apc = FakeApc()
    apc.strips = [
        Strip(2, "Heads", "moving-heads", "heads", group=True),
        Strip(3, "Head 1", "moving-head-1", "heads"),
    ]
    control = XTouchControl(apc, mode="midi")

    control.handle(MidiEvent("cc", 1, hw.MIDI_FADER_CC_FIRST, 100))
    assert apc.events == []
    control.handle(MidiEvent("note", 1, hw.MIDI_FADER_TOUCH_FIRST, 127))
    control.handle(MidiEvent("cc", 1, hw.MIDI_FADER_CC_FIRST, 100))
    assert apc.events == [
        (MidiEvent("cc", 2, apc_hw.CC_TRACK_FADER, 100), True)
    ]

    apc.controller.output = 0.8
    frame = control.feedback()
    assert frame[("cc", 1, hw.MIDI_FADER_CC_FIRST + 1)] == hw.level_value(0.4)
    assert frame[("cc", 1, hw.MIDI_METER_CC_FIRST + 1)] == 64
    assert frame[("sysex", 2, 0)][6] == hw.LCD_COLOURS["blue"]
    assert frame[("sysex", 2, 0)][6] == hw.LCD_COLOURS["blue"]
    assert bytes(frame[("sysex", 1, 0)][14:21]) == b"ACTIVE "

    apc.events.clear()
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SELECT_FIRST + 1, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_FLIP, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_STOP, 127))
    assert [item[0] for item in apc.events] == [
        MidiEvent("note", 3, apc_hw.NOTE_ACTIVATOR, 127),
        MidiEvent("note", 1, apc_hw.NOTE_MASTER, 127),
        MidiEvent("note", 1, apc_hw.NOTE_STOP_ALL_CLIPS, 127),
    ]
    assert ("note", 1, hw.MIDI_NOTE_DROP) in frame
    assert ("note", 1, hw.MIDI_NOTE_STOP) in frame
    assert frame[("note", 1, hw.NOTE_DROP)] == hw.LED_OFF
    assert frame[("note", 1, hw.NOTE_STOP)] == hw.LED_OFF


def test_preview_camera_and_zoom_controls_queue_browser_commands() -> None:
    apc = FakeApc()
    control = XTouchControl(apc, mode="midi")

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_RECORD, 127))
    assert apc.events[-1] == (
        MidiEvent("note", 1, apc_hw.NOTE_SESSION_RECORD, 127), True
    )
    apc.preview = True
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_RECORD, 127))
    assert len(apc.events) == 1
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_PLAY, 127))
    assert apc.events[-1] == (
        MidiEvent("note", 1, apc_hw.NOTE_SESSION_RECORD, 127), True
    )

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_RIGHT, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_UP, 127))
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_WHEEL, 65))
    assert control.camera_commands(0)[1] == [
        {"id": 1, "action": "right", "steps": 1},
        {"id": 2, "action": "up", "steps": 1},
    ]

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_ZOOM, 127))
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_WHEEL, 65))
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_WHEEL, 1))
    assert control.camera_commands(2)[1] == [
        {"id": 3, "action": "zoom", "steps": 1},
        {"id": 4, "action": "zoom", "steps": -1},
    ]
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_ZOOM)] == hw.LED_ON

    apc.preview = True
    preview_feedback = control.feedback()
    assert preview_feedback[("note", 1, hw.MIDI_NOTE_RECORD)] == hw.LED_ON
    assert preview_feedback[("note", 1, hw.MIDI_NOTE_PLAY)] == hw.LED_FLASH
    assert preview_feedback[("note", 1, hw.MIDI_NOTE_UP)] == hw.LED_ON
    apc.preview = False
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_PLAY)] == hw.LED_ON
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_RECORD)] == hw.LED_OFF


def test_held_cursor_repeats_until_release() -> None:
    now = 0.0
    control = XTouchControl(
        FakeApc(), mode="midi", clock=lambda: now
    )
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_LEFT, 127))
    assert len(control.camera_commands(0)[1]) == 1
    now = 0.24
    control.feedback()
    assert len(control.camera_commands(0)[1]) == 1
    now = 0.26
    control.feedback()
    assert len(control.camera_commands(0)[1]) == 2
    now = 0.39
    control.feedback()
    assert len(control.camera_commands(0)[1]) == 3
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_LEFT, 0))
    now = 1.0
    control.feedback()
    assert len(control.camera_commands(0)[1]) == 3


def test_tap_quantize_blackout_and_bpm_wheel() -> None:
    now = 0.0
    apc = FakeApc()
    control = XTouchControl(apc, mode="midi", clock=lambda: now)
    control.connected()
    assert apc.quantize_enabled()

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_FLIP, 127))
    assert apc.blackout is True

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_DISPLAY, 127))
    assert apc.bpm() == 128.0
    assert apc.tempo_beats() == 0.0
    now = 0.5
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_DISPLAY, 127))
    assert apc.bpm() == 128.0
    now = 1.0
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_DISPLAY, 127))
    assert apc.bpm() == 120.0
    assert apc.tempo_beats() == 0.0

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SMPTE_BEATS, 127))
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_WHEEL, 65))
    assert apc.bpm() == 120.1
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_WHEEL, 1))
    assert apc.bpm() == 120.0
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SMPTE_BEATS, 127))
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_WHEEL, 65))
    assert apc.strobe_hz == 10.5

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_GLOBAL_VIEW, 127))
    assert not apc.quantize_enabled()
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_GLOBAL_VIEW, 127))
    assert apc.quantize_enabled()


def test_track_encoder_page_controls_saturation_and_hazer_fan() -> None:
    apc = FakeApc()
    apc.strips = [Strip(track, f"Strip {track}", f"fixture-{track}") for track in range(1, 9)]
    control = XTouchControl(apc, mode="midi")
    control.connected()
    apc.active = True
    apc.encoder_values[2] = 0.5
    control._encoder_quiet_until = 0.0
    control._encoder_pickup.clear()
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_ENCODER_FIRST + 1, 64))
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_ENCODER_FIRST + 7, 96))
    assert apc.encoder_values == {2: pytest.approx(64 / 127), 8: pytest.approx(96 / 127)}

    frame = control.feedback()
    assert frame[("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_TRACK)] == hw.LED_ON
    assert frame[("cc", 1, hw.MIDI_CC_ENCODER_FIRST + 1)] == 64
    assert frame[("cc", 1, hw.MIDI_CC_ENCODER_FIRST + 7)] == 96

    control._apc.active = False
    standby = control.feedback()
    assert standby[("cc", 1, hw.MIDI_CC_ENCODER_FIRST + 1)] == 0
    assert standby[("cc", 1, hw.MIDI_CC_ENCODER_FIRST + 7)] == 0


def test_fx_live_pages_repurpose_faders_displays_and_buttons() -> None:
    apc = FakeApc()
    modifiers = FakeModifiers()
    apc.strips = [Strip(track, f"Strip {track}", f"fixture-{track}") for track in range(1, 6)]
    control = XTouchControl(apc, mode="midi", modifiers=modifiers)
    apc.fx_selected = 1
    apc.fx_fader_values[1] = {
        1: ("speed", "RATE", 0.6, "2b"),
        2: ("size", "SIZE", 0.4, "40%"),
    }

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_FX, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_FADER_TOUCH_FIRST, 127))
    control.handle(MidiEvent("cc", 1, hw.MIDI_FADER_CC_FIRST, 64))
    assert apc.fx_fader_values[1][1][2] == pytest.approx(64 / 127)
    control.handle(MidiEvent("note", 1, hw.MIDI_FADER_TOUCH_FIRST, 0))
    fx = control.feedback()
    assert fx[("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_FX)] == hw.LED_ON
    assert fx[("cc", 1, hw.MIDI_FADER_CC_FIRST)] == 64
    assert bytes(fx[("sysex", 1, 0)][7:14]) == b"RATE   "
    assert bytes(fx[("sysex", 1, 0)][14:21]) == b"2b     "

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_LIVE, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_FADER_TOUCH_FIRST + 2, 127))
    control.handle(MidiEvent("cc", 1, hw.MIDI_FADER_CC_FIRST + 2, 32))
    assert modifiers.values[3] == pytest.approx(32 / 127)
    control.handle(MidiEvent("note", 1, hw.MIDI_FADER_TOUCH_FIRST + 2, 0))
    live = control.feedback()
    assert live[("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_LIVE)] == hw.LED_ON
    assert bytes(live[("sysex", 3, 0)][7:14]) == b"TINT R "
    assert bytes(live[("sysex", 3, 0)][14:21]) == b"064    "

    apc.preview = True
    apc.events.clear()
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_PLAY, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_ZOOM, 127))
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_WHEEL, 65))
    assert apc.events == [
        (MidiEvent("note", 1, apc_hw.NOTE_SESSION_RECORD, 127), True)
    ]
    assert control.camera_commands(0)[1][-1]["action"] == "zoom"


def test_show_events_switch_pages_and_sequence_display_uses_progress() -> None:
    apc = FakeApc()
    control = XTouchControl(apc, mode="midi", modifiers=FakeModifiers())
    control.connected()

    apc.scene = "blue"
    control.feedback()
    assert control.feedback()[
        ("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_LIVE)
    ] == hw.LED_ON

    apc.fx_runs = True
    apc.fx_selected = 1
    control.feedback()
    assert control.feedback()[
        ("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_FX)
    ] == hw.LED_ON

    apc.sequence = {
        "id": "show", "step_index": 2, "step_count": 8,
        "timing": "beats", "until_next": 3.2, "waiting": False,
    }
    apc.scene = "green"
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_LIVE, 127))
    live = control.feedback()
    assert live[("segment-display", 0, 0)] == tuple(
        hw.sequence_segment_display(apc.sequence, apc.bpm())
    )

    apc.fx_runs = True
    apc.fx_selected = 1
    before = len(apc.events)
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_FX, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_STOP, 127))
    assert apc.events[before:] == [
        (MidiEvent("note", 1, apc_hw.NOTE_STOP_ALL_CLIPS, 127), True)
    ]


def test_live_tint_pad_picker_uses_rgb_rec_channels() -> None:
    apc = FakeApc()
    modifiers = FakeModifiers()
    apc.strips = [Strip(track, f"Strip {track}", f"fixture-{track}") for track in range(1, 6)]
    control = XTouchControl(apc, mode="midi", modifiers=modifiers)
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_LIVE, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_REC_FIRST + 2, 127))
    assert apc.live_colour_picker_active()
    frame = control.feedback()
    assert frame[("note", 1, hw.MIDI_NOTE_REC_FIRST + 2)] in (hw.LED_ON, hw.LED_OFF)
    assert frame[("note", 1, hw.MIDI_NOTE_SELECT_FIRST + 2)] == hw.LED_OFF
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_REC_FIRST + 4, 127))
    assert not apc.live_colour_picker_active()

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_REC_FIRST + 3, 127))
    assert apc.live_colour_picker_active()
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_REC_FIRST + 2, 127))
    assert not apc.live_colour_picker_active()


def test_track_rec_toggles_component_colour_picker_closed() -> None:
    apc = FakeApc()
    apc.strips = [Strip(1, "Bar", "bar")]
    control = XTouchControl(apc, mode="midi")
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_REC_FIRST, 127))
    assert apc.colour_component_open == (1, False)
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_REC_FIRST, 127))
    assert apc.colour_component_open is None
    assert apc.colour_components == [(1, False), (1, False)]


def test_cancel_resets_live_modifiers_and_is_lit_only_on_live_page() -> None:
    apc = FakeApc()
    modifiers = FakeModifiers()
    modifiers.values.update({1: 0.0, 2: 1.0, 3: 0.2})
    reset_count = 0

    def reset():
        nonlocal reset_count
        reset_count += 1

    modifiers.reset = reset
    control = XTouchControl(apc, mode="midi", modifiers=modifiers)
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_CANCEL)] == hw.LED_OFF
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_ENCODER_ASSIGN_LIVE, 127))
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_CANCEL)] == hw.LED_ON
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_CANCEL, 127))
    assert reset_count == 1


def test_encoder_soft_pickup_ignores_initial_ring_reports() -> None:
    now = 0.0
    apc = FakeApc()
    control = XTouchControl(apc, mode="midi", clock=lambda: now)
    control.connected()
    apc.encoder_values[1] = 1.0
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_ENCODER_FIRST, 0))
    assert apc.encoder_values[1] == 1.0
    now = 1.1
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_ENCODER_FIRST, 0))
    assert apc.encoder_values[1] == 1.0
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_ENCODER_FIRST, 64))
    assert apc.encoder_values[1] == 1.0
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_ENCODER_FIRST, 127))
    assert apc.encoder_values[1] == 1.0
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_ENCODER_FIRST, 64))
    assert apc.encoder_values[1] == pytest.approx(64 / 127)


def test_standalone_scribble_colours_are_unique() -> None:
    apc = FakeApc()
    apc.strips = [
        Strip(1, "Wash", "led-bar-1"),
        Strip(8, "Hazer", "hazer-1"),
    ]
    frame = XTouchControl(apc, mode="midi").feedback()
    assert frame[("sysex", 1, 0)][6] == hw.LCD_COLOURS["yellow"]
    assert frame[("sysex", 2, 0)][6] == hw.LCD_COLOURS["cyan"]


def test_ring_channel_inserts_shifts_bank_scrolls_and_closes() -> None:
    apc = FakeApc()
    apc.strips = [Strip(track, f"Strip {track}", f"fixture-{track}", "heads" if 2 <= track <= 4 else None)
                  for track in range(1, 9)]
    control = XTouchControl(apc, mode="midi")
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_OPTION, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SELECT_FIRST + 2, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_OPTION, 0))
    assert control._visible_bank()[:5] == [
        BankChannel(1), BankChannel(2), BankChannel(3), BankChannel(3, True), BankChannel(4)
    ]
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_CHANNEL_RIGHT)] == hw.LED_ON
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_OPTION)] == hw.LED_FLASH

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_CHANNEL_RIGHT, 127))
    assert control._bank_offset == 1
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_CHANNEL_LEFT)] == hw.LED_ON
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SELECT_FIRST + 2, 127))
    assert control._ring_channels == []
    assert control._bank_offset == 0
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_OPTION)] == hw.LED_ON


def test_ring_channel_fader_strobe_flash_and_colour_use_ring_component() -> None:
    apc = FakeApc()
    apc.strips = [Strip(track, f"Strip {track}", f"fixture-{track}", "heads" if 2 <= track <= 4 else None)
                  for track in range(1, 9)]
    control = XTouchControl(apc, mode="midi")
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_OPTION, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SELECT_FIRST + 2, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_OPTION, 0))

    control.handle(MidiEvent("note", 1, hw.MIDI_FADER_TOUCH_FIRST + 3, 127))
    control.handle(MidiEvent("cc", 1, hw.MIDI_FADER_CC_FIRST + 3, 80))
    assert apc.component_values[3, True] == pytest.approx(80 / 127)
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SOLO_FIRST + 3, 127))
    assert apc.component_strobes[3, True]
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_MUTE_FIRST + 3, 127))
    assert apc.flash_components[-1] == (3, True, True)
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_REC_FIRST + 3, 127))
    assert apc.colour_components[-1] == (3, True)


def test_control_modifier_selects_head_and_routes_arrows_and_wheel() -> None:
    apc = FakeApc()
    apc.strips = [
        Strip(2, "Heads", "moving-heads", "heads", group=True),
        Strip(3, "Head 1", "moving-head-1", "heads"),
        Strip(4, "Head 2", "moving-head-2", "heads"),
    ]
    control = XTouchControl(apc, mode="midi")
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_CONTROL, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SELECT_FIRST + 1, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_CONTROL, 0))
    assert control._move_track == 3

    apc.events.clear()
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_RIGHT, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_RIGHT, 0))
    assert apc.events[-1][0].number == 80
    assert control._move_direction == "right"
    apc._beats = 0.6
    arrows = control.feedback()
    assert arrows[("note", 1, hw.MIDI_NOTE_RIGHT)] == hw.LED_OFF
    assert arrows[("note", 1, hw.MIDI_NOTE_LEFT)] == hw.LED_ON
    assert arrows[("note", 1, hw.MIDI_NOTE_UP)] == hw.LED_ON
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_WHEEL, 65))
    assert apc.events[-1][0].number == 80

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_DOWN, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_DOWN, 0))
    control.handle(MidiEvent("cc", 1, hw.MIDI_CC_WHEEL, 1))
    assert apc.events[-1][0].number == 81
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_CONTROL)] == hw.LED_OFF
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_ZOOM)] == hw.LED_OFF

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_CONTROL, 127))
    assert control._move_track is None
    assert control.feedback()[("note", 1, hw.MIDI_NOTE_CONTROL)] == hw.LED_ON

    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_CONTROL, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SELECT_FIRST + 1, 127))
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_CONTROL, 0))
    assert control._move_track == 3
    control.handle(MidiEvent("note", 1, hw.MIDI_NOTE_SELECT_FIRST + 1, 127))
    assert control._move_track is None
