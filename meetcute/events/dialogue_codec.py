"""Bidirectional human-readable dialogue codec for Heart Events Studio.

Canonical event storage (`DialogueAnchor.text`) stays 100% pure Stardew Valley
1.6 syntax (`@`, `$h`/`$s`/`$a`/`$u`/`$l`/`$0..$15`, `#$b#`, `${him^her}$`,
`<`). This codec translates standard lines cleanly for writers while preserving
raw Stardew control lines (`$q`, `$r`, `$p`, `$y`, `$k`, `$c`, `$d`, `#$e#`)
losslessly without corruption.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re

from meetcute_core.dialogue_pages import EMOTIONS

__all__ = [
    "DecodedDialogue",
    "FARMER_TOKEN",
    "HEART_TOKEN",
    "PAGE_BREAK_LINE",
    "PAGE_BREAK_MARKER",
    "box_index_at_cursor",
    "clean_story_snippet",
    "decode_dialogue_for_editor",
    "emotion_code_to_index",
    "emotion_index_to_code",
    "encode_dialogue_from_editor",
    "has_raw_control_tags",
    "normalize_emotion_code",
    "split_human_boxes",
]

FARMER_TOKEN = "{Farmer}"
HEART_TOKEN = "\u2665"
_LEGACY_HEART_TOKEN = "{Heart}"
PAGE_BREAK_LINE = "--- Next box ---"
PAGE_BREAK_MARKER = f"\n{PAGE_BREAK_LINE}\n"

_LETTER_TO_INDEX: dict[str, int] = {
    emotion.command[1]: emotion.index
    for emotion in EMOTIONS
    if len(emotion.command) == 2 and emotion.command[1].isalpha()
}
_INDEX_TO_CODE: dict[int, str] = {
    emotion.index: ("" if emotion.index == 0 else emotion.command)
    for emotion in EMOTIONS
}

# Stardew control tags that alter branching/conversation flow and must remain in raw code mode.
_CONTROL_TAG_RE = re.compile(
    r"(?:#)?\$(?:[qrpycd](?![A-Za-z])|k(?=\s|#|\Z))|#\$e#"
)
_TRAILING_EMOTION_RE = re.compile(r"[ \t]*\$([hsula]|\d{1,2})[ \t]*\Z")
_INLINE_EMOTION_RE = re.compile(r"\$(?:[hsula]|\d{1,2})(?![A-Za-z0-9])")
_GENDER_RAW_RE = re.compile(r"\$\{([^{}]+)\}\$")
_GENDER_HUMAN_RE = re.compile(
    r"\{([^{}/$\n]+?)\s*/\s*([^{}/$\n]+?)(?:\s*/\s*([^{}/$\n]+?))?\}"
)
_HUMAN_BREAK_SPLIT_RE = re.compile(r"(?:\r?\n[ \t]*|[ \t]*)---[ \t]*Next box[ \t]*---(?:[ \t]*\r?\n|[ \t]*)")
_RAW_BREAK_RE = re.compile(r"#\$[be]#")

# Snippet cleanup patterns for canonical $q/$r/$p/$y/$c/$d/$k strings.
_SNIPPET_Q_RE = re.compile(r"#?\$q\s+[^#]*#(.*)", re.DOTALL)
_SNIPPET_R_SPLIT_RE = re.compile(r"#?\$r\s+[^#]*#")
_SNIPPET_P_RE = re.compile(r"#?\$p\s+[^#]*#([^|]*)(?:\|(.*))?", re.DOTALL)
_SNIPPET_Y_RE = re.compile(r"#?\$y\s+'([^']*)'")
_SNIPPET_PREFIX_CTRL_RE = re.compile(r"#?\$(?:c\s+[0-9.]+|d\s+[^#]+)#")
_SNIPPET_STRAY_CTRL_RE = re.compile(r"#?\$(?:[qrpycd]\s+[^#]*#|k(?=\s|#|\Z))")


@dataclass(frozen=True)
class DecodedDialogue:
    """Human-editor representation of one Stardew dialogue string."""

    human_text: str
    emotion_code: str
    is_raw_control_line: bool
    box_emotions: tuple[str, ...] = ()


def has_raw_control_tags(raw_text: str) -> bool:
    """Return True when ``raw_text`` contains Stardew branching/control commands."""
    if not raw_text:
        return False
    return bool(_CONTROL_TAG_RE.search(raw_text))


def normalize_emotion_code(emotion_code: str | None) -> str:
    """Normalize a portrait emotion code to ``""`` (neutral) or ``"$h"``..``"$15"``."""
    raw = (emotion_code or "").strip()
    if not raw:
        return ""
    if not raw.startswith("$"):
        raw = "$" + raw
    token = raw[1:].lower()
    if token in _LETTER_TO_INDEX:
        return f"${token}"
    if token.isdigit():
        idx = int(token)
        if idx <= 0:
            return ""
        if idx in _INDEX_TO_CODE:
            return _INDEX_TO_CODE[idx]
        return f"${idx}"
    return ""


def emotion_code_to_index(emotion_code: str | None) -> int:
    """Convert ``"$h"`` / ``"$s"`` / ``"$6"`` / ``""`` to a Stardew portrait frame index."""
    code = normalize_emotion_code(emotion_code)
    if not code:
        return 0
    token = code[1:]
    if token in _LETTER_TO_INDEX:
        return _LETTER_TO_INDEX[token]
    return int(token) if token.isdigit() else 0


def emotion_index_to_code(index: int) -> str:
    """Convert a Stardew portrait frame index to canonical command (``""`` for neutral 0)."""
    if index <= 0:
        return ""
    if index in _INDEX_TO_CODE:
        return _INDEX_TO_CODE[index]
    return f"${int(index)}"


def _decode_gender_match(match: re.Match[str]) -> str:
    inner = match.group(1)
    parts = [p.strip() for p in re.split(r"[\^\u00a6]", inner)]
    if len(parts) < 2 or any(not p for p in parts):
        return match.group(0)
    return "{" + " / ".join(parts) + "}"


def _encode_gender_match(match: re.Match[str]) -> str:
    parts = [p.strip() for p in match.groups() if p is not None]
    if len(parts) < 2:
        return match.group(0)
    return "${" + "^".join(parts) + "}$"


def _decode_box_body(segment: str) -> tuple[str, str]:
    match = _TRAILING_EMOTION_RE.search(segment)
    emotion = ""
    body = segment
    if match is not None:
        emotion = normalize_emotion_code("$" + match.group(1))
        body = segment[: match.start()]
    body = _GENDER_RAW_RE.sub(_decode_gender_match, body)
    body = body.replace("@", FARMER_TOKEN)
    body = body.replace("<", HEART_TOKEN)
    return body, emotion


def _encode_box_body(segment: str) -> str:
    body = _TRAILING_EMOTION_RE.sub("", segment)
    body = body.replace(FARMER_TOKEN, "@")
    body = body.replace(HEART_TOKEN, "<")
    body = body.replace(_LEGACY_HEART_TOKEN, "<")
    body = body.replace(chr(0x2665), "<")
    body = _GENDER_HUMAN_RE.sub(_encode_gender_match, body)
    return body


def split_human_boxes(human_text: str) -> list[str]:
    """Split human-mode editor text on ``--- Next box ---`` page dividers."""
    if not human_text:
        return [""]
    return _HUMAN_BREAK_SPLIT_RE.split(human_text)


def box_index_at_cursor(human_text: str, cursor_pos: int) -> int:
    """Return the 0-based dialogue box index holding ``cursor_pos`` in human-mode text."""
    pos = max(0, min(int(cursor_pos), len(human_text)))
    idx = 0
    for match in _HUMAN_BREAK_SPLIT_RE.finditer(human_text):
        if match.end() <= pos:
            idx += 1
        else:
            break
    return idx


def decode_dialogue_for_editor(raw_text: str) -> DecodedDialogue:
    """Decode canonical Stardew dialogue into clean human prose + extracted emotion.

    Canonical control lines (`$q`, `$r`, `$p`, `$y`, `$k`, `$c`, `$d`, `#$e#`)
    set ``is_raw_control_line=True`` and pass ``raw_text`` through untouched.
    """
    text = raw_text if isinstance(raw_text, str) else ""
    if not text:
        return DecodedDialogue(human_text="", emotion_code="", is_raw_control_line=False, box_emotions=("",))
    if has_raw_control_tags(text):
        return DecodedDialogue(
            human_text=text,
            emotion_code="",
            is_raw_control_line=True,
            box_emotions=(),
        )

    raw_boxes = text.split("#$b#")
    decoded_boxes: list[str] = []
    emotions: list[str] = []
    for box in raw_boxes:
        body, emotion = _decode_box_body(box)
        decoded_boxes.append(body)
        emotions.append(emotion)

    primary_emotion = emotions[-1] if emotions and emotions[-1] else next((e for e in emotions if e), "")
    return DecodedDialogue(
        human_text=PAGE_BREAK_MARKER.join(decoded_boxes),
        emotion_code=primary_emotion,
        is_raw_control_line=False,
        box_emotions=tuple(emotions),
    )


def encode_dialogue_from_editor(
    human_text: str,
    emotion_code: str,
    *,
    raw_mode: bool = False,
    box_emotions: Sequence[str] | None = None,
) -> str:
    """Encode human-mode prose + emotion code back into canonical Stardew 1.6 dialogue."""
    text = human_text if isinstance(human_text, str) else ""
    if raw_mode:
        return text
    if not text:
        return ""

    boxes = split_human_boxes(text)
    encoded_boxes: list[str] = []

    if box_emotions is not None:
        normalized_per_box = [normalize_emotion_code(code) for code in box_emotions]
        fallback_code = normalize_emotion_code(emotion_code)
        for idx, box in enumerate(boxes):
            body = _encode_box_body(box)
            code = normalized_per_box[idx] if idx < len(normalized_per_box) else (
                fallback_code if idx == len(boxes) - 1 else ""
            )
            encoded_boxes.append(f"{body}{code}" if (body and code) else body)
    else:
        code = normalize_emotion_code(emotion_code)
        last_idx = len(boxes) - 1
        for idx, box in enumerate(boxes):
            body = _encode_box_body(box)
            if idx == last_idx and body and code:
                encoded_boxes.append(f"{body}{code}")
            else:
                encoded_boxes.append(body)

    return "#$b#".join(encoded_boxes)


def clean_story_snippet(
    raw_text: str,
    *,
    farmer_name: str = "Farmer",
    max_len: int = 72,
) -> str:
    """Strip Stardew dialogue syntax so outlines and storyboard cards read cleanly."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return ""
    text = raw_text.strip()
    farmer = (farmer_name or "Farmer").strip() or "Farmer"

    # Extract readable prompt from Stardew $q / $r / $p / $y control commands.
    y_match = _SNIPPET_Y_RE.search(text)
    if y_match is not None:
        parts = [p.strip() for p in y_match.group(1).split("_") if p.strip()]
        text = parts[0] if parts else text
    else:
        q_match = _SNIPPET_Q_RE.search(text)
        if q_match is not None:
            text = _SNIPPET_R_SPLIT_RE.split(q_match.group(1), maxsplit=1)[0]
        else:
            p_match = _SNIPPET_P_RE.search(text)
            if p_match is not None:
                text = (p_match.group(1) or p_match.group(2) or "").strip()

    text = _SNIPPET_PREFIX_CTRL_RE.sub("", text)
    text = _SNIPPET_STRAY_CTRL_RE.sub("", text)

    # Split page breaks cleanly (both raw #$b#/#$e# and human divider if passed).
    text = _HUMAN_BREAK_SPLIT_RE.sub(" / ", text)
    segments = _RAW_BREAK_RE.split(text)
    cleaned_segments: list[str] = []
    for seg in segments:
        seg = _TRAILING_EMOTION_RE.sub("", seg)
        seg = _INLINE_EMOTION_RE.sub("", seg)
        seg = _GENDER_RAW_RE.sub(
            lambda m: "/".join(p.strip() for p in re.split(r"[\^\u00a6]", m.group(1)) if p.strip()),
            seg,
        )
        seg = seg.replace(FARMER_TOKEN, farmer).replace("@", farmer)
        seg = seg.replace(HEART_TOKEN, "").replace(_LEGACY_HEART_TOKEN, "").replace(chr(0x2665), "").replace("<", "")
        seg = " ".join(seg.split())
        if seg:
            cleaned_segments.append(seg)

    result = " / ".join(cleaned_segments)
    result = " ".join(result.split())
    if max_len > 0 and len(result) > max_len:
        cutoff = max(1, max_len - 1)
        result = result[:cutoff].rstrip() + "\u2026"
    return result
