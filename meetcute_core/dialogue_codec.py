"""Bidirectional human-readable dialogue and mail codec for MEETC#TE.

Pure Python, zero Qt dependencies. Canonical storage stays 100% pure Stardew
Valley 1.6 syntax (``@``, ``$h``/``$s``/``$a``/``$u``/``$l``/``$0..$15``,
``#$b#``, ``#$e#``, ``${him^her}$``, ``<``, and ``^`` in ``Data/mail``). This
codec translates standard lines cleanly for writers while preserving Stardew
branching control commands (``$q``, ``$r``, ``$p``, ``$y``, ``$k``, ``$c``,
``$d``) and mail metadata tags losslessly without corruption.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import Literal

from .dialogue_pages import EMOTIONS

__all__ = [
    "DecodedDialogue",
    "FARMER_TOKEN",
    "HEART_TOKEN",
    "NEXT_TALK_LINE",
    "NEXT_TALK_MARKER",
    "PAGE_BREAK_LINE",
    "PAGE_BREAK_MARKER",
    "box_index_at_cursor",
    "clean_story_snippet",
    "decode_dialogue_for_editor",
    "decode_mail_body",
    "emotion_code_to_index",
    "emotion_index_to_code",
    "encode_dialogue_from_editor",
    "encode_mail_body",
    "has_raw_control_tags",
    "normalize_emotion_code",
    "split_human_boxes",
]

FARMER_TOKEN = "{Farmer}"
HEART_TOKEN = "\u2665"
_LEGACY_HEART_TOKEN = "{Heart}"
PAGE_BREAK_LINE = "--- Next box ---"
PAGE_BREAK_MARKER = f"\n{PAGE_BREAK_LINE}\n"
NEXT_TALK_LINE = "--- Next talk ---"
NEXT_TALK_MARKER = f"\n{NEXT_TALK_LINE}\n"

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
_BRANCH_CONTROL_RE = re.compile(r"(?:#)?\$(?:[qrpycd](?![A-Za-z])|k(?=\s|#|\Z))")
_NEXT_TALK_RE = re.compile(r"#\$e#")
_TRAILING_EMOTION_RE = re.compile(r"[ \t]*\$([hsula]|\d{1,2})[ \t]*\Z")
_INLINE_EMOTION_RE = re.compile(r"\$(?:[hsula]|\d{1,2})(?![A-Za-z0-9])")
_GENDER_RAW_RE = re.compile(r"\$\{([^{}]+)\}\$")
_GENDER_HUMAN_RE = re.compile(
    r"\{([^{}/$\n]+?)\s*/\s*([^{}/$\n]+?)(?:\s*/\s*([^{}/$\n]+?))?\}"
)
_NUMERIC_LT_OR_HEART_RE = re.compile(r"(\d[ \t]*<[ \t]*\d)|<")

_HUMAN_BOX_BREAK_RE = re.compile(
    r"(?:\r?\n[ \t]*|[ \t]*)---[ \t]*Next box[ \t]*---(?:[ \t]*\r?\n|[ \t]*)"
)
_HUMAN_ANY_BREAK_SPLIT_RE = re.compile(
    r"(?:\r?\n[ \t]*|[ \t]*)---[ \t]*Next (?:box|talk)[ \t]*---(?:[ \t]*\r?\n|[ \t]*)"
)
_HUMAN_ANY_BREAK_CAPTURE_RE = re.compile(
    r"(?:\r?\n[ \t]*|[ \t]*)---[ \t]*Next (box|talk)[ \t]*---(?:[ \t]*\r?\n|[ \t]*)"
)
_RAW_BREAK_RE = re.compile(r"#\$[be]#")
_RAW_BREAK_CAPTURE_RE = re.compile(r"(#\$[be]#)")

# Mail formatting / attachment / title tags (Stardew 1.6.15 LetterViewerMenu).
_MAIL_TAG_RE = re.compile(
    r"(\[letterbg\s+[^\]]+\]|\[textcolor\s+[^\]]+\]|%item\b.*?%%|\[#\].*\Z)",
    re.IGNORECASE | re.DOTALL,
)
_MAIL_LEADING_TAG_RE = re.compile(
    r"^(?:\[letterbg\s+[^\]]+\]|\[textcolor\s+[^\]]+\])+",
    re.IGNORECASE,
)
_MAIL_TRAILING_TAG_RE = re.compile(
    r"(?:%item\b.*?%%|\[#\].*\Z)+$",
    re.IGNORECASE | re.DOTALL,
)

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
    break_kinds: tuple[Literal["box", "talk"], ...] = ()


def has_raw_control_tags(raw_text: str, *, allow_next_talk: bool = False) -> bool:
    """Return True when ``raw_text`` contains Stardew branching/control commands.

    When ``allow_next_talk=True``, ``#$e#`` conversation breaks are handled in
    human mode instead of forcing raw mode.
    """
    if not raw_text:
        return False
    if _BRANCH_CONTROL_RE.search(raw_text):
        return True
    if not allow_next_talk and _NEXT_TALK_RE.search(raw_text):
        return True
    return False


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


def _replace_heart_glyph(text: str) -> str:
    return _NUMERIC_LT_OR_HEART_RE.sub(
        lambda match: match.group(1) if match.group(1) is not None else HEART_TOKEN,
        text,
    )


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
    body = _replace_heart_glyph(body)
    return body, emotion


def _encode_box_body(segment: str) -> str:
    body = _TRAILING_EMOTION_RE.sub("", segment)
    body = body.replace(FARMER_TOKEN, "@")
    body = body.replace(HEART_TOKEN, "<")
    body = body.replace(_LEGACY_HEART_TOKEN, "<")
    body = _GENDER_HUMAN_RE.sub(_encode_gender_match, body)
    return body


def split_human_boxes(human_text: str, *, allow_next_talk: bool = False) -> list[str]:
    """Split human-mode editor text on ``--- Next box ---`` (and optionally ``--- Next talk ---``) dividers."""
    if not human_text:
        return [""]
    pattern = _HUMAN_ANY_BREAK_SPLIT_RE if allow_next_talk else _HUMAN_BOX_BREAK_RE
    return pattern.split(human_text)


def box_index_at_cursor(human_text: str, cursor_pos: int, *, allow_next_talk: bool = False) -> int:
    """Return the 0-based dialogue box index holding ``cursor_pos`` in human-mode text."""
    pos = max(0, min(int(cursor_pos), len(human_text)))
    pattern = _HUMAN_ANY_BREAK_SPLIT_RE if allow_next_talk else _HUMAN_BOX_BREAK_RE
    idx = 0
    for match in pattern.finditer(human_text):
        if match.end() <= pos:
            idx += 1
        else:
            break
    return idx


def decode_dialogue_for_editor(raw_text: str, *, allow_next_talk: bool = False) -> DecodedDialogue:
    """Decode canonical Stardew dialogue into clean human prose + extracted emotion.

    Canonical branching control lines (``$q``, ``$r``, ``$p``, ``$y``, ``$k``,
    ``$c``, ``$d``, and ``#$e#`` when ``allow_next_talk=False``) set
    ``is_raw_control_line=True`` and pass ``raw_text`` through untouched.
    """
    text = raw_text if isinstance(raw_text, str) else ""
    if not text:
        return DecodedDialogue(
            human_text="",
            emotion_code="",
            is_raw_control_line=False,
            box_emotions=("",),
            break_kinds=(),
        )
    if has_raw_control_tags(text, allow_next_talk=allow_next_talk):
        return DecodedDialogue(
            human_text=text,
            emotion_code="",
            is_raw_control_line=True,
            box_emotions=(),
            break_kinds=(),
        )

    if allow_next_talk:
        tokens = _RAW_BREAK_CAPTURE_RE.split(text)
        raw_boxes = tokens[0::2]
        raw_seps = tokens[1::2]
    else:
        raw_boxes = text.split("#$b#")
        raw_seps = ["#$b#"] * (len(raw_boxes) - 1)

    decoded_boxes: list[str] = []
    emotions: list[str] = []
    for box in raw_boxes:
        body, emotion = _decode_box_body(box)
        decoded_boxes.append(body)
        emotions.append(emotion)

    break_kinds: tuple[Literal["box", "talk"], ...] = tuple(
        "talk" if sep == "#$e#" else "box" for sep in raw_seps
    )

    chunks = [decoded_boxes[0]]
    for kind, box_text in zip(break_kinds, decoded_boxes[1:]):
        chunks.append(NEXT_TALK_MARKER if kind == "talk" else PAGE_BREAK_MARKER)
        chunks.append(box_text)

    primary_emotion = emotions[-1] if emotions and emotions[-1] else next((e for e in emotions if e), "")
    return DecodedDialogue(
        human_text="".join(chunks),
        emotion_code=primary_emotion,
        is_raw_control_line=False,
        box_emotions=tuple(emotions),
        break_kinds=break_kinds,
    )


def encode_dialogue_from_editor(
    human_text: str,
    emotion_code: str,
    *,
    raw_mode: bool = False,
    box_emotions: Sequence[str] | None = None,
    allow_next_talk: bool = False,
) -> str:
    """Encode human-mode prose + emotion code back into canonical Stardew 1.6 dialogue."""
    text = human_text if isinstance(human_text, str) else ""
    if raw_mode:
        return text
    if not text:
        return ""

    boxes: list[str] = []
    raw_seps: list[str] = []
    if allow_next_talk:
        cursor = 0
        for match in _HUMAN_ANY_BREAK_CAPTURE_RE.finditer(text):
            boxes.append(text[cursor : match.start()])
            raw_seps.append("#$e#" if match.group(1) == "talk" else "#$b#")
            cursor = match.end()
        boxes.append(text[cursor:])
    else:
        boxes = split_human_boxes(text, allow_next_talk=False)
        raw_seps = ["#$b#"] * (len(boxes) - 1)

    encoded_boxes: list[str] = []
    if box_emotions is not None:
        normalized_per_box = [normalize_emotion_code(code) for code in box_emotions]
        fallback_code = normalize_emotion_code(emotion_code)
        for idx, box in enumerate(boxes):
            body = _encode_box_body(box)
            code = (
                normalized_per_box[idx]
                if idx < len(normalized_per_box)
                else (fallback_code if idx == len(boxes) - 1 else "")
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

    out = [encoded_boxes[0]]
    for sep, encoded in zip(raw_seps, encoded_boxes[1:]):
        out.append(sep)
        out.append(encoded)
    return "".join(out)


def _decode_mail_prose(segment: str) -> str:
    # Decode gender switches BEFORE '^' -> '\n' so '${male^female}$' stays intact.
    body = _GENDER_RAW_RE.sub(_decode_gender_match, segment)
    body = body.replace("^", "\n")
    body = body.replace("@", FARMER_TOKEN)
    body = _replace_heart_glyph(body)
    return body


def _encode_mail_prose(segment: str) -> str:
    body = segment.replace("\r\n", "\n").replace("\r", "\n")
    body = body.replace(FARMER_TOKEN, "@")
    body = body.replace(HEART_TOKEN, "<")
    body = body.replace(_LEGACY_HEART_TOKEN, "<")
    body = _GENDER_HUMAN_RE.sub(_encode_gender_match, body)
    body = body.replace("\n", "^")
    return body


def decode_mail_body(raw: str, *, strip_tags: bool = True) -> str:
    """Decode a Stardew ``Data/mail`` body into clean human-editable prose.

    Translates ``^`` -> ``\\n``, ``@`` -> ``{Farmer}``, ``${m^f}$`` ->
    ``{m / f}``, and ``<`` -> heart glyph (preserving numeric comparisons like
    ``3 < 5``). By default strips ``[letterbg ...]``, ``[textcolor ...]``,
    ``%item ... %%``, and ``[#]...`` so metadata tags never leak into the
    editable body.
    """
    text = raw if isinstance(raw, str) else ""
    if not text:
        return ""
    parts = _MAIL_TAG_RE.split(text)
    out: list[str] = []
    for idx, chunk in enumerate(parts):
        if idx % 2 == 1:
            if not strip_tags:
                out.append(chunk)
        elif chunk:
            out.append(_decode_mail_prose(chunk))
    return "".join(out)


def encode_mail_body(human: str, *, original_raw: str | None = None) -> str:
    """Encode human-editable letter prose into Stardew ``Data/mail`` syntax.

    Translates ``\\n`` -> ``^``, ``{Farmer}`` -> ``@``, ``{m / f}`` ->
    ``${m^f}$``, and heart glyphs -> ``<`` while preserving any Stardew mail
    metadata tags (``[letterbg ...]``, ``[textcolor ...]``, ``%item ... %%``,
    ``[#]...``) present in ``human`` or copied from ``original_raw``.
    """
    text = human if isinstance(human, str) else ""
    parts = _MAIL_TAG_RE.split(text)
    out: list[str] = []
    for idx, chunk in enumerate(parts):
        if idx % 2 == 1:
            out.append(chunk)
        elif chunk:
            out.append(_encode_mail_prose(chunk))
    encoded_body = "".join(out)

    if isinstance(original_raw, str) and original_raw:
        lead_match = _MAIL_LEADING_TAG_RE.match(original_raw)
        prefix = lead_match.group(0) if lead_match is not None else ""
        remainder = original_raw[len(prefix) :]
        trail_match = _MAIL_TRAILING_TAG_RE.search(remainder)
        suffix = trail_match.group(0) if trail_match is not None else ""
        if prefix and not _MAIL_LEADING_TAG_RE.match(encoded_body):
            encoded_body = prefix + encoded_body
        if suffix and not _MAIL_TRAILING_TAG_RE.search(encoded_body):
            encoded_body = encoded_body + suffix

    return encoded_body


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

    # Split page breaks cleanly (both raw #$b#/#$e# and human dividers if passed).
    text = _HUMAN_ANY_BREAK_SPLIT_RE.sub(" / ", text)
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
        seg = _NUMERIC_LT_OR_HEART_RE.sub(
            lambda m: m.group(1) if m.group(1) is not None else "",
            seg,
        )
        seg = seg.replace(HEART_TOKEN, "").replace(_LEGACY_HEART_TOKEN, "")
        seg = " ".join(seg.split())
        if seg:
            cleaned_segments.append(seg)

    result = " / ".join(cleaned_segments)
    result = " ".join(result.split())
    if max_len > 0 and len(result) > max_len:
        cutoff = max(1, max_len - 1)
        result = result[:cutoff].rstrip() + "\u2026"
    return result
