"""Behringer X-Touch controller adapter.

Input is translated into the existing APC strip commands so both controllers
share one source of lighting state. Fader feedback intentionally reads the
logical/static strip level; FX and held render-time overrides only appear on
the channel meters.
"""

import time
from collections import deque
from dataclasses import dataclass
from threading import RLock
from typing import Literal, Optional, TypedDict

from . import apc40 as apc_hw
from . import x_touch as hw
from .apc40_control import Apc40Control
from .midi_control import MidiEvent
from .tempo import MAX_BPM, MIN_BPM, TAP_RESET_SECONDS, TAP_MEMORY
from .live_modifiers import LiveModifiers

BLINK_SECONDS = 0.5
CAMERA_REPEAT_INITIAL_SECONDS = 0.25
CAMERA_REPEAT_SECONDS = 0.12
MOVE_STEP = 1 / 64
ENCODER_QUIET_SECONDS = 1.0
ENCODER_PICKUP_TOLERANCE = 1 / 127
XTouchMode = Literal["mc", "midi"]
EncoderPage = Literal["track", "fx", "live"]

STRIP_COLOURS = {
    "heads": "blue",
    "spots": "magenta",
}
TRACK_COLOURS = {
    1: "yellow",
    8: "cyan",
}
PARAMETER_COLOURS = {
    "speed": "yellow",
    "size": "red",
    "shape": "magenta",
    "spread": "blue",
    "softness": "cyan",
    "maximum": "green",
}

FeedbackKey = tuple[str, int, int]
FeedbackValue = int | tuple[int, ...]
FeedbackState = dict[FeedbackKey, FeedbackValue]
CameraAction = Literal["left", "right", "up", "down", "zoom"]


@dataclass(frozen=True)
class BankChannel:
    track: int
    ring: bool = False


class CameraCommand(TypedDict):
    id: int
    action: CameraAction
    steps: int


