"""Resolve the two independent sheets of an outfit without modifying project records."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path

from meetcute_core.artwork import portrait_scale, sprite_dimensions_valid
from meetcute_core.artwork_context import artwork_review_key, build_artwork_context, frame_digests
from meetcute_core.sprite_actions import animation_key
from meetcute_core.artwork_review import ReviewSheet, load_review_sheet
from meetcute_core.projects import APPEARANCE_VARIANTS, resolve_artwork

LOOKS = {None: "Default", **APPEARANCE_VARIANTS}
KINDS = {"sprite": "Sprites", "portrait": "Portraits"}
VERSIONS = {"original": "Original", "prepared": "Prepared", "painted": "Painted", "generated": "AI-generated"}


def records(document, variant):
    art = document["artwork"]
    return art if not variant else art.get("variants", {}).get(variant, {})


def owner(document, variant, kind):
    return variant if records(document, variant).get(kind) else None


def version(record):
    return record.get("selected", "original") if isinstance(record, dict) else "original"


def affected(document, variant, kind):
    return [LOOKS[v] for v in LOOKS if v == variant or (not variant and not owner(document, v, kind))]


def sheet_issue(sheet, character, variant):
    """A compact explanation for valid previews that are still drafts for export."""
    if sheet.kind == "portrait":
        if not portrait_scale(sheet.width, sheet.height):
            return "Use two columns of 64 px faces or a whole-number HD scale, with at least three complete rows."
    else:
        romance = character.get("romanceable", False) and variant != "beach"
        if not sprite_dimensions_valid(sheet.width, sheet.height, romance):
            minimum = 416 if romance else 128
            return f"Sprites need 64 px width and at least {minimum} px height in rows of 32."
        index = character.get("kiss_sprite_index", 28)
        if not sprite_dimensions_valid(sheet.width, sheet.height, romance, index):
            return f"Choose a kiss frame on this sheet. Frame #{index} is unavailable."
    return ""


def caption(sheet):
    scale = portrait_scale(sheet.width, sheet.height) if sheet.kind == "portrait" else 1
    return (f"HD {scale}× · " if scale > 1 else "") + f"{sheet.width} × {sheet.height}"


@dataclass
class Asset:
    variant: str | None
    kind: str
    record: dict | str | None
    path: Path | None = None
    sheet: ReviewSheet | None = None
    error: str = ""


class ArtLibrary:
    """Reuse immutable snapshots between visits. Never cache a failed path resolution."""
    def __init__(self, window):
        self.window = window
        self.cache = {}

    def get(self, variant, kind, *, selected=None):
        document = self.window.document
        source = owner(document, variant, kind)
        record = deepcopy(records(document, source).get(kind))
        asset = Asset(source, kind, record)
        if not record or not self.window.project_file:
            return asset
        if selected and isinstance(record, dict):
            record["selected"] = selected
        try:
            path = resolve_artwork({"artwork": {kind: record}}, self.window.project_file, kind)
            asset.path = path
            stat = path.stat()
            key = (source, kind, version(record))
            sig = (path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            if key not in self.cache or sig != self.cache[key][0]:
                sheet = load_review_sheet(path, kind, f"{LOOKS[source]} · {VERSIONS[version(record)]}")
                self.cache[key] = sig, sheet
            asset.sheet = self.cache[key][1]
        except (ValueError, OSError) as exc:
            asset.error = "File missing. Relink the PNG to use this artwork." if isinstance(exc, FileNotFoundError) else str(exc)
        return asset

    def context(self, asset):
        # A comparison may point to a version other than the one currently
        # selected for export. Never switch the live document just to read it.
        doc = self.window.document
        current = records(doc, asset.variant).get(asset.kind)
        if version(asset.record) != version(current):
            doc = {**doc, "artwork": deepcopy(doc["artwork"])}
            records(doc, asset.variant)[asset.kind] = asset.record
        context = build_artwork_context(asset.sheet, doc, self.window.project_file,
                                        variant=asset.variant, event_assets=doc.get("event_assets"))
        source = asset.record.get("source", {}) if isinstance(asset.record, dict) else {}
        if (asset.kind == "sprite" and source.get("provider") == "local-game"
                and source.get("asset", "").startswith("Characters/")
                and source.get("sha256") == asset.sheet.source_sha256):
            game = self.window._connected_game_root()
            if game:
                reference = build_artwork_context(
                    asset.sheet, game_root=game, reference_npc=source["asset"].split("/")[-1],
                    variant=asset.variant)
                extras = tuple(c for c in reference.clips if c.source == "Game reference")
                context = replace(context, clips=context.clips + extras, notes=context.notes + reference.notes,
                                  reference_actions=reference.reference_actions)
        return context

    def unique(self):
        for variant in LOOKS:
            for kind in KINDS:
                if variant is None or records(self.window.document, variant).get(kind):
                    yield self.get(variant, kind)


def mark_key(asset, context, index):
    return f"{asset.variant or 'default'}/{asset.kind}/{index}/" + artwork_review_key(asset.sheet, context, index)


def drawing_key(asset, context, index):
    if asset.kind == "portrait":
        return mark_key(asset, context, index)
    sheet = asset.sheet
    return f"{context.owner}/sprite/{index}/pixels-{sheet.frame_width}x{sheet.frame_height}-" + frame_digests(sheet)[index]


def checked_actions(document, asset, context):
    ledger = document.get("artwork", {}).get("animation_reviews")
    if not isinstance(ledger, dict) or not ledger:
        return set()
    return {a.id for a in context.actions if a.playable
            and ledger.get(animation_key(asset.sheet, context.owner, a)) is True}


def record_performance(document, asset, context, action, checked):
    art = document["artwork"]
    key = animation_key(asset.sheet, context.owner, action)
    if not isinstance(art.get("animation_reviews"), dict):
        art["animation_reviews"] = {}
    if checked:
        art["animation_reviews"][key] = True
    else:
        art["animation_reviews"].pop(key, None)
        if not art["animation_reviews"]:
            art.pop("animation_reviews")


def review_marks(document, asset, context):
    ledger = document.get("artwork", {}).get("review")
    if not isinstance(ledger, dict) or not ledger or not asset.sheet:
        return {}
    # Older projects approved pixels and timing together. Honor matching old
    # keys without writing anything until the user explicitly makes a change.
    result = {}
    for n in range(asset.sheet.frame_count):
        state = ledger.get(drawing_key(asset, context, n))
        if state is None and asset.kind == "sprite":
            state = ledger.get(mark_key(asset, context, n))
        if state in ("good", "flag"):
            result[n] = state
    return result


def record_marks(document, asset, context, indices, state):
    artwork = document["artwork"]
    if not isinstance(artwork.get("review"), dict):
        artwork["review"] = {}
    ledger = artwork["review"]
    for index in indices:
        key = drawing_key(asset, context, index)
        if state in ("good", "flag"):
            ledger[key] = state
        else:
            ledger.pop(key, None)
            ledger.pop(mark_key(asset, context, index), None)
    if not ledger:
        artwork.pop("review", None)
