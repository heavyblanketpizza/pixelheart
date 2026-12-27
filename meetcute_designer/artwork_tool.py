"""The optional, billable artwork tool. Only the desktop session can offer it."""
from __future__ import annotations

from dataclasses import dataclass, field

from meetcute_core.event_assets import EventAssetError, parse_event_assets
from meetcute_core.projects import APPEARANCE_VARIANTS

from .artwork import ARTWORK_KINDS, EVENT_ARTWORK_KINDS, HOME_SIZES
from .providers import ToolSpec
from .tools import ToolError


ARTWORK_TOOL = ToolSpec(
    "generate_artwork",
    "Generate one pixel art preview only when the creator asks for artwork. "
    "Each request may cost money. Limit each message to one preview per requested kind/asset. "
    "The creator chooses whether to apply each preview.",
    {
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": list(ARTWORK_KINDS),
                "description": "Portrait or sprite sheet, residence wallpaper and flooring together, "
                               "decorative furniture, or a Heart Event asset (event_outfit_sprite, "
                               "event_outfit_portrait, event_prop, event_temp_actor).",
            },
            "prompt": {
                "type": "string",
                "description": "Self-contained visual description of the subject, palette and details. "
                               "The app supplies the layout. Omit private information.",
            },
            "variant": {
                "type": "string",
                "enum": ["default", *APPEARANCE_VARIANTS],
                "description": "Use default unless a seasonal or beach character appearance was requested.",
            },
            "asset_id": {
                "type": ["string", "null"],
                "description": "Required existing EventAsset ID for event_outfit_sprite, event_outfit_portrait, "
                               "event_prop, or event_temp_actor; null otherwise.",
            },
        },
        "required": ["kind", "prompt", "variant", "asset_id"],
        "additionalProperties": False,
    },
)

_EVENT_TITLES = {
    "event_outfit_sprite": "Event outfit sprite",
    "event_outfit_portrait": "Event outfit portrait",
    "event_prop": "Event prop",
    "event_temp_actor": "Event cameo/creature sprite",
}


def artwork_enabled(provider) -> bool:
    return (getattr(provider, "provider_id", None) in ("openai", "google")
            and getattr(provider, "image_model", "") not in ("", "off", None)
            and callable(getattr(provider, "generate_image", None)))


@dataclass(frozen=True)
class ArtworkRequest:
    kind: str
    prompt: str
    variant: str | None = None
    asset_id: str | None = None

    @classmethod
    def from_input(cls, args: dict) -> ArtworkRequest:
        kind = args.get("kind")
        prompt = args.get("prompt")
        variant = args.get("variant", "default")
        raw_asset_id = args.get("asset_id")
        if kind not in ARTWORK_KINDS:
            raise ToolError("Choose portraits, sprites, residence finishes, furniture, or a supported Heart Event asset kind.")
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 4000:
            raise ToolError("Describe the artwork in 1 to 4,000 characters.")
        if not isinstance(variant, str) or variant not in ("default", *APPEARANCE_VARIANTS):
            raise ToolError("Choose the default, seasonal or beach appearance.")
        if kind in HOME_SIZES and variant != "default":
            raise ToolError("Use the default variant for Home artwork. Include seasonal details in the prompt.")
        if kind in EVENT_ARTWORK_KINDS:
            if variant != "default":
                raise ToolError("Use the default variant for Heart Event asset artwork.")
            if not isinstance(raw_asset_id, str) or not raw_asset_id.strip():
                raise ToolError(f"{kind} requires asset_id of an existing Heart Event asset.")
            asset_id: str | None = raw_asset_id.strip()
        else:
            if raw_asset_id is not None and str(raw_asset_id).strip():
                raise ToolError(f"Pass asset_id=null for {kind}; asset_id is only for Heart Event assets.")
            asset_id = None
        return cls(kind, prompt.strip(), None if variant == "default" else variant, asset_id)

    @property
    def title(self) -> str:
        if self.kind == "residence":
            return "Residence wallpaper and flooring"
        if self.kind == "furniture":
            return "Decorative furniture"
        if self.kind in _EVENT_TITLES:
            return _EVENT_TITLES[self.kind]
        return f"{APPEARANCE_VARIANTS.get(self.variant, 'Default')} {self.kind} sheet"

    @property
    def attempt_key(self) -> tuple[str, str | None]:
        return (self.kind, self.asset_id)

    def needs_romance_frames(self, character: dict) -> bool:
        return self.kind == "sprite" and self.variant != "beach" and bool(character.get("romanceable"))


def resolve_event_artwork_target(document: dict, request: ArtworkRequest) -> tuple[str, tuple[int, int] | None]:
    """Pre-billing validation for Heart Event artwork targets.

    Returns ``(asset_name, frame_size_or_none)`` or raises ``ToolError`` BEFORE
    any billable image provider call is issued.
    """
    if request.kind not in EVENT_ARTWORK_KINDS:
        return "", None
    if not request.asset_id:
        raise ToolError(f"{request.kind} requires asset_id of an existing Heart Event asset.")
    try:
        pack = parse_event_assets(document.get("event_assets"))
    except EventAssetError as exc:
        raise ToolError(f"Saved event_assets need attention: {exc}") from None

    if request.kind in ("event_outfit_sprite", "event_outfit_portrait"):
        outfit = pack.get_outfit(request.asset_id)
        if outfit is None:
            raise ToolError(f"No event outfit found with asset_id '{request.asset_id}'. Create it first with manage_event_asset.")
        return outfit.name or outfit.id, None

    if request.kind == "event_prop":
        prop = pack.get_prop(request.asset_id)
        if prop is None:
            raise ToolError(f"No event prop found with asset_id '{request.asset_id}'. Create it first with manage_event_asset.")
        if prop.frame_count != 1:
            raise ToolError(
                f"Event prop '{prop.name}' has {prop.frame_count} animation frames. "
                "AI artwork supports single-frame props only; direct the creator to paint animated props in Pixel Painter."
            )
        return prop.name or prop.id, (prop.frame_width, prop.frame_height)

    actor = pack.get_temp_actor(request.asset_id)
    if actor is None:
        raise ToolError(f"No temp actor found with asset_id '{request.asset_id}'. Create it first with manage_event_asset.")
    return actor.name or actor.id, (actor.frame_width, actor.frame_height)


@dataclass(frozen=True)
class GeneratedArtwork:
    """Only the local preview event carries pixels. ToolResult is always short text."""

    request: ArtworkRequest
    character_id: str
    provider: str
    model: str
    png: bytes = field(repr=False)
