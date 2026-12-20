"""Behringer X-Touch protocol constants and message helpers.

The connected unit uses the Mackie/XCTL 14-bit fader format, verified on its
`X-Touch INT` port: pitch-wheel channels 1-9 and touch notes 104-112. Meters
use MCU/XCTL channel pressure on MIDI channel 1.
The physical channel-button layout follows the X-Touch channel rows.
"""

import math
from typing import Final

PORT_MATCH: Final = "x-touch int"

TRACKS: Final = 8
CHANNEL: Final = 1

NOTE_REC_FIRST: Final = 0
NOTE_SOLO_FIRST: Final = 8
NOTE_MUTE_FIRST: Final = 16
NOTE_SELECT_FIRST: Final = 24
NOTE_ENCODER_PUSH_FIRST: Final = 32

NOTE_FADER_TOUCH_FIRST: Final = 104
NOTE_MASTER_TOUCH: Final = 112

NOTE_DROP: Final = 87
NOTE_STOP: Final = 93

PITCH_MAX: Final = 0x3FFF
CC_ENCODER_FIRST: Final = 80
METER_MAX_VALUE: Final = 14
METER_OFF_EPSILON: Final = 1e-9
MIDI_METER_SEGMENT_STEP: Final = 16
SCRIBBLE_WIDTH: Final = 7
SCRIBBLE_HOLD_SECONDS: Final = 0.7

LED_OFF: Final = 0
LED_FLASH: Final = 64
LED_ON: Final = 127

LCD_COLOURS: dict[str, int] = {
    "black": 0,
    "red": 1,
    "green": 2,
    "yellow": 3,
    "blue": 4,
    "magenta": 5,
    "cyan": 6,
    "white": 7,
}

SYSEX_DEVICE_ID: Final = 0x14
SYSEX_LCD_COMMAND: Final = 0x4C
MIDI_FADER_CC_FIRST: Final = 70
MIDI_MASTER_FADER_CC: Final = 78
MIDI_FADER_TOUCH_FIRST: Final = 110
MIDI_MASTER_TOUCH: Final = 118
MIDI_METER_CC_FIRST: Final = 90
MIDI_NOTE_ENCODER_PUSH_FIRST: Final = 0
MIDI_NOTE_REC_FIRST: Final = 8
MIDI_NOTE_SOLO_FIRST: Final = 16
MIDI_NOTE_MUTE_FIRST: Final = 24
MIDI_NOTE_SELECT_FIRST: Final = 32
MIDI_NOTE_DROP: Final = 83
MIDI_NOTE_STOP: Final = 89
MIDI_NOTE_PLAY: Final = 90
MIDI_NOTE_RECORD: Final = 91
MIDI_NOTE_FLIP: Final = 57
MIDI_NOTE_CANCEL: Final = 78
MIDI_NOTE_DISPLAY: Final = 46
MIDI_NOTE_SMPTE_BEATS: Final = 47
MIDI_NOTE_GLOBAL_VIEW: Final = 48
MIDI_NOTE_ENCODER_ASSIGN_TRACK: Final = 40
MIDI_NOTE_ENCODER_ASSIGN_FX: Final = 41
MIDI_NOTE_ENCODER_ASSIGN_LIVE: Final = 42
MIDI_NOTE_CONTROL: Final = 73
MIDI_NOTE_OPTION: Final = 67
MIDI_NOTE_CHANNEL_LEFT: Final = 94
MIDI_NOTE_CHANNEL_RIGHT: Final = 95
MIDI_NOTE_UP: Final = 96
MIDI_NOTE_DOWN: Final = 97
MIDI_NOTE_LEFT: Final = 98
MIDI_NOTE_RIGHT: Final = 99
MIDI_NOTE_ZOOM: Final = 100
MIDI_NOTE_SCRUB: Final = 101
MIDI_CC_WHEEL: Final = 88
MIDI_CC_ENCODER_FIRST: Final = 80
MCU_DEVICE_ID: Final = 0x14
MCU_LCD_COMMAND: Final = 0x12
MCU_LCD_TOP_OFFSET: Final = 0
MCU_LCD_BOTTOM_OFFSET: Final = 56
SEGMENT_DIGITS: dict[str, int] = {
    " ": 0x00,
    "-": 0x08,
    "0": 0x3F,
    "1": 0x06,
    "2": 0x5B,
    "3": 0x4F,
    "4": 0x66,
    "5": 0x6D,
    "6": 0x7D,
    "7": 0x07,
    "8": 0x7F,
    "9": 0x6F,
}


def _lcd_text(value: str) -> bytes:
    text = value.encode("ascii", errors="replace").decode("ascii")
    return text[:SCRIBBLE_WIDTH].ljust(SCRIBBLE_WIDTH).encode("ascii")


def marquee_text(
    value: str,
    elapsed: float,
    *,
    step_seconds: float = SCRIBBLE_HOLD_SECONDS,
) -> str:
    """Return a 7-character Knight Rider view of a long scribble-strip name."""
    if step_seconds <= 0:
        raise ValueError("Scribble marquee step must be positive.")
    text = " ".join(value.split())
    if len(text) <= SCRIBBLE_WIDTH:
        return text
    offsets = list(range(len(text) - SCRIBBLE_WIDTH + 1))
    path = offsets + offsets[-2:0:-1]
    index = int(elapsed / step_seconds) % len(path)
    return text[path[index]:path[index] + SCRIBBLE_WIDTH]