class XTouchControl:
    def __init__(
        self,
        apc: Apc40Control,
        *,
        clock=time.monotonic,
        mode: XTouchMode = "mc",
        modifiers: Optional[LiveModifiers] = None,
    ) -> None:
        self._apc = apc
        self._clock = clock
        self._mode = mode
        self._lock = RLock()
        self._touched: set[int] = set()
        self._master_touched = False
        self._zoom_active = False
        self._bpm_active = False
        self._camera_commands: deque[CameraCommand] = deque(maxlen=100)
        self._camera_command_id = 0
        self._held_camera: set[CameraAction] = set()
        self._camera_repeat_at = 0.0
        self._tap_times: list[float] = []
        self._encoder_page: EncoderPage = "track"
        self._modifiers = modifiers
        self._encoder_physical: dict[int, float] = {}
        self._encoder_pickup: set[int] = set(range(1, hw.TRACKS + 1))
        self._encoder_quiet_until = 0.0
        self._last_scene: Optional[str] = None
        self._last_sequence: Optional[str] = None
        self._last_fx_tracks: frozenset[int] = frozenset()
        self._marquee_anchor: dict[tuple[str, int], float] = {}
        self._ring_channels: list[int] = []
        self._bank_offset = 0
        self._option_held = False
        self._option_used = False
        self._held_flashes: dict[int, BankChannel] = {}
        self._control_held = False
        self._move_track: Optional[int] = None
        self._move_axis: Literal["pan", "tilt"] = "pan"
        self._move_direction: Optional[CameraAction] = None

    def connected(self) -> None:
        """Forget physical touch state after a reconnect."""
        with self._lock:
            self._touched.clear()
            self._master_touched = False
            self._zoom_active = False
            self._bpm_active = False
            self._held_camera.clear()
            self._camera_repeat_at = 0.0
            self._tap_times.clear()
            self._apc.set_quantize(True)
            self._encoder_physical.clear()
            self._encoder_pickup.update(range(1, hw.TRACKS + 1))
            self._encoder_quiet_until = self._clock() + ENCODER_QUIET_SECONDS
            self._last_scene = self._apc.active_scene()
            sequence = self._apc.sequence_status()
            self._last_sequence = sequence["id"] if sequence else None
            self._last_fx_tracks = frozenset(self._apc.running_fx_tracks())
            self._ring_channels.clear()
            self._bank_offset = 0
            self._option_held = False
            self._option_used = False
            self._held_flashes.clear()
            self._control_held = False
            self._move_track = None
            self._move_axis = "pan"
            self._move_direction = None

    def touched(self, track: int) -> bool:
        with self._lock:
            return track in self._touched

    def master_touched(self) -> bool:
        with self._lock:
            return self._master_touched

    def _bank(self) -> list[BankChannel]:
        channels: list[BankChannel] = []
        for strip in self._apc.strips:
            channels.append(BankChannel(strip.track))
            if strip.track in self._ring_channels:
                channels.append(BankChannel(strip.track, True))
        return channels

    def _strip(self, track: int):
        return next((strip for strip in self._apc.strips if strip.track == track), None)

    def _visible_bank(self) -> list[BankChannel | None]:
        bank = self._bank()
        self._bank_offset = min(self._bank_offset, max(0, len(bank) - hw.TRACKS))
        visible: list[BankChannel | None] = list(
            bank[self._bank_offset:self._bank_offset + hw.TRACKS]
        )
        return visible + [None] * (hw.TRACKS - len(visible))

    def _slot_channel(self, slot: int) -> BankChannel | None:
        if not 1 <= slot <= hw.TRACKS:
            return None
        return self._visible_bank()[slot - 1]

    def _toggle_ring_channel(self, track: int) -> None:
        strip = self._strip(track)
        if (
            strip is None
            or not self._apc.ring_available(track)
            or strip.family != "heads"
        ):
            return
        if track in self._ring_channels:
            self._ring_channels.remove(track)
            self._apc.select_component(track, ring=False)
        else:
            self._ring_channels.append(track)
            self._ring_channels.sort()
        self._bank_offset = min(self._bank_offset, max(0, len(self._bank()) - hw.TRACKS))

    def _close_ring_channel(self, track: int) -> None:
        if track in self._ring_channels:
            self._ring_channels.remove(track)
            self._apc.select_component(track, ring=False)
        self._bank_offset = min(self._bank_offset, max(0, len(self._bank()) - hw.TRACKS))

    def camera_commands(self, after: int | None) -> tuple[int, list[CameraCommand]]:
        with self._lock:
            latest = self._camera_command_id
            if after is None:
                return latest, []
            return latest, [
                dict(command) for command in self._camera_commands
                if command["id"] > after
            ]

    def _camera(self, action: CameraAction, steps: int = 1) -> None:
        with self._lock:
            self._camera_command_id += 1
            self._camera_commands.append({
                "id": self._camera_command_id,
                "action": action,
                "steps": steps,
            })

    def _repeat_camera(self) -> None:
        with self._lock:
            actions = tuple(self._held_camera)
            due = self._clock() >= self._camera_repeat_at
            if not actions or not due:
                return
            self._camera_repeat_at = self._clock() + CAMERA_REPEAT_SECONDS
        for action in actions:
            if self._move_track is not None:
                self._nudge_move(action)
            else:
                self._camera(action)

    def _nudge_move(self, action: CameraAction) -> None:
        if self._move_track is None:
            return
        if action in ("left", "right"):
            self._move_axis = "pan"
        elif action in ("up", "down"):
            self._move_axis = "tilt"
        else:
            return
        self._move_direction = action
        direction = -1 if action in ("left", "up") else 1
        self._apc.nudge_move(
            self._move_track, self._move_axis, direction * MOVE_STEP
        )

    def handle(self, event: MidiEvent, virtual: bool = False) -> None:
        if self._mode == "midi" and event.kind == "cc":
            self._cc(event, virtual)
        elif self._mode == "mc" and event.kind == "pitch":
            self._pitch(event, virtual)
        elif event.kind == "note":
            self._note(event, virtual)

    def _pitch(self, event: MidiEvent, virtual: bool) -> None:
        value = event.value / hw.PITCH_MAX
        midi_value = round(value * 127)
        if 1 <= event.channel <= hw.TRACKS:
            track = event.channel
            with self._lock:
                touched = track in self._touched
            if touched or virtual:
                self._apc.handle(
                    MidiEvent("cc", track, apc_hw.CC_TRACK_FADER, midi_value),
                    virtual=True,
                )
        elif event.channel == hw.TRACKS + 1:
            with self._lock:
                touched = self._master_touched
            if touched or virtual:
                self._apc.handle(
                    MidiEvent("cc", 1, apc_hw.CC_MASTER_FADER, midi_value),
                    virtual=True,
                )

    def _cc(self, event: MidiEvent, virtual: bool) -> None:
        if (
            self._mode == "midi"
            and event.number == hw.MIDI_CC_WHEEL
            and event.value in (1, 65)
        ):
            steps = 1 if event.value == 65 else -1
            if self._move_track is not None:
                self._apc.nudge_move(
                    self._move_track, self._move_axis, steps * MOVE_STEP
                )
            elif self._zoom_active:
                self._camera("zoom", steps)
            elif self._bpm_active:
                self._apc.adjust_bpm(steps * 0.1)
            else:
                self._apc.adjust_strobe_hz(steps * 0.5)
            return
        encoder = hw.channel_index(event.number, hw.MIDI_CC_ENCODER_FIRST)
        if encoder is not None and self._mode == "midi" and self._encoder_page in ("fx", "live"):
            if self._encoder_page == "fx":
                track = self._apc.fx_track()
                if track is not None:
                    self._apc.set_fx_fader(track, encoder, event.value / 127.0)
                    self._marquee_anchor[("value", encoder)] = self._clock()
            elif self._modifiers is not None:
                self._modifiers.set_fader(encoder, event.value / 127.0)
                self._marquee_anchor[("value", encoder)] = self._clock()
            return
        if encoder is not None and self._encoder_page == "track":
            channel = (
                self._slot_channel(encoder)
                if self._mode == "midi"
                else BankChannel(encoder)
            )
            if channel is None or channel.ring:
                return
            track = channel.track
            value = event.value / 127.0
            previous = self._encoder_physical.get(encoder)
            self._encoder_physical[encoder] = value
            if self._clock() < self._encoder_quiet_until:
                return
            if encoder in self._encoder_pickup:
                target = self._apc.saturation(track) if self._apc.is_active(track) else None
                caught = (
                    target is None
                    or abs(value - target) <= ENCODER_PICKUP_TOLERANCE
                    or (
                        previous is not None
                        and (previous - target) * (value - target) < 0
                    )
                )
                if not caught:
                    return
                self._encoder_pickup.discard(encoder)
            self._apc.set_track_encoder(track, value)
            return
        slot = hw.channel_index(event.number, hw.MIDI_FADER_CC_FIRST)
        if slot is not None:
            with self._lock:
                touched = slot in self._touched
            if touched or virtual:
                if self._mode == "midi" and self._encoder_page == "track":
                    channel = self._slot_channel(slot)
                    if channel is not None:
                        if channel.ring:
                            self._apc.set_component_intensity(
                                channel.track, event.value / 127.0, ring=True
                            )
                        else:
                            self._apc.handle(
                                MidiEvent(
                                    "cc", channel.track,
                                    apc_hw.CC_TRACK_FADER, event.value,
                                ),
                                virtual=True,
                            )
                elif self._mode == "midi" and self._encoder_page == "fx":
                    selected = self._apc.fx_track()
                    if selected is not None:
                        self._apc.set_fx_fader(selected, slot, event.value / 127.0)
                        self._marquee_anchor[("value", slot)] = self._clock()
                elif self._mode == "midi" and self._encoder_page == "live":
                    if self._modifiers is not None:
                        self._modifiers.set_fader(slot, event.value / 127.0)
                        self._marquee_anchor[("value", slot)] = self._clock()
                else:
                    self._apc.handle(
                        MidiEvent("cc", slot, apc_hw.CC_TRACK_FADER, event.value),
                        virtual=True,
                    )
            return
        if event.number == hw.MIDI_MASTER_FADER_CC:
            with self._lock:
                touched = self._master_touched
            if touched or virtual:
                self._apc.handle(
                    MidiEvent("cc", 1, apc_hw.CC_MASTER_FADER, event.value),
                    virtual=True,
                )

    def _note(self, event: MidiEvent, virtual: bool) -> None:
        number = event.number
        pressed = event.value > 0
        if self._mode == "midi" and number == hw.MIDI_NOTE_CONTROL:
            if pressed:
                with self._lock:
                    if self._move_track is not None:
                        self._move_track = None
                        self._control_held = False
                    else:
                        self._control_held = True
            else:
                self._control_held = False
            return
        if self._mode == "midi" and number == hw.MIDI_NOTE_OPTION:
            if pressed:
                with self._lock:
                    self._option_held = True
                    self._option_used = False
            else:
                with self._lock:
                    close_all = self._option_held and not self._option_used
                    self._option_held = False
                if close_all:
                    for track in list(self._ring_channels):
                        self._close_ring_channel(track)
                    self._bank_offset = 0
            return
        if (
            self._mode == "midi"
            and self._encoder_page == "track"
            and number in (hw.MIDI_NOTE_CHANNEL_LEFT, hw.MIDI_NOTE_CHANNEL_RIGHT)
        ):
            if not pressed:
                return
            maximum = max(0, len(self._bank()) - hw.TRACKS)
            if number == hw.MIDI_NOTE_CHANNEL_LEFT:
                self._bank_offset = max(0, self._bank_offset - 1)
            else:
                self._bank_offset = min(maximum, self._bank_offset + 1)
            return
        touch_first = (
            hw.MIDI_FADER_TOUCH_FIRST
            if self._mode == "midi" else hw.NOTE_FADER_TOUCH_FIRST
        )
        track = hw.channel_index(number, touch_first)
        if track is not None:
            with self._lock:
                if pressed:
                    self._touched.add(track)
                else:
                    self._touched.discard(track)
            return
        master_touch = (
            hw.MIDI_MASTER_TOUCH if self._mode == "midi" else hw.NOTE_MASTER_TOUCH
        )
        if number == master_touch:
            with self._lock:
                self._master_touched = pressed
            return

        rec_first, solo_first, mute_first, select_first, encoder_first = (
            (
                hw.MIDI_NOTE_REC_FIRST,
                hw.MIDI_NOTE_SOLO_FIRST,
                hw.MIDI_NOTE_MUTE_FIRST,
                hw.MIDI_NOTE_SELECT_FIRST,
                hw.MIDI_NOTE_ENCODER_PUSH_FIRST,
            )
            if self._mode == "midi"
            else (
                hw.NOTE_REC_FIRST,
                hw.NOTE_SOLO_FIRST,
                hw.NOTE_MUTE_FIRST,
                hw.NOTE_SELECT_FIRST,
                hw.NOTE_ENCODER_PUSH_FIRST,
            )
        )
        if (slot := hw.channel_index(number, mute_first)) is not None:
            if pressed and self._mode == "midi" and self._encoder_page != "track":
                return
            channel = self._slot_channel(slot) if self._mode == "midi" else BankChannel(slot)
            if channel is None:
                return
            if pressed:
                self._held_flashes[slot] = channel
            held_channel = self._held_flashes.pop(slot, channel) if not pressed else channel
            self._apc.flash_component(
                held_channel.track, pressed, ring=held_channel.ring
            )
            return
        camera_notes: dict[int, CameraAction] = {
            hw.MIDI_NOTE_UP: "up",
            hw.MIDI_NOTE_DOWN: "down",
            hw.MIDI_NOTE_LEFT: "left",
            hw.MIDI_NOTE_RIGHT: "right",
        }
        if self._mode == "midi" and number in camera_notes:
            action = camera_notes[number]
            if pressed:
                with self._lock:
                    first = action not in self._held_camera
                    self._held_camera.add(action)
                    if first:
                        self._camera_repeat_at = (
                            self._clock() + CAMERA_REPEAT_INITIAL_SECONDS
                        )
                if first:
                    if self._move_track is not None:
                        self._nudge_move(action)
                    else:
                        self._camera(action)
            else:
                with self._lock:
                    self._held_camera.discard(action)
            return
        if self._mode == "midi" and number == hw.MIDI_NOTE_DISPLAY and pressed:
            self._tap_tempo()
            return
        if self._mode == "midi" and number == hw.MIDI_NOTE_SMPTE_BEATS and pressed:
            if self._move_track is not None:
                return
            self._bpm_active = not self._bpm_active
            if self._bpm_active:
                self._zoom_active = False
            return
        if (
            self._mode == "midi"
            and number == hw.MIDI_NOTE_CANCEL
            and pressed
            and self._modifiers is not None
        ):
            self._modifiers.reset()
            return
        if (
            self._mode == "midi"
            and number == hw.MIDI_NOTE_ENCODER_ASSIGN_TRACK
            and pressed
        ):
            self._encoder_page = "track"
            self._apc.open_live_colour_picker(None)
            return
        if (
            self._mode == "midi"
            and number == hw.MIDI_NOTE_ENCODER_ASSIGN_FX
            and pressed
        ):
            self._encoder_page = "fx"
            self._apc.open_live_colour_picker(None)
            return
        if (
            self._mode == "midi"
            and number == hw.MIDI_NOTE_ENCODER_ASSIGN_LIVE
            and pressed
        ):
            self._encoder_page = "live"
            return
        if self._mode == "midi" and number == hw.MIDI_NOTE_GLOBAL_VIEW and pressed:
            self._apc.set_quantize(not self._apc.quantize_enabled())
            return
        if self._mode == "midi" and number == hw.MIDI_NOTE_FLIP and pressed:
            self._apc.handle(
                MidiEvent("note", 1, apc_hw.NOTE_MASTER, 127),
                virtual=True,
            )
            return
        if self._mode == "midi" and number == hw.MIDI_NOTE_RECORD and pressed:
            if not self._apc.preview_active():
                self._apc.handle(
                    MidiEvent("note", 1, apc_hw.NOTE_SESSION_RECORD, 127),
                    virtual=True,
                )
            return
        if self._mode == "midi" and number == hw.MIDI_NOTE_PLAY and pressed:
            if self._apc.preview_active():
                self._apc.handle(
                    MidiEvent("note", 1, apc_hw.NOTE_SESSION_RECORD, 127),
                    virtual=True,
                )
            return
        if self._mode == "midi" and number == hw.MIDI_NOTE_ZOOM and pressed:
            if self._move_track is not None:
                return
            with self._lock:
                self._zoom_active = not self._zoom_active
                if self._zoom_active:
                    self._bpm_active = False
            return
        if self._mode == "midi" and number == hw.MIDI_NOTE_STOP and pressed:
            self._apc.handle(
                MidiEvent("note", 1, apc_hw.NOTE_STOP_ALL_CLIPS, 127),
                virtual=True,
            )
            return
        if not pressed:
            return
        if self._encoder_page != "track":
            if (
                self._encoder_page == "live"
                and self._mode == "midi"
                and 3 <= (track := hw.channel_index(number, rec_first) or 0) <= 5
                and self._modifiers is not None
            ):
                def choose_tint(pad: int) -> None:
                    colour = apc_hw.colour_pad(pad)
                    if colour is None:
                        self._modifiers.set_tint_colour(0.0, 0.0)
                    else:
                        self._modifiers.set_tint_colour(*colour)

                if self._apc.live_colour_picker_active():
                    self._apc.open_live_colour_picker(None)
                else:
                    self._apc.open_live_colour_picker(choose_tint)
            return
        if (slot := hw.channel_index(number, select_first)) is not None:
            channel = self._slot_channel(slot) if self._mode == "midi" else BankChannel(slot)
            if channel is None:
                return
            if self._mode == "midi" and self._option_held and not channel.ring:
                self._toggle_ring_channel(channel.track)
                self._option_used = True
                return
            if channel.ring:
                self._close_ring_channel(channel.track)
                return
            if self._control_held or self._move_track is not None:
                if self._move_track == channel.track:
                    self._move_track = None
                    return
                if self._apc.is_active(channel.track) and any(
                    {"pan", "tilt"} <= set(fixture.mode.attributes())
                    for fixture in self._apc.fixtures(channel.track)
                ):
                    self._move_track = channel.track
                    self._move_axis = "pan"
                    self._move_direction = None
                    self._zoom_active = False
                    self._bpm_active = False
                return
            target = MidiEvent("note", channel.track, apc_hw.NOTE_ACTIVATOR, 127)
        elif (slot := hw.channel_index(number, rec_first)) is not None:
            channel = self._slot_channel(slot) if self._mode == "midi" else BankChannel(slot)
            if channel is None:
                return
            self._apc.open_component_colour(channel.track, ring=channel.ring)
            return
        elif (slot := hw.channel_index(number, solo_first)) is not None:
            channel = self._slot_channel(slot) if self._mode == "midi" else BankChannel(slot)
            if channel is None:
                return
            self._apc.toggle_component_strobe(channel.track, ring=channel.ring)
            return
        elif (track := hw.channel_index(number, encoder_first)) is not None:
            channel = self._slot_channel(track) if self._mode == "midi" else BankChannel(track)
            if channel is not None:
                self._apc.select_component(channel.track, ring=channel.ring)
                self._apc.select_fx_track(channel.track)
            return
        elif self._mode == "mc" and number == hw.NOTE_DROP:
            target = MidiEvent("note", 1, apc_hw.NOTE_MASTER, 127)
        elif number == (
            hw.MIDI_NOTE_STOP if self._mode == "midi" else hw.NOTE_STOP
        ):
            target = MidiEvent("note", 1, apc_hw.NOTE_STOP_ALL_CLIPS, 127)
        else:
            return
        self._apc.handle(target, virtual=True)

    def _tap_tempo(self) -> None:
        now = self._clock()
        self._tap_times = [
            tap for tap in self._tap_times
            if now - tap <= TAP_RESET_SECONDS
        ][-TAP_MEMORY:]
        self._tap_times.append(now)
        if len(self._tap_times) >= 3:
            interval = (
                self._tap_times[-1] - self._tap_times[0]
            ) / (len(self._tap_times) - 1)
            if interval > 0:
                bpm = min(MAX_BPM, max(MIN_BPM, round(60.0 / interval, 1)))
                self._apc.set_bpm(bpm)
        self._apc.reset_beat_grid()

    def feedback(self) -> FeedbackState:
        self._repeat_camera()
        self._update_page_from_show()
        state: FeedbackState = {}
        blink_on = int(self._clock() / BLINK_SECONDS) % 2 == 0
        transition_active = self._apc.controller.transition_active()
        beats = self._apc.tempo_beats()
        bpm = self._apc.bpm()
        if beats is not None and bpm is not None:
            sequence = (
                self._apc.sequence_status()
                if self._encoder_page == "live"
                else None
            )
            if sequence is not None:
                state[("segment-display", 0, 0)] = tuple(
                    hw.sequence_segment_display(sequence, bpm)
                )
            else:
                phase = beats % 1.0
                state[("segment-display", 0, 0)] = tuple(
                    hw.segment_display(bpm, beats, tap_on=phase < apc_hw.BEAT_FLASH)
                )
        position_blink = (
            beats is not None and beats % 1.0 < 0.5
        )
        if self._mode == "midi" and self._encoder_page == "track":
            display_channels = self._visible_bank()
        else:
            display_channels = [BankChannel(strip.track) for strip in self._apc.strips]
        rec_first, solo_first, mute_first, select_first, encoder_first = (
            (
                hw.MIDI_NOTE_REC_FIRST,
                hw.MIDI_NOTE_SOLO_FIRST,
                hw.MIDI_NOTE_MUTE_FIRST,
                hw.MIDI_NOTE_SELECT_FIRST,
                hw.MIDI_NOTE_ENCODER_PUSH_FIRST,
            )
            if self._mode == "midi"
            else (
                hw.NOTE_REC_FIRST,
                hw.NOTE_SOLO_FIRST,
                hw.NOTE_MUTE_FIRST,
                hw.NOTE_SELECT_FIRST,
                hw.NOTE_ENCODER_PUSH_FIRST,
            )
        )
        for slot_number, channel in enumerate(display_channels, 1):
            if channel is None:
                for first in (rec_first, solo_first, mute_first, select_first, encoder_first):
                    state[("note", hw.CHANNEL, first + slot_number - 1)] = hw.LED_OFF
                state[("cc", hw.CHANNEL, hw.MIDI_FADER_CC_FIRST + slot_number - 1)] = 0
                state[("sysex", slot_number, 0)] = tuple(
                    hw.scribble(slot_number, "", "STANDBY", "white")
                )
                continue
            track, ring = channel.track, channel.ring
            strip = self._strip(track)
            if strip is None:
                continue
            active = self._apc.is_active(track)
            slot = slot_number
            if self._encoder_page == "track":
                state[("note", hw.CHANNEL, select_first + slot - 1)] = (
                    hw.LED_ON
                    if self._move_track == track and not ring and position_blink
                    else hw.LED_ON if active and self._move_track is None
                    else hw.LED_OFF
                )
                colour_selected = self._apc.selected() == track and (
                    self._apc.ring_selected(track) == ring
                )
                state[("note", hw.CHANNEL, rec_first + slot - 1)] = (
                    hw.LED_ON if colour_selected and blink_on else hw.LED_OFF
                )
                state[("note", hw.CHANNEL, solo_first + slot - 1)] = (
                    hw.LED_ON
                    if active and self._apc.component_strobe_on(track, ring=ring)
                    else hw.LED_OFF
                )
                state[("note", hw.CHANNEL, mute_first + slot - 1)] = (
                    hw.LED_ON
                    if self._apc.flash_held(track, ring=ring)
                    else hw.LED_OFF
                )
            else:
                tint_picker = (
                    self._encoder_page == "live"
                    and self._apc.live_colour_picker_active()
                    and 3 <= track <= 5
                )
                state[("note", hw.CHANNEL, rec_first + slot - 1)] = (
                    hw.LED_ON if tint_picker and blink_on else hw.LED_OFF
                )
                state[("note", hw.CHANNEL, solo_first + slot - 1)] = hw.LED_OFF
                state[("note", hw.CHANNEL, mute_first + slot - 1)] = hw.LED_OFF
                state[("note", hw.CHANNEL, select_first + slot - 1)] = hw.LED_OFF
            selected_fx = self._apc.fx_track() == track
            running_fx = self._apc.effect_running(track)
            if selected_fx and running_fx:
                stop_led = hw.LED_FLASH
            elif running_fx:
                stop_led = hw.LED_ON
            else:
                stop_led = hw.LED_OFF
            state[("note", hw.CHANNEL, encoder_first + slot - 1)] = stop_led

            if not transition_active and not self.touched(slot):
                value = (
                    self._apc.component_level(track, ring=ring)
                    if self._encoder_page == "track"
                    else self._page_fader_level(slot)
                )
                if value is not None:
                    if self._mode == "midi":
                        state[
                            ("cc", hw.CHANNEL, hw.MIDI_FADER_CC_FIRST + slot - 1)
                        ] = hw.level_value(value)
                    else:
                        state[("pitch", slot, 0)] = hw.pitch_value(value)
            meter = self._meter_level(track, ring=ring)
            if self._mode == "midi":
                state[
                    ("cc", hw.CHANNEL, hw.MIDI_METER_CC_FIRST + slot - 1)
                ] = hw.midi_meter_value(meter)
            else:
                state[("aftertouch", hw.CHANNEL, slot)] = hw.meter_value(slot, meter)

            if self._encoder_page == "track" and ring:
                upper = {
                    2: "MH Ring",
                    3: "MH1 Ring",
                    4: "MH2 Ring",
                }.get(track, "Ring")
                lower = "ACTIVE" if active else "STANDBY"
                page_colour = "cyan"
            else:
                upper, lower, page_colour = self._page_scribble(track, active)
            if self._mode == "midi":
                colour = (
                    STRIP_COLOURS.get(
                        strip.family,
                        TRACK_COLOURS.get(track, "green"),
                    )
                    if active else "white"
                )
                if self._encoder_page != "track" or ring:
                    colour = page_colour
                state[("sysex", slot, 0)] = tuple(
                    hw.scribble(slot, upper, lower, colour)
                )
            else:
                state[("mcu-lcd", track, 0)] = tuple(
                    hw.mcu_scribble_line(track, upper, lower=False)
                )
                state[("mcu-lcd", track, 1)] = tuple(
                    hw.mcu_scribble_line(track, lower, lower=True)
                )

        if not self.master_touched():
            if self._mode == "midi":
                state[("cc", hw.CHANNEL, hw.MIDI_MASTER_FADER_CC)] = hw.level_value(
                    self._apc.master()
                )
            else:
                state[("pitch", hw.TRACKS + 1, 0)] = hw.pitch_value(self._apc.master())
        if self._mode == "midi":
            # Clear LEDs that the previous MC mapping may have left latched.
            state[("note", hw.CHANNEL, hw.NOTE_DROP)] = hw.LED_OFF
            state[("note", hw.CHANNEL, hw.NOTE_STOP)] = hw.LED_OFF
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_RECORD)] = (
                hw.LED_ON if self._apc.preview_active() else hw.LED_OFF
            )
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_PLAY)] = (
                hw.LED_FLASH if self._apc.preview_active() else hw.LED_ON
            )
            for note in (
                hw.MIDI_NOTE_UP,
                hw.MIDI_NOTE_DOWN,
                hw.MIDI_NOTE_LEFT,
                hw.MIDI_NOTE_RIGHT,
            ):
                note_direction = {
                    hw.MIDI_NOTE_UP: "up",
                    hw.MIDI_NOTE_DOWN: "down",
                    hw.MIDI_NOTE_LEFT: "left",
                    hw.MIDI_NOTE_RIGHT: "right",
                }[note]
                state[("note", hw.CHANNEL, note)] = (
                    hw.LED_ON
                    if self._move_track is None
                    or (
                        self._move_direction is not None
                        and note_direction != self._move_direction
                    )
                    or (
                        position_blink
                        and (
                            self._move_direction is None
                            or note_direction == self._move_direction
                        )
                    )
                    else hw.LED_OFF
                )
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_ZOOM)] = (
                hw.LED_ON
                if self._zoom_active and self._move_track is None
                else hw.LED_OFF
            )
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_CONTROL)] = (
                hw.LED_ON
                if self._move_track is None
                else hw.LED_ON if position_blink
                else hw.LED_OFF
            )
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_OPTION)] = (
                hw.LED_ON
                if self._option_held
                else hw.LED_FLASH if self._ring_channels else hw.LED_ON
            )
            maximum = max(0, len(self._bank()) - hw.TRACKS)
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_CHANNEL_LEFT)] = (
                hw.LED_ON
                if self._encoder_page == "track" and self._bank_offset > 0
                else hw.LED_OFF
            )
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_CHANNEL_RIGHT)] = (
                hw.LED_ON
                if self._encoder_page == "track" and self._bank_offset < maximum
                else hw.LED_OFF
            )
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_SCRUB)] = hw.LED_OFF
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_SMPTE_BEATS)] = (
                hw.LED_ON if self._bpm_active else hw.LED_OFF
            )
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_GLOBAL_VIEW)] = (
                hw.LED_ON if self._apc.quantize_enabled() else hw.LED_OFF
            )
            state[
                ("note", hw.CHANNEL, hw.MIDI_NOTE_ENCODER_ASSIGN_TRACK)
            ] = hw.LED_ON if self._encoder_page == "track" else hw.LED_OFF
            state[
                ("note", hw.CHANNEL, hw.MIDI_NOTE_ENCODER_ASSIGN_FX)
            ] = hw.LED_ON if self._encoder_page == "fx" else hw.LED_OFF
            state[
                ("note", hw.CHANNEL, hw.MIDI_NOTE_ENCODER_ASSIGN_LIVE)
            ] = hw.LED_ON if self._encoder_page == "live" else hw.LED_OFF
            # Ctrl mode exposes DISPLAY as input-only; the BPM decimal point is
            # the physical metronome indicator instead.
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_DISPLAY)] = hw.LED_OFF
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_CANCEL)] = (
                hw.LED_ON if self._encoder_page == "live" else hw.LED_OFF
            )
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_DROP)] = hw.LED_OFF
            state[("note", hw.CHANNEL, hw.MIDI_NOTE_FLIP)] = (
                hw.LED_ON if self._apc.blackout_active() else hw.LED_OFF
            )
            encoder_channels = (
                self._visible_bank()
                if self._encoder_page == "track"
                else [BankChannel(track) for track in range(1, hw.TRACKS + 1)]
            )
            for slot, channel in enumerate(encoder_channels, 1):
                value = (
                    self._apc.saturation(channel.track)
                    if self._encoder_page == "track"
                    and channel is not None
                    and not channel.ring
                    and self._apc.is_active(channel.track)
                    else None
                )
                state[
                    (
                        "cc",
                        hw.CHANNEL,
                        hw.MIDI_CC_ENCODER_FIRST + slot - 1,
                    )
                ] = round((value or 0.0) * 127)
        if self._mode == "mc":
            state[("note", hw.CHANNEL, hw.NOTE_DROP)] = (
                hw.LED_ON if self._apc.blackout_active() else hw.LED_OFF
            )
        selected_fx = self._apc.fx_track()
        state[
            (
                "note",
                hw.CHANNEL,
                hw.MIDI_NOTE_STOP if self._mode == "midi" else hw.NOTE_STOP,
            )
        ] = (
            hw.LED_ON
            if selected_fx is not None and self._apc.effect_running(selected_fx)
            else hw.LED_OFF
        )
        return state

    def _update_page_from_show(self) -> None:
        scene = self._apc.active_scene()
        sequence = self._apc.sequence_status()
        sequence_id = sequence["id"] if sequence else None
        fx_tracks = frozenset(self._apc.running_fx_tracks())
        new_fx = fx_tracks - self._last_fx_tracks
        if new_fx:
            self._apc.select_fx_track(min(new_fx))
            self._encoder_page = "fx"
        elif scene != self._last_scene and scene is not None:
            self._encoder_page = "live"
        elif sequence_id != self._last_sequence and sequence_id is not None:
            self._encoder_page = "live"
        self._last_scene = scene
        self._last_sequence = sequence_id
        self._last_fx_tracks = fx_tracks

    def _page_fader_level(self, track: int) -> Optional[float]:
        if self._encoder_page == "track":
            return self._static_fader_level(track)
        if self._encoder_page == "fx":
            control = self._apc.fx_faders().get(track)
            return control[2] if control is not None else 0.0
        if self._modifiers is None:
            return 0.0
        return self._modifiers.faders().get(track, 0.0)

    def _page_scribble(self, track: int, active: bool) -> tuple[str, str, str]:
        if self._encoder_page == "track":
            return (
                hw.marquee_text(self._apc.label(track), self._clock()),
                self._apc.track_activity_label(track),
                "white",
            )
        if self._encoder_page == "fx":
            control = self._apc.fx_faders().get(track)
            if control is None:
                return "FX" if track == 1 else "", "-----", "white"
            return (
                hw.marquee_text(control[1], self._clock()),
                hw.marquee_text(
                    control[3],
                    self._clock()
                    - self._marquee_anchor.get(
                        ("value", track), self._clock()
                    ),
                ),
                PARAMETER_COLOURS.get(control[0], "white"),
            )
        labels = {
            1: "FX SPD",
            2: "SEQ SPD",
            3: "TINT R",
            4: "TINT G",
            5: "TINT B",
        }
        if self._modifiers is None or track not in labels:
            return "LIVE" if track == 1 else "", "-----", "white"
        value = self._modifiers.faders()[track]
        if track in (1, 2):
            speeds = (0.25, 0.5, 1.0, 2.0, 4.0)
            displayed = speeds[round(value * (len(speeds) - 1))]
            elapsed = self._clock() - self._marquee_anchor.get(
                ("value", track), self._clock()
            )
            return labels[track], hw.marquee_text(f"{displayed:g}x", elapsed), "yellow"
        elapsed = self._clock() - self._marquee_anchor.get(
            ("value", track), self._clock()
        )
        return (
            labels[track],
            hw.marquee_text(f"{round(value * 255):03d}", elapsed),
            ("red", "green", "blue")[track - 3],
        )

    def _static_fader_level(self, track: int) -> float | None:
        attribute = "pump" if track == 8 else "intensity"
        if self._apc.is_active(track):
            return self._apc.level(track, attribute)
        return self._apc.fader(track)

    def _meter_level(self, track: int, *, ring: bool = False) -> float:
        if self._apc.blackout_active():
            return 0.0
        attribute = "ring_intensity" if ring else "pump" if track == 8 else "intensity"
        values = [
            self._apc.controller.output_state(fixture.patch.id).get(attribute, 0.0)
            for fixture in self._apc.fixtures(track)
        ]
        if not values:
            return 0.0
        effective = max(values)
        if track != 8:
            effective *= self._apc.master()
        return min(1.0, max(0.0, effective))