def scribble(
    channel: int,
    upper: str,
    lower: str = "",
    colour: str = "white",
    *,
    device_id: int = SYSEX_DEVICE_ID,
) -> list[int]:
    """Return X-Touch LCD SysEx bytes without the framing F0/F7 bytes."""
    if not 1 <= channel <= TRACKS:
        raise ValueError(f"X-Touch LCD channel must be between 1 and {TRACKS}.")
    try:
        colour_value = LCD_COLOURS[colour]
    except KeyError as error:
        raise ValueError(f"Unknown X-Touch LCD colour '{colour}'.") from error
    if not 0 <= device_id <= 0x7F:
        raise ValueError("X-Touch device id must be a 7-bit value.")
    return [
        0x00,
        0x20,
        0x32,
        device_id,
        SYSEX_LCD_COMMAND,
        channel - 1,
        colour_value,
        *_lcd_text(upper),
        *_lcd_text(lower),
    ]


def mcu_scribble_line(channel: int, text: str, *, lower: bool = False) -> list[int]:
    """Return one seven-character Mackie Control LCD line write."""
    if not 1 <= channel <= TRACKS:
        raise ValueError(f"X-Touch LCD channel must be between 1 and {TRACKS}.")
    offset = MCU_LCD_BOTTOM_OFFSET if lower else MCU_LCD_TOP_OFFSET
    return [
        0x00,
        0x00,
        0x66,
        MCU_DEVICE_ID,
        MCU_LCD_COMMAND,
        offset + (channel - 1) * 7,
        *_lcd_text(text),
    ]


def segment_display(bpm: float, beats: float, *, tap_on: bool = True) -> list[int]:
    """Return BPM and 8-bar/4-beat grid for the twelve X-Touch segment digits."""
    if bpm <= 0:
        raise ValueError("BPM display requires a positive BPM.")
    rounded = round(bpm, 1)
    whole = int(rounded)
    tenth = round((rounded - whole) * 10)
    if tenth == 10:
        whole += 1
        tenth = 0
    bar = int(beats // 4) % 8 + 1
    beat = int(beats) % 4 + 1
    # Assignment | Bars | Beats | Subdivision | Ticks
    text = f"  {whole:03d}{tenth:1d}" + " " + f" {bar}" + f"  {beat}"
    digits = [SEGMENT_DIGITS[c] for c in text]
    if len(digits) != 12:
        raise ValueError(f"Unexpected X-Touch segment text width: {len(text)}.")
    # Display index 4 (zero-based) is the rightmost BARS digit.
    return [
        0x00, 0x20, 0x32, SYSEX_DEVICE_ID, 0x37, *digits,
        0b00010000 if tap_on else 0, 0,
    ]


def sequence_segment_display(status: dict, bpm: float) -> list[int]:
    """Sequence progress display: current/total step and beats until next launch."""
    current = min(99, int(status.get("step_index", 0)) + 1)
    total = min(99, int(status.get("step_count", 0)))
    if status.get("timing") == "beats":
        countdown = status.get("until_next")
    else:
        seconds = status.get("until_next_seconds")
        countdown = None if seconds is None else seconds * bpm / 60.0
    if status.get("waiting") or countdown is None:
        countdown_text = "000"
    else:
        countdown_text = f"{min(999, math.ceil(countdown)):03d}"
    # ASSIGNMENT(2) | BARS "01-" | BEATS "03" | SUBDIVISION blank | TICKS/countdown.
    digits_text = f"  {current:02d}-{total:02d}  {countdown_text}"
    digits = [SEGMENT_DIGITS[c] for c in digits_text]
    if len(digits) != 12:
        raise ValueError(
            f"Unexpected X-Touch sequence display width: {len(digits_text)}."
        )
    return [0x00, 0x20, 0x32, SYSEX_DEVICE_ID, 0x37, *digits, 0, 0]


def channel_index(value: int, first: int, count: int = TRACKS) -> int | None:
    """Return the 1-based channel for a contiguous physical control range."""
    index = value - first
    return index + 1 if 0 <= index < count else None


def level_value(level: float) -> int:
    if not 0.0 <= level <= 1.0:
        raise ValueError("X-Touch levels must be between 0 and 1.")
    return round(level * 127)


def pitch_value(level: float) -> int:
    if not 0.0 <= level <= 1.0:
        raise ValueError("X-Touch levels must be between 0 and 1.")
    return round(level * PITCH_MAX) - 8192


def meter_value(channel: int, level: float) -> int:
    """MCU/XCTL channel-pressure value for one 8-segment meter."""
    if not 1 <= channel <= TRACKS:
        raise ValueError(f"X-Touch meter channel must be between 1 and {TRACKS}.")
    if not 0.0 <= level <= 1.0:
        raise ValueError("X-Touch levels must be between 0 and 1.")
    lit = math.ceil(level * METER_MAX_VALUE) if level > METER_OFF_EPSILON else 0
    return (channel - 1) * 16 + min(lit, METER_MAX_VALUE)


def midi_meter_value(level: float) -> int:
    """Ctrl-mode peak position; the hardware maps each position to one meter LED."""
    if not 0.0 <= level <= 1.0:
        raise ValueError("X-Touch levels must be between 0 and 1.")
    if level <= METER_OFF_EPSILON:
        return 0
    return min(127, max(MIDI_METER_SEGMENT_STEP,
                        math.ceil(level * 8) * MIDI_METER_SEGMENT_STEP))
