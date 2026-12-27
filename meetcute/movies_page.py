"""Movie Theater & Concessions studio page (`Conversations` -> `Movies`).

Backed by ``meetcute_core.movies_festivals`` and ``meetcute.dialogue_composer``.
Presents all 8 Stardew Valley 1.6.15 movies with 1-click taste pills and a
Before / During / After screening reaction editor, a searchable 24-snack &
13-flavor-tag concession editor, and Movie / Spouse / Decline invitation lines.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import re
from typing import Any

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.anchors import StudioAnchor, parse_studio_anchor
from meetcute_core.movies_festivals import (
    BUNDLED_MOVIE_CATALOG,
    ConcessionTastes,
    MOVIE_GENRE_TAGS,
    MOVIE_RESPONSES,
    MovieCatalog,
    MovieReactionRule,
    MovieResponse,
    MovieResponseLine,
    MovieSpecialResponses,
    MovieTastes,
    VanillaConcessionDef,
    VanillaMovieDef,
    load_movie_catalog,
    parse_movie_tastes,
    serialize_movie_tastes,
)
from meetcute_core.projects import ProjectError, resolve_artwork
from .craft_icons import season_emblem_pixmap, sparkle_icon
from .dialogue_composer import DialogueComposer, WrapFlowLayout
from .dialogue_tools import portrait_frames
from .schedule_time import install_wheel_guard
from .skin import COLORS, ui_font
from .widgets import button, label

_RESPONSE_LABELS: dict[str, str] = {
    "love": "Love",
    "like": "Like",
    "dislike": "Dislike",
    "reject": "Decline",
}
_RESPONSE_POINTS_HELP: dict[str, str] = {
    "love": "+200 friendship",
    "like": "+100 friendship",
    "dislike": "0 friendship",
    "reject": "Refuses ticket",
}
_RESPONSE_POINT_LABELS: dict[str, str] = {
    "sprout_leave": "Sapling leaves the grove",
    "PK_villain": "Villain reveals their plan",
    "mysterium_shadow": "Shadow figure on the stairs",
    "guyEnters": "Stranger enters the train car",
    "zuzucityexpress_mind_heart": "Mind vs. heart confession",
}
_EMOTE_CHOICES: tuple[tuple[str, int | None], ...] = (
    ("None", None),
    ("Heart", 20),
    ("Music", 56),
    ("Happy", 32),
    ("Surprised", 16),
    ("Angry", 12),
    ("Sleepy", 24),
)
_EMOTE_CMD_RE = re.compile(r"^emote\s+(\$npc|\S+)\s+(\d+)$", re.IGNORECASE)
_FALLBACK_TIERS: tuple[tuple[str, str], ...] = (
    ("love", "Any Loved movie (fallback)"),
    ("like", "Any Liked movie (fallback)"),
    ("dislike", "Any Disliked movie (fallback)"),
)
_SEASON_TINTS: dict[str, tuple[str, str]] = {
    "spring": ("#e9f4ea", "#88b892"),
    "summer": ("#fdf4dc", "#d4a24c"),
    "fall": ("#fae9e0", "#c98b5b"),
    "winter": ("#e8f1f6", "#8eb3c9"),
}
_GENRE_CYCLE: tuple[MovieResponse | None, ...] = (None, "love", "like", "dislike", "reject")
_TAG_CYCLE: tuple[str | None, ...] = (None, "loved", "liked", "disliked")
_DEFAULT_LOAD_MOVIE_CATALOG = load_movie_catalog


def _set_stylesheet_if_changed(widget: QWidget, css: str) -> None:
    if getattr(widget, "_applied_style", None) == css:
        return
    widget._applied_style = css  # type: ignore[attr-defined]
    widget.setStyleSheet(css)


def _pill_css(tone: str, *, active: bool) -> str:
    if not active:
        return (
            f"QToolButton {{ border-image: none; background: {COLORS['page']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 4px; "
            f"padding: 2px 6px; min-height: 22px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['muted']}; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
        )
    tones = {
        "love": (COLORS["accent_soft"], COLORS["accent"], COLORS["accent_text"]),
        "loved": (COLORS["accent_soft"], COLORS["accent"], COLORS["accent_text"]),
        "like": (COLORS["success_soft"], COLORS["success"], COLORS["success"]),
        "liked": (COLORS["success_soft"], COLORS["success"], COLORS["success"]),
        "dislike": (COLORS["warning_soft"], COLORS["warning_rule"], COLORS["warning"]),
        "disliked": (COLORS["warning_soft"], COLORS["warning_rule"], COLORS["warning"]),
        "reject": (COLORS["danger_soft"], COLORS["danger"], COLORS["danger"]),
        "gold": (COLORS["gold_soft"], COLORS["cedar_dark"], COLORS["text"]),
    }
    bg, border, fg = tones.get(tone, (COLORS["gold_soft"], COLORS["cedar_dark"], COLORS["text"]))
    return (
        f"QToolButton {{ border-image: none; background: {bg}; "
        f"border: 1.5px solid {border}; border-radius: 4px; "
        f"padding: 2px 6px; min-height: 22px; min-width: 0px; "
        f"font-size: 11px; font-weight: 700; color: {fg}; }}"
    )


def _nav_pill_css() -> str:
    return (
        f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
        f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
        f"padding: 4px 10px; min-height: 26px; min-width: 0px; "
        f"font-size: 12px; font-weight: 600; color: {COLORS['muted']}; }}"
        f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; color: {COLORS['text']}; }}"
        f"QToolButton:checked {{ background: {COLORS['gold_soft']}; "
        f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; font-weight: 700; }}"
    )


def _year_parity_text(movie: VanillaMovieDef) -> str:
    if movie.year_mod == 2 and movie.year_rem == 0:
        return "Even yrs"
    if movie.year_mod == 2 and movie.year_rem == 1:
        return "Odd yrs"
    return "All yrs"


def _response_point_label(cue: str) -> str:
    clean = (cue or "").strip()
    if not clean:
        return "Default screening moment"
    return _RESPONSE_POINT_LABELS.get(clean, clean.replace("_", " ").strip().capitalize())


def _split_script_commands(script: str) -> list[str]:
    """Split a slash-delimited Stardew movie script into trimmed commands, respecting quotes."""
    text = (script or "").strip()
    if not text:
        return []
    commands: list[str] = []
    buf: list[str] = []
    in_quotes = False
    for ch in text:
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
        elif ch == "/" and not in_quotes:
            segment = "".join(buf).strip()
            if segment:
                commands.append(segment)
            buf.clear()
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        commands.append(tail)
    return commands


def _parse_emote_id(script: str) -> int | None:
    for cmd in _split_script_commands(script):
        match = _EMOTE_CMD_RE.match(cmd)
        if match is not None:
            return int(match.group(2))
    return None


def _update_script_emote(script: str, emote_id: int | None) -> str:
    """Set, replace, or remove the emote command while preserving all other commands."""
    commands = _split_script_commands(script)
    updated: list[str] = []
    replaced = False
    for cmd in commands:
        match = _EMOTE_CMD_RE.match(cmd)
        if match is not None:
            if emote_id is not None and not replaced:
                updated.append(f"emote {match.group(1)} {emote_id}")
                replaced = True
            continue
        updated.append(cmd)
    if emote_id is not None and not replaced:
        updated.insert(0, f"emote $npc {emote_id}")
    if not updated:
        return ""
    return "/" + "/".join(updated)


def _line_count_for_rule(rule: MovieReactionRule | None) -> int:
    if rule is None:
        return 0
    sr = rule.special_responses
    return sum(
        1 for line in (sr.before_movie, sr.during_movie, sr.after_movie)
        if line is not None and not line.is_empty
    )


class _MovieCard(QFrame):
    """Compact visual card for one Stardew movie with 1-click taste pills and screening editor trigger."""

    tasteChosen = Signal(str, str)
    editRequested = Signal(str)

    def __init__(self, movie: VanillaMovieDef, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.movie = movie
        self._selected = False
        self._active_taste: str = ""
        self._applied_style: str | None = None
        self.setObjectName("movieCard")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._build_ui()
        self.set_state(explicit_taste="", inherited_taste="like", line_count=0, selected=False)

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 9)
        lay.setSpacing(6)

        # Season header band
        bg_tint, border_tint = _SEASON_TINTS.get(self.movie.season, (COLORS["highlight"], COLORS["rule"]))
        self._band = QFrame()
        _set_stylesheet_if_changed(
            self._band,
            f"QFrame {{ background: {bg_tint}; border: 1px solid {border_tint}; border-radius: 4px; }}",
        )
        band_lay = QHBoxLayout(self._band)
        band_lay.setContentsMargins(6, 3, 6, 3)
        band_lay.setSpacing(5)

        self._emblem_lbl = QLabel()
        self._emblem_lbl.setFixedSize(14, 14)
        self._emblem_lbl.setPixmap(season_emblem_pixmap(self.movie.season, 14))
        band_lay.addWidget(self._emblem_lbl, 0)

        self._meta_lbl = label(f"{self.movie.season.title()} · {_year_parity_text(self.movie)}", "hint")
        _set_stylesheet_if_changed(
            self._meta_lbl,
            f"color: {COLORS['text']}; font-size: 11px; font-weight: 600;",
        )
        band_lay.addWidget(self._meta_lbl, 1)
        lay.addWidget(self._band)

        self.title_lbl = label(self.movie.title, None, True)
        self.title_lbl.setFont(ui_font(12, bold=True))
        self.title_lbl.setMinimumWidth(0)
        lay.addWidget(self.title_lbl)

        genres_txt = ", ".join(tag.title() for tag in self.movie.tags) if self.movie.tags else "General"
        self.genres_lbl = label(genres_txt, "hint", True)
        self.genres_lbl.setMinimumWidth(0)
        lay.addWidget(self.genres_lbl)

        # Wrapping 4-state taste pills (Love / Like / Dislike / Decline) — zero clipping at any width!
        pills_host = QWidget()
        pills_host.setMinimumWidth(0)
        pills_flow = WrapFlowLayout(pills_host, h_spacing=3, v_spacing=3)
        pill_font = ui_font(11, semibold=True)
        self._taste_buttons: dict[str, QToolButton] = {}
        for resp in MOVIE_RESPONSES:
            btn = QToolButton()
            btn.setFont(pill_font)
            btn.setText(_RESPONSE_LABELS[resp])
            btn.setToolTip(f"{_RESPONSE_LABELS[resp]} ({_RESPONSE_POINTS_HELP[resp]})")
            btn.setAccessibleName(f"{self.movie.title} {_RESPONSE_LABELS[resp]}")
            btn.clicked.connect(lambda _=False, r=resp: self.tasteChosen.emit(self.movie.id, r))
            self._taste_buttons[resp] = btn
            pills_flow.addWidget(btn)
        lay.addWidget(pills_host)

        # Footer: line count + edit button
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 2, 0, 0)
        foot.setSpacing(6)
        self.status_lbl = label("Default lines", "hint", True)
        self.status_lbl.setMinimumWidth(0)
        foot.addWidget(self.status_lbl, 1)

        self.edit_btn = QToolButton()
        self.edit_btn.setFont(ui_font(11, semibold=True))
        self.edit_btn.setText("Edit lines")
        self.edit_btn.setAccessibleName(f"Edit screening lines for {self.movie.title}")
        self.edit_btn.clicked.connect(lambda _=False: self.editRequested.emit(self.movie.id))
        foot.addWidget(self.edit_btn, 0)
        lay.addLayout(foot)

    def update_movie(self, movie: VanillaMovieDef) -> None:
        """Update card metadata in-place without destroying child widgets."""
        if movie == self.movie:
            return
        prev_season = self.movie.season
        self.movie = movie
        if movie.season != prev_season:
            bg_tint, border_tint = _SEASON_TINTS.get(movie.season, (COLORS["highlight"], COLORS["rule"]))
            _set_stylesheet_if_changed(
                self._band,
                f"QFrame {{ background: {bg_tint}; border: 1px solid {border_tint}; border-radius: 4px; }}",
            )
            self._emblem_lbl.setPixmap(season_emblem_pixmap(movie.season, 14))
        self._meta_lbl.setText(f"{movie.season.title()} · {_year_parity_text(movie)}")
        self.title_lbl.setText(movie.title)
        genres_txt = ", ".join(tag.title() for tag in movie.tags) if movie.tags else "General"
        self.genres_lbl.setText(genres_txt)
        for resp, btn in self._taste_buttons.items():
            btn.setAccessibleName(f"{movie.title} {_RESPONSE_LABELS[resp]}")
        self.edit_btn.setAccessibleName(f"Edit screening lines for {movie.title}")

    def set_state(
        self,
        *,
        explicit_taste: str,
        inherited_taste: str,
        line_count: int,
        selected: bool,
    ) -> None:
        self._selected = bool(selected)
        self._active_taste = explicit_taste
        border = COLORS["cedar_dark"] if selected else COLORS["rule"]
        bg = COLORS["gold_soft"] if selected else COLORS["paper"]
        bw = "2px" if selected else "1px"
        card_css = f"QFrame#movieCard {{ background: {bg}; border: {bw} solid {border}; border-radius: 5px; }}"
        _set_stylesheet_if_changed(self, card_css)
        for resp, btn in self._taste_buttons.items():
            _set_stylesheet_if_changed(btn, _pill_css(resp, active=(resp == explicit_taste)))

        if line_count > 0:
            line_note = f"{line_count}/3 lines"
        elif explicit_taste:
            line_note = "Default lines"
        else:
            line_note = f"Auto: {_RESPONSE_LABELS.get(inherited_taste, 'Like')}"
        if self.status_lbl.text() != line_note:
            self.status_lbl.setText(line_note)
        edit_text = "Editing" if selected else "Edit lines"
        if self.edit_btn.text() != edit_text:
            self.edit_btn.setText(edit_text)
        _set_stylesheet_if_changed(self.edit_btn, _pill_css("gold", active=selected))


class _SnackCard(QFrame):
    """Compact visual card for one theater concession with 1-click Love / Like / Dislike pills."""

    tasteToggled = Signal(str, str)

    def __init__(self, concession: VanillaConcessionDef, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.concession = concession
        self._applied_style: str | None = None
        self.setObjectName("snackCard")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._build_ui()
        self.set_state(explicit_bucket="", inherited_bucket="")

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(9, 7, 9, 8)
        lay.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self.name_lbl = label(self.concession.display_name or self.concession.name, None, True)
        self.name_lbl.setFont(ui_font(12, bold=True))
        self.name_lbl.setMinimumWidth(0)
        top.addWidget(self.name_lbl, 1)

        self.price_lbl = label(f"{self.concession.price}g", "hint")
        top.addWidget(self.price_lbl, 0)
        lay.addLayout(top)

        tags_txt = ", ".join(self.concession.tags) if self.concession.tags else "No flavor tags"
        self.tags_lbl = label(tags_txt, "hint", True)
        self.tags_lbl.setMinimumWidth(0)
        lay.addWidget(self.tags_lbl)

        pills_host = QWidget()
        pills_host.setMinimumWidth(0)
        pills_flow = WrapFlowLayout(pills_host, h_spacing=3, v_spacing=3)
        pill_font = ui_font(11, semibold=True)
        self._buttons: dict[str, QToolButton] = {}
        for bucket, caption in (("loved", "Love"), ("liked", "Like"), ("disliked", "Dislike")):
            btn = QToolButton()
            btn.setFont(pill_font)
            btn.setText(caption)
            btn.setAccessibleName(f"{self.concession.name} {caption}")
            btn.clicked.connect(lambda _=False, b=bucket: self.tasteToggled.emit(self.concession.name, b))
            self._buttons[bucket] = btn
            pills_flow.addWidget(btn)
        lay.addWidget(pills_host)

        self.inherited_lbl = label("", "hint", True)
        self.inherited_lbl.setVisible(False)
        lay.addWidget(self.inherited_lbl)

    def update_concession(self, concession: VanillaConcessionDef) -> None:
        """Update concession metadata in-place without destroying child widgets."""
        if concession == self.concession:
            return
        self.concession = concession
        self.name_lbl.setText(concession.display_name or concession.name)
        self.price_lbl.setText(f"{concession.price}g")
        tags_txt = ", ".join(concession.tags) if concession.tags else "No flavor tags"
        self.tags_lbl.setText(tags_txt)

    def set_state(self, *, explicit_bucket: str, inherited_bucket: str) -> None:
        tone_borders = {
            "loved": COLORS["accent"],
            "liked": COLORS["success"],
            "disliked": COLORS["warning_rule"],
        }
        active_bucket = explicit_bucket or inherited_bucket
        border = tone_borders.get(active_bucket, COLORS["rule"])
        card_css = f"QFrame#snackCard {{ background: {COLORS['paper']}; border: 1px solid {border}; border-radius: 5px; }}"
        _set_stylesheet_if_changed(self, card_css)
        for bucket, btn in self._buttons.items():
            _set_stylesheet_if_changed(btn, _pill_css(bucket, active=(bucket == explicit_bucket)))

        if not explicit_bucket and inherited_bucket:
            pretty = {"loved": "Love", "liked": "Like", "disliked": "Dislike"}.get(inherited_bucket, "")
            note = f"From flavor tag: {pretty}"
            if self.inherited_lbl.text() != note:
                self.inherited_lbl.setText(note)
            if not self.inherited_lbl.isVisible():
                self.inherited_lbl.setVisible(True)
        elif self.inherited_lbl.isVisible():
            self.inherited_lbl.setVisible(False)


class MoviesPage(QWidget):
    """Movie Theater studio mounted as Tab 5 (`Movies`) inside `Conversations`."""

    changed = Signal()
    contextChanged = Signal()
    openDesignerRequested = Signal(str)
    _catalog_cache: dict[str, MovieCatalog] = {}

    @classmethod
    def clear_catalog_cache(cls) -> None:
        cls._catalog_cache.clear()

    @classmethod
    def _cached_movie_catalog(cls, game_root: Path | None) -> MovieCatalog:
        if game_root is None:
            return BUNDLED_MOVIE_CATALOG
        if load_movie_catalog is not _DEFAULT_LOAD_MOVIE_CATALOG:
            return load_movie_catalog(game_root)
        try:
            key = str(game_root.resolve())
        except OSError:
            key = str(game_root)
        cached = cls._catalog_cache.get(key)
        if cached is not None:
            return cached
        catalog = load_movie_catalog(game_root)
        if len(cls._catalog_cache) > 8:
            cls._catalog_cache.clear()
        cls._catalog_cache[key] = catalog
        return catalog

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._loading: bool = False
        self._document_ref: dict[str, Any] = {}
        self._character_ref: dict[str, Any] = {}
        self._project_file: Path | None = None
        self._game_root: Path | None = None
        self._catalog: MovieCatalog = BUNDLED_MOVIE_CATALOG
        self._tastes: MovieTastes = MovieTastes()
        self._portrait_frames: list = []

        self._active_section: str = "movies"  # "movies" | "concessions" | "invites"
        self._selected_movie_id: str = BUNDLED_MOVIE_CATALOG.movies[0].id
        self._selected_phase: str = "before_movie"  # "before_movie" | "during_movie" | "after_movie"
        self._screening_editor_open: bool = True
        self._snack_filter_bucket: str = "all"
        self._snack_search_text: str = ""
        self._movie_cols: int = 2
        self._snack_cols: int = 2
        self._last_context_movie_id: str = self._selected_movie_id
        self._last_snack_layout_sig: tuple[int, tuple[str, ...]] | None = None
        self._deferred_catalog_root: Path | None = None
        self._last_composer_context: tuple[str, tuple[int, ...]] | None = None

        self._movie_cards: dict[str, _MovieCard] = {}
        self._genre_buttons: dict[str, QToolButton] = {}
        self._fallback_buttons: dict[str, QToolButton] = {}
        self._tag_buttons: dict[str, QToolButton] = {}
        self._snack_cards: dict[str, _SnackCard] = {}

        self.setMinimumWidth(0)
        self.setAccessibleName("Movies and concessions workspace")
        self._build_ui()
        self._rebuild_movie_grid()
        self._rebuild_concession_grid()
        self._refresh_all_views()

    # === UI Construction ===

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # Clean top section switcher + quiet Ask AI button
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        top_bar.setSpacing(6)

        nav_host = QWidget()
        nav_host.setMinimumWidth(0)
        nav_flow = WrapFlowLayout(nav_host, h_spacing=5, v_spacing=4)
        self._section_group = QButtonGroup(self)
        self._section_group.setExclusive(True)
        self._section_buttons: dict[str, QToolButton] = {}
        nav_css = _nav_pill_css()
        nav_font = ui_font(12, semibold=True)
        for key, caption in (
            ("movies", "Movie tastes"),
            ("concessions", "Theater snacks"),
            ("invites", "Invitations"),
        ):
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setFont(nav_font)
            btn.setText(caption)
            btn.setStyleSheet(nav_css)
            btn.setAccessibleName(caption)
            btn.clicked.connect(lambda _=False, k=key: self._set_section(k))
            self._section_group.addButton(btn)
            self._section_buttons[key] = btn
            nav_flow.addWidget(btn)
        self._section_buttons["movies"].setChecked(True)
        top_bar.addWidget(nav_host, 1)

        self.ask_ai_btn = button("Ask AI", self._on_ask_ai_clicked, "quiet")
        self.ask_ai_btn.setIcon(sparkle_icon(14))
        self.ask_ai_btn.setIconSize(QSize(14, 14))
        self.ask_ai_btn.setToolTip("Ask the AI Designer to help write movie tastes, reactions, and snacks")
        self.ask_ai_btn.setAccessibleName("Ask AI about movies")
        top_bar.addWidget(self.ask_ai_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(top_bar)

        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(0)
        root.addWidget(self.stack, 1)

        self.movies_scroll = self._build_movies_tab()
        self.concessions_scroll = self._build_concessions_tab()
        self.invites_scroll = self._build_invites_tab()
        self.stack.addWidget(self.movies_scroll)
        self.stack.addWidget(self.concessions_scroll)
        self.stack.addWidget(self.invites_scroll)

    def _make_scroll(self, inner: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(0)
        scroll.setWidget(inner)
        return scroll

    def _build_movies_tab(self) -> QScrollArea:
        host = QWidget()
        host.setMinimumWidth(0)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 4, 12)
        lay.setSpacing(10)

        # Toolbar row for genre defaults & fallback tier shortcuts
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        self.movies_summary_lbl = label("8 Stardew Valley movies", "muted", True)
        self.movies_summary_lbl.setMinimumWidth(0)
        bar.addWidget(self.movies_summary_lbl, 1)

        self.genre_toggle_btn = QToolButton()
        self.genre_toggle_btn.setCheckable(True)
        self.genre_toggle_btn.setFont(ui_font(11, semibold=True))
        self.genre_toggle_btn.setText("Genre defaults")
        _set_stylesheet_if_changed(self.genre_toggle_btn, _pill_css("gold", active=False))
        self.genre_toggle_btn.toggled.connect(self._toggle_genre_panel)
        bar.addWidget(self.genre_toggle_btn, 0)

        self.fallback_toggle_btn = QToolButton()
        self.fallback_toggle_btn.setCheckable(True)
        self.fallback_toggle_btn.setFont(ui_font(11, semibold=True))
        self.fallback_toggle_btn.setText("Fallback lines")
        _set_stylesheet_if_changed(self.fallback_toggle_btn, _pill_css("gold", active=False))
        self.fallback_toggle_btn.toggled.connect(self._toggle_fallback_panel)
        bar.addWidget(self.fallback_toggle_btn, 0)
        lay.addLayout(bar)

        # Collapsible Genre Defaults card
        self.genre_panel = QFrame()
        self.genre_panel.setObjectName("panel")
        self.genre_panel.setVisible(False)
        gp_lay = QVBoxLayout(self.genre_panel)
        gp_lay.setContentsMargins(12, 10, 12, 10)
        gp_lay.setSpacing(6)
        gp_lay.addWidget(
            label("Genre defaults (click any genre to cycle Auto, Love, Like, Dislike, Decline)", "hint", True)
        )
        genre_host = QWidget()
        genre_host.setMinimumWidth(0)
        genre_flow = WrapFlowLayout(genre_host, h_spacing=4, v_spacing=4)
        g_font = ui_font(11, semibold=True)
        for genre in MOVIE_GENRE_TAGS:
            btn = QToolButton()
            btn.setFont(g_font)
            btn.setText(f"{genre.title()}: Auto")
            _set_stylesheet_if_changed(btn, _pill_css("gold", active=False))
            btn.setAccessibleName(f"Genre default {genre}")
            btn.clicked.connect(lambda _=False, g=genre: self._cycle_genre_rule(g))
            self._genre_buttons[genre] = btn
            genre_flow.addWidget(btn)
        gp_lay.addWidget(genre_host)
        lay.addWidget(self.genre_panel)

        # Collapsible Generic Fallback Lines picker (for modded/unspecified films)
        self.fallback_panel = QFrame()
        self.fallback_panel.setObjectName("panel")
        self.fallback_panel.setVisible(False)
        fp_lay = QVBoxLayout(self.fallback_panel)
        fp_lay.setContentsMargins(12, 10, 12, 10)
        fp_lay.setSpacing(6)
        fp_lay.addWidget(
            label("Fallback reactions for movies without custom lines (including modded movies)", "hint", True)
        )
        fb_host = QWidget()
        fb_host.setMinimumWidth(0)
        fb_flow = WrapFlowLayout(fb_host, h_spacing=5, v_spacing=4)
        for tier_key, tier_caption in _FALLBACK_TIERS:
            btn = QToolButton()
            btn.setFont(g_font)
            btn.setText(tier_caption)
            _set_stylesheet_if_changed(btn, _pill_css(tier_key, active=False))
            btn.clicked.connect(lambda _=False, tk=tier_key: self._select_movie_target(tk))
            self._fallback_buttons[tier_key] = btn
            fb_flow.addWidget(btn)
        fp_lay.addWidget(fb_host)
        lay.addWidget(self.fallback_panel)

        # 8-Movie responsive grid host
        self._movie_grid_host = QWidget()
        self._movie_grid_host.setMinimumWidth(0)
        self._movie_grid = QGridLayout(self._movie_grid_host)
        self._movie_grid.setContentsMargins(0, 0, 0, 0)
        self._movie_grid.setHorizontalSpacing(8)
        self._movie_grid.setVerticalSpacing(8)
        lay.addWidget(self._movie_grid_host)

        # Screening Reaction Editor Card (Before / During / After + ResponsePoint + Emote + DialogueComposer)
        self.screening_card = QFrame()
        self.screening_card.setObjectName("card")
        self.screening_card.setMinimumWidth(0)
        sc_lay = QVBoxLayout(self.screening_card)
        sc_lay.setContentsMargins(14, 12, 14, 12)
        sc_lay.setSpacing(8)

        sc_head = QHBoxLayout()
        sc_head.setContentsMargins(0, 0, 0, 0)
        sc_head.setSpacing(8)
        self.screening_title_lbl = label("Screening reactions", "sectionTitle", True)
        self.screening_title_lbl.setMinimumWidth(0)
        sc_head.addWidget(self.screening_title_lbl, 1)

        self.screening_close_btn = button("Hide editor", self._hide_screening_editor, "quiet")
        sc_head.addWidget(self.screening_close_btn, 0)
        sc_lay.addLayout(sc_head)

        # Phase segmented pills
        phase_host = QWidget()
        phase_host.setMinimumWidth(0)
        phase_flow = WrapFlowLayout(phase_host, h_spacing=4, v_spacing=4)
        self._phase_group = QButtonGroup(self)
        self._phase_group.setExclusive(True)
        self._phase_buttons: dict[str, QToolButton] = {}
        phase_css = _nav_pill_css()
        phase_font = ui_font(11, semibold=True)
        for pkey, plabel in (
            ("before_movie", "Before movie"),
            ("during_movie", "During movie"),
            ("after_movie", "After movie"),
        ):
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setFont(phase_font)
            btn.setText(plabel)
            btn.setStyleSheet(phase_css)
            btn.setAccessibleName(f"{plabel} reaction")
            btn.clicked.connect(lambda _=False, pk=pkey: self._set_phase(pk))
            self._phase_group.addButton(btn)
            self._phase_buttons[pkey] = btn
            phase_flow.addWidget(btn)
        self._phase_buttons["before_movie"].setChecked(True)
        sc_lay.addWidget(phase_host)

        # During-movie optional controls: Scene cue (ResponsePoint) + Emote pills
        self.during_extras = QWidget()
        self.during_extras.setMinimumWidth(0)
        de_lay = QVBoxLayout(self.during_extras)
        de_lay.setContentsMargins(0, 0, 0, 0)
        de_lay.setSpacing(6)

        self.response_point_row = QWidget()
        rp_lay = QHBoxLayout(self.response_point_row)
        rp_lay.setContentsMargins(0, 0, 0, 0)
        rp_lay.setSpacing(8)
        rp_lay.addWidget(label("Scene moment:", "fieldLabel"))
        self.response_point_combo = QComboBox()
        self.response_point_combo.setMinimumWidth(0)
        self.response_point_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.response_point_combo.setMinimumContentsLength(8)
        self.response_point_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.response_point_combo.setAccessibleName("Movie scene moment")
        install_wheel_guard(self.response_point_combo)
        self.response_point_combo.currentIndexChanged.connect(self._on_during_extras_edited)
        rp_lay.addWidget(self.response_point_combo, 1)
        de_lay.addWidget(self.response_point_row)

        emote_row = QHBoxLayout()
        emote_row.setContentsMargins(0, 0, 0, 0)
        emote_row.setSpacing(6)
        emote_row.addWidget(label("Reaction emote:", "fieldLabel"), 0, Qt.AlignmentFlag.AlignTop)
        emote_host = QWidget()
        emote_host.setMinimumWidth(0)
        emote_flow = WrapFlowLayout(emote_host, h_spacing=3, v_spacing=3)
        self._emote_buttons: dict[int | None, QToolButton] = {}
        e_font = ui_font(11, semibold=True)
        for elabel, eid in _EMOTE_CHOICES:
            btn = QToolButton()
            btn.setFont(e_font)
            btn.setText(elabel)
            btn.setAccessibleName(f"Reaction emote {elabel}")
            btn.clicked.connect(lambda _=False, val=eid: self._on_emote_picked(val))
            self._emote_buttons[eid] = btn
            emote_flow.addWidget(btn)
        emote_row.addWidget(emote_host, 1)
        de_lay.addLayout(emote_row)
        self.during_extras.setVisible(False)
        sc_lay.addWidget(self.during_extras)

        self.screening_composer = DialogueComposer(
            profile="standard",
            compact=True,
            allow_next_talk=False,
            show_preview=True,
        )
        self.screening_composer.set_placeholder_text(
            "Write what they say for this movie moment (leave blank to use Stardew defaults)..."
        )
        self.screening_composer.textEdited.connect(self._on_screening_text_edited)
        sc_lay.addWidget(self.screening_composer)

        lay.addWidget(self.screening_card)
        lay.addStretch(1)
        return self._make_scroll(host)

    def _build_concessions_tab(self) -> QScrollArea:
        host = QWidget()
        host.setMinimumWidth(0)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 4, 12)
        lay.setSpacing(10)

        # Flavor tag rules card
        tag_card = QFrame()
        tag_card.setObjectName("card")
        tag_card.setMinimumWidth(0)
        tc_lay = QVBoxLayout(tag_card)
        tc_lay.setContentsMargins(14, 12, 14, 12)
        tc_lay.setSpacing(6)
        tc_lay.addWidget(label("Flavor tag rules (13 Stardew snack categories)", "sectionTitle", True))
        tc_lay.addWidget(
            label(
                "Click a flavor tag to cycle Any, Love, Like, and Dislike. Matching snacks inherit that taste automatically.",
                "muted",
                True,
            )
        )
        tags_host = QWidget()
        tags_host.setMinimumWidth(0)
        tags_flow = WrapFlowLayout(tags_host, h_spacing=4, v_spacing=4)
        tag_font = ui_font(11, semibold=True)
        for tag in self._catalog.concession_tags:
            btn = QToolButton()
            btn.setFont(tag_font)
            btn.setText(tag)
            btn.setAccessibleName(f"Concession flavor tag {tag}")
            btn.clicked.connect(lambda _=False, t=tag: self._cycle_concession_tag(t))
            self._tag_buttons[tag] = btn
            tags_flow.addWidget(btn)
        tc_lay.addWidget(tags_host)
        lay.addWidget(tag_card)

        # Summary + filter & search controls
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(6)

        f_host = QWidget()
        f_host.setMinimumWidth(0)
        f_flow = WrapFlowLayout(f_host, h_spacing=4, v_spacing=4)
        self._snack_filter_buttons: dict[str, QToolButton] = {}
        f_font = ui_font(11, semibold=True)
        for fkey, flabel in (
            ("all", "All (24)"),
            ("loved", "Loved"),
            ("liked", "Liked"),
            ("disliked", "Disliked"),
        ):
            btn = QToolButton()
            btn.setFont(f_font)
            btn.setText(flabel)
            btn.setAccessibleName(f"Filter snacks {flabel}")
            btn.clicked.connect(lambda _=False, fk=fkey: self._set_snack_filter(fk))
            self._snack_filter_buttons[fkey] = btn
            f_flow.addWidget(btn)
        filter_row.addWidget(f_host, 1)

        self.snack_search_edit = QLineEdit()
        self.snack_search_edit.setMinimumWidth(140)
        self.snack_search_edit.setMaximumWidth(240)
        self.snack_search_edit.setPlaceholderText("Search snacks or tags...")
        self.snack_search_edit.setClearButtonEnabled(True)
        self.snack_search_edit.setAccessibleName("Search theater snacks")
        self.snack_search_edit.textChanged.connect(self._on_snack_search_changed)
        filter_row.addWidget(self.snack_search_edit, 0)
        lay.addLayout(filter_row)

        self.concessions_summary_lbl = label("Loved: 0 · Liked: 0 · Disliked: 0", "muted", True)
        lay.addWidget(self.concessions_summary_lbl)

        # Responsive 24-snack grid
        self._snack_grid_host = QWidget()
        self._snack_grid_host.setMinimumWidth(0)
        self._snack_grid = QGridLayout(self._snack_grid_host)
        self._snack_grid.setContentsMargins(0, 0, 0, 0)
        self._snack_grid.setHorizontalSpacing(8)
        self._snack_grid.setVerticalSpacing(8)
        lay.addWidget(self._snack_grid_host)

        lay.addStretch(1)
        return self._make_scroll(host)

    def _build_invites_tab(self) -> QScrollArea:
        host = QWidget()
        host.setMinimumWidth(0)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 4, 12)
        lay.setSpacing(12)

        def _make_invite_card(
            title: str,
            subtitle: str,
            placeholder: str,
            callback,
        ) -> tuple[QFrame, DialogueComposer, QLabel]:
            frame = QFrame()
            frame.setObjectName("card")
            frame.setMinimumWidth(0)
            c_lay = QVBoxLayout(frame)
            c_lay.setContentsMargins(14, 12, 14, 12)
            c_lay.setSpacing(6)
            c_lay.addWidget(label(title, "sectionTitle", True))
            sub_lbl = label(subtitle, "muted", True)
            c_lay.addWidget(sub_lbl)
            comp = DialogueComposer(
                profile="standard",
                compact=True,
                allow_next_talk=False,
                show_preview=True,
                show_preview_heading=False,
            )
            comp.set_placeholder_text(placeholder)
            comp.textEdited.connect(callback)
            c_lay.addWidget(comp)
            return frame, comp, sub_lbl

        c1, self.invite_composer, _ = _make_invite_card(
            "Movie invitation",
            "Said when the farmer offers them a movie ticket in town.",
            "Write how they accept a movie ticket...",
            self._on_invite_edited,
        )
        c2, self.spouse_invite_composer, _ = _make_invite_card(
            "Spouse invitation",
            "Said when you invite them to the theater after marriage.",
            "Write how they accept a movie ticket as your spouse...",
            self._on_spouse_invite_edited,
        )
        c3, self.reject_composer, self.reject_hint_lbl = _make_invite_card(
            "Polite decline",
            "Said when a movie is set to Decline so they politely turn down the ticket.",
            "Write how they decline a movie they do not want to see...",
            self._on_reject_edited,
        )
        lay.addWidget(c1)
        lay.addWidget(c2)
        lay.addWidget(c3)
        lay.addStretch(1)
        return self._make_scroll(host)

    # === Responsive Grid Reflow ===

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_responsive_columns()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.ensure_catalog_loaded()

    def ensure_catalog_loaded(self) -> bool:
        """Load any deferred live Stardew movie/concession catalog now."""
        pending = self._deferred_catalog_root
        if pending is None:
            return False
        self._deferred_catalog_root = None
        prev_loading = self._loading
        self._loading = True
        try:
            new_catalog = self._cached_movie_catalog(pending)
            self._apply_catalog(new_catalog)
            self._refresh_movies_view(refresh_editor=True)
            self._refresh_concessions_view()
        finally:
            self._loading = prev_loading
        return True

    def _sync_responsive_columns(self) -> None:
        w = self.width()
        if w <= 0:
            return
        target_movie_cols = 4 if w >= 980 else 2
        if target_movie_cols != self._movie_cols:
            self._movie_cols = target_movie_cols
            self._layout_movie_cards()
        target_snack_cols = 4 if w >= 980 else (3 if w >= 720 else 2)
        if target_snack_cols != self._snack_cols:
            self._snack_cols = target_snack_cols
            self._layout_snack_cards()

    def _rebuild_movie_grid(self) -> None:
        while self._movie_grid.count():
            item = self._movie_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._movie_cards.clear()
        for movie in self._catalog.movies:
            card_w = _MovieCard(movie)
            card_w.tasteChosen.connect(self._on_movie_taste_chosen)
            card_w.editRequested.connect(self._select_movie_target)
            self._movie_cards[movie.id] = card_w
        self._layout_movie_cards()

    def _layout_movie_cards(self) -> None:
        cols = max(1, self._movie_cols)
        for idx, movie in enumerate(self._catalog.movies):
            card_w = self._movie_cards.get(movie.id)
            if card_w is None:
                continue
            self._movie_grid.addWidget(card_w, idx // cols, idx % cols)
        for c in range(4):
            self._movie_grid.setColumnStretch(c, 1 if c < cols else 0)

    def _rebuild_concession_grid(self) -> None:
        self._last_snack_layout_sig = None
        while self._snack_grid.count():
            item = self._snack_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._snack_cards.clear()
        for conc in self._catalog.concessions:
            card_w = _SnackCard(conc)
            card_w.tasteToggled.connect(self._on_snack_taste_toggled)
            self._snack_cards[conc.name] = card_w
        self._layout_snack_cards()

    def _layout_snack_cards(self) -> None:
        cols = max(1, self._snack_cols)
        needle = self._snack_search_text.strip().casefold()
        visible_names: list[str] = []
        visibility_map: list[tuple[_SnackCard, bool]] = []
        for conc in self._catalog.concessions:
            card_w = self._snack_cards.get(conc.name)
            if card_w is None:
                continue
            explicit = self._explicit_snack_bucket(conc.name)
            inherited = self._inherited_snack_bucket(conc)
            effective = explicit or inherited
            matches_bucket = (
                self._snack_filter_bucket == "all" or effective == self._snack_filter_bucket
            )
            haystack = f"{conc.display_name} {conc.name} {' '.join(conc.tags)}".casefold()
            matches_text = not needle or needle in haystack
            show = matches_bucket and matches_text
            visibility_map.append((card_w, show))
            if show:
                visible_names.append(conc.name)
        layout_sig = (cols, tuple(visible_names))
        if layout_sig == self._last_snack_layout_sig:
            return
        self._last_snack_layout_sig = layout_sig
        while self._snack_grid.count():
            self._snack_grid.takeAt(0)
        visible_pos = 0
        for card_w, show in visibility_map:
            card_w.setVisible(show)
            if show:
                self._snack_grid.addWidget(card_w, visible_pos // cols, visible_pos % cols)
                visible_pos += 1
        for c in range(4):
            self._snack_grid.setColumnStretch(c, 1 if c < cols else 0)

    def _apply_catalog(self, new_catalog: MovieCatalog) -> None:
        old_catalog = self._catalog
        self._catalog = new_catalog
        if new_catalog.movies != old_catalog.movies:
            if list(self._movie_cards.keys()) == [m.id for m in new_catalog.movies]:
                for movie in new_catalog.movies:
                    self._movie_cards[movie.id].update_movie(movie)
            else:
                self._rebuild_movie_grid()
        if new_catalog.concessions != old_catalog.concessions:
            if list(self._snack_cards.keys()) == [c.name for c in new_catalog.concessions]:
                for conc in new_catalog.concessions:
                    self._snack_cards[conc.name].update_concession(conc)
            else:
                self._rebuild_concession_grid()

    # === Public Document & Studio Contract ===

    def movie_tastes(self) -> MovieTastes:
        return self._tastes

    def selected_movie_id(self) -> str:
        return self._selected_movie_id

    def active_section(self) -> str:
        return self._active_section

    def load_document(
        self,
        document: dict[str, Any],
        *,
        project_file: Path | str | None = None,
        game_root: Path | str | None = None,
        defer_catalog: bool = False,
    ) -> None:
        """Load ``character['movies']`` and catalog without emitting change signals."""
        self._loading = True
        try:
            self._document_ref = document if isinstance(document, dict) else {}
            if isinstance(self._document_ref.get("character"), dict):
                self._character_ref = self._document_ref["character"]
            else:
                self._character_ref = self._document_ref
            self._project_file = Path(project_file) if project_file else None
            self._game_root = Path(game_root) if game_root else None
            self._deferred_catalog_root = None

            if defer_catalog and self._game_root is not None and load_movie_catalog is _DEFAULT_LOAD_MOVIE_CATALOG:
                try:
                    cache_key = str(self._game_root.resolve())
                except OSError:
                    cache_key = str(self._game_root)
                cached = self._catalog_cache.get(cache_key)
                if cached is not None:
                    self._apply_catalog(cached)
                else:
                    self._deferred_catalog_root = self._game_root
            else:
                new_catalog = self._cached_movie_catalog(self._game_root)
                self._apply_catalog(new_catalog)

            self._tastes = parse_movie_tastes(self._character_ref.get("movies"))
            self._load_character_portraits()

            # Pick first movie with authored lines or first vanilla movie
            valid_ids = [m.id for m in self._catalog.movies]
            if self._selected_movie_id not in valid_ids:
                first_authored = next(
                    (r.tag for r in self._tastes.reactions if r.tag in valid_ids),
                    valid_ids[0] if valid_ids else "",
                )
                self._selected_movie_id = first_authored

            self._refresh_all_views()
            self._emit_context_if_changed(force=False)
        finally:
            self._loading = False

    def apply_to_character(self, character: dict[str, Any]) -> None:
        if isinstance(character, dict):
            character["movies"] = serialize_movie_tastes(self._tastes)

    def workspace_context_fragment(self) -> dict[str, Any]:
        return {
            "selected_movie_id": self._selected_movie_id,
        }

    def focus_anchor(self, anchor: StudioAnchor | str) -> bool:
        parsed = parse_studio_anchor(anchor) if isinstance(anchor, str) else anchor
        if parsed is None or parsed.scheme != "movie":
            return False
        if parsed.action == "concessions":
            self._set_section("concessions")
            return True
        if parsed.action == "invites":
            self._set_section("invites")
            return True
        target = parsed.target_id.strip()
        if not target:
            self._set_section("movies")
            return True
        known_ids = {m.id for m in self._catalog.movies}
        known_tags = known_ids | {k for k, _ in _FALLBACK_TIERS} | set(MOVIE_GENRE_TAGS) | {
            r.tag for r in self._tastes.reactions
        }
        if target in known_tags:
            self._set_section("movies")
            self._select_movie_target(target)
            return True
        return False

    def refresh_from_external_edit(
        self,
        document: dict[str, Any],
        *,
        project_file: Path | str | None = None,
        game_root: Path | str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> None:
        """Refresh after an external/AI edit preserving section, movie, phase, and scroll."""
        prev_section = self._active_section
        prev_movie = self._selected_movie_id
        prev_phase = self._selected_phase
        prev_movies_y = self.movies_scroll.verticalScrollBar().value()
        prev_conc_y = self.concessions_scroll.verticalScrollBar().value()
        prev_inv_y = self.invites_scroll.verticalScrollBar().value()

        self._loading = True
        try:
            self._document_ref = document if isinstance(document, dict) else {}
            if isinstance(self._document_ref.get("character"), dict):
                self._character_ref = self._document_ref["character"]
            else:
                self._character_ref = self._document_ref
            if project_file is not None:
                self._project_file = Path(project_file)
            if game_root is not None:
                self._game_root = Path(game_root)
                new_catalog = self._cached_movie_catalog(self._game_root)
                self._apply_catalog(new_catalog)

            self._tastes = parse_movie_tastes(self._character_ref.get("movies"))
            self._load_character_portraits()
            self._active_section = prev_section
            self._selected_movie_id = prev_movie
            self._selected_phase = prev_phase
            self._refresh_all_views()

            if isinstance(receipt, dict) and receipt.get("anchor"):
                self.focus_anchor(str(receipt["anchor"]))
            else:
                self._set_section(prev_section)
            self.movies_scroll.verticalScrollBar().setValue(prev_movies_y)
            self.concessions_scroll.verticalScrollBar().setValue(prev_conc_y)
            self.invites_scroll.verticalScrollBar().setValue(prev_inv_y)
        finally:
            self._loading = False
        self._emit_context_if_changed(force=False)

    # === Internal State Helpers ===

    def _character_display_name(self) -> str:
        return str(self._character_ref.get("name") or "").strip() or "Character"

    def _load_character_portraits(self) -> None:
        self._portrait_frames = []
        if (
            self._project_file is not None
            and isinstance(self._document_ref, dict)
            and isinstance(self._document_ref.get("artwork"), dict)
        ):
            try:
                path = resolve_artwork(self._document_ref, self._project_file, "portrait")
                if path is not None and path.is_file():
                    self._portrait_frames = portrait_frames(path)
            except (ProjectError, ValueError, OSError):
                self._portrait_frames = []

    def _sync_to_character(self) -> None:
        if isinstance(self._character_ref, dict):
            self._character_ref["movies"] = serialize_movie_tastes(self._tastes)

    def _emit_changed(self) -> None:
        if not self._loading:
            self.changed.emit()
            self._emit_context_if_changed(force=False)

    def _emit_context_if_changed(self, *, force: bool = False) -> None:
        if force or self._selected_movie_id != self._last_context_movie_id:
            self._last_context_movie_id = self._selected_movie_id
            if not self._loading:
                self.contextChanged.emit()

    def _rule_for_tag(self, tag: str) -> MovieReactionRule | None:
        for rule in self._tastes.reactions:
            if rule.tag == tag and not rule.whitelist:
                return rule
        return None

    def _inherited_movie_taste(self, movie: VanillaMovieDef) -> str:
        for tag in movie.tags:
            rule = self._rule_for_tag(tag)
            if rule is not None:
                return rule.response
        wild = self._rule_for_tag("*")
        if wild is not None:
            return wild.response
        return "like"

    def _upsert_rule(self, tag: str, updater) -> None:
        rules = list(self._tastes.reactions)
        idx = next((i for i, r in enumerate(rules) if r.tag == tag and not r.whitelist), -1)
        existing = rules[idx] if idx >= 0 else None
        updated = updater(existing)
        if updated is None:
            if idx >= 0:
                rules.pop(idx)
        elif idx >= 0:
            rules[idx] = updated
        else:
            rules.append(updated)
        self._tastes = replace(self._tastes, reactions=tuple(rules))
        self._sync_to_character()

    def _explicit_snack_bucket(self, name: str) -> str:
        if name in self._tastes.concessions.loved:
            return "loved"
        if name in self._tastes.concessions.liked:
            return "liked"
        if name in self._tastes.concessions.disliked:
            return "disliked"
        return ""

    def _inherited_snack_bucket(self, conc: VanillaConcessionDef) -> str:
        for bucket_name in ("loved", "liked", "disliked"):
            bucket_set = set(getattr(self._tastes.concessions, bucket_name))
            if any(tag in bucket_set for tag in conc.tags):
                return bucket_name
        return ""

    # === Refresh Views ===

    def _refresh_all_views(self) -> None:
        self._sync_composer_contexts()
        self._refresh_movies_view()
        self._refresh_concessions_view()
        self._refresh_invites_view()

    def _sync_composer_contexts(self) -> None:
        speaker = self._character_display_name()
        portrait_sig = tuple(
            p.cacheKey() if hasattr(p, "cacheKey") else id(p)
            for p in self._portrait_frames
        )
        ctx_key = (speaker, portrait_sig)
        if ctx_key == self._last_composer_context:
            return
        self._last_composer_context = ctx_key
        for comp in (
            self.screening_composer,
            self.invite_composer,
            self.spouse_invite_composer,
            self.reject_composer,
        ):
            comp.set_context(speaker_name=speaker, portraits=self._portrait_frames)

    def _refresh_movies_view(self, *, refresh_editor: bool = True) -> None:
        movie_count = len(self._catalog.movies)
        custom_count = sum(
            1 for m in self._catalog.movies if self._rule_for_tag(m.id) is not None
        )
        self.movies_summary_lbl.setText(
            f"{movie_count} valley movies · {custom_count} customized"
        )
        for movie in self._catalog.movies:
            card_w = self._movie_cards.get(movie.id)
            if card_w is None:
                continue
            rule = self._rule_for_tag(movie.id)
            card_w.set_state(
                explicit_taste=rule.response if rule is not None else "",
                inherited_taste=self._inherited_movie_taste(movie),
                line_count=_line_count_for_rule(rule),
                selected=(self._screening_editor_open and self._selected_movie_id == movie.id),
            )
        for genre, btn in self._genre_buttons.items():
            rule = self._rule_for_tag(genre)
            if rule is not None:
                btn.setText(f"{genre.title()}: {_RESPONSE_LABELS[rule.response]}")
                _set_stylesheet_if_changed(btn, _pill_css(rule.response, active=True))
            else:
                btn.setText(f"{genre.title()}: Auto")
                _set_stylesheet_if_changed(btn, _pill_css("gold", active=False))
        for tier_key, btn in self._fallback_buttons.items():
            rule = self._rule_for_tag(tier_key)
            cnt = _line_count_for_rule(rule)
            base_lbl = dict(_FALLBACK_TIERS)[tier_key]
            btn.setText(f"{base_lbl} ({cnt}/3)" if cnt else base_lbl)
            _set_stylesheet_if_changed(
                btn,
                _pill_css(
                    tier_key,
                    active=(self._screening_editor_open and self._selected_movie_id == tier_key),
                ),
            )
        if refresh_editor:
            self._refresh_screening_editor()
        else:
            self._refresh_phase_badges()

    def _refresh_phase_badges(self) -> None:
        rule = self._rule_for_tag(self._selected_movie_id)
        sr = rule.special_responses if rule is not None else MovieSpecialResponses()
        for pkey, base_lbl in (
            ("before_movie", "Before movie"),
            ("during_movie", "During movie"),
            ("after_movie", "After movie"),
        ):
            line = getattr(sr, pkey)
            has_txt = line is not None and not line.is_empty
            btn = self._phase_buttons[pkey]
            btn.setText(f"{base_lbl} *" if has_txt else base_lbl)
            with QSignalBlocker(btn):
                btn.setChecked(pkey == self._selected_phase)

    def _refresh_screening_editor(self) -> None:
        self.screening_card.setVisible(self._screening_editor_open and bool(self._selected_movie_id))
        if not self._screening_editor_open or not self._selected_movie_id:
            return
        movie_by_id = {m.id: m for m in self._catalog.movies}
        movie = movie_by_id.get(self._selected_movie_id)
        rule = self._rule_for_tag(self._selected_movie_id)

        if movie is not None:
            eff_taste = rule.response if rule is not None else self._inherited_movie_taste(movie)
            self.screening_title_lbl.setText(
                f"{movie.title} · {_RESPONSE_LABELS[eff_taste]} ({_RESPONSE_POINTS_HELP[eff_taste]})"
            )
        else:
            fallback_name = dict(_FALLBACK_TIERS).get(self._selected_movie_id, self._selected_movie_id)
            self.screening_title_lbl.setText(f"Screening reactions · {fallback_name}")

        sr = rule.special_responses if rule is not None else MovieSpecialResponses()
        for pkey, base_lbl in (
            ("before_movie", "Before movie"),
            ("during_movie", "During movie"),
            ("after_movie", "After movie"),
        ):
            line = getattr(sr, pkey)
            has_txt = line is not None and not line.is_empty
            btn = self._phase_buttons[pkey]
            btn.setText(f"{base_lbl} *" if has_txt else base_lbl)
            with QSignalBlocker(btn):
                btn.setChecked(pkey == self._selected_phase)

        current_line = getattr(sr, self._selected_phase)
        self.screening_composer.set_canonical_text(current_line.text if current_line is not None else "")

        is_during = self._selected_phase == "during_movie"
        self.during_extras.setVisible(is_during)
        if is_during:
            cues = movie.response_points if movie is not None else ()
            current_rp = current_line.response_point.strip() if current_line is not None else ""
            show_rp = bool(cues) or bool(current_rp)
            self.response_point_row.setVisible(show_rp)
            if show_rp:
                with QSignalBlocker(self.response_point_combo):
                    self.response_point_combo.clear()
                    self.response_point_combo.addItem("Default screening moment", "")
                    for cue in cues:
                        self.response_point_combo.addItem(_response_point_label(cue), cue)
                    if current_rp and self.response_point_combo.findData(current_rp) < 0:
                        self.response_point_combo.addItem(_response_point_label(current_rp), current_rp)
                    idx = self.response_point_combo.findData(current_rp)
                    self.response_point_combo.setCurrentIndex(idx if idx >= 0 else 0)
            active_emote = _parse_emote_id(current_line.script) if current_line is not None else None
            for eid, btn in self._emote_buttons.items():
                _set_stylesheet_if_changed(btn, _pill_css("gold", active=(eid == active_emote)))

    def _refresh_concessions_view(self) -> None:
        conc = self._tastes.concessions
        self.concessions_summary_lbl.setText(
            f"Loved: {len(conc.loved)} · Liked: {len(conc.liked)} · Disliked: {len(conc.disliked)}"
        )
        for tag, btn in self._tag_buttons.items():
            bucket = self._explicit_snack_bucket(tag)
            if bucket:
                pretty = {"loved": "Love", "liked": "Like", "disliked": "Dislike"}[bucket]
                btn.setText(f"{tag}: {pretty}")
                _set_stylesheet_if_changed(btn, _pill_css(bucket, active=True))
            else:
                btn.setText(tag)
                _set_stylesheet_if_changed(btn, _pill_css("gold", active=False))

        for fkey, btn in self._snack_filter_buttons.items():
            _set_stylesheet_if_changed(
                btn,
                _pill_css(fkey if fkey != "all" else "gold", active=(fkey == self._snack_filter_bucket)),
            )

        for item in self._catalog.concessions:
            card_w = self._snack_cards.get(item.name)
            if card_w is not None:
                card_w.set_state(
                    explicit_bucket=self._explicit_snack_bucket(item.name),
                    inherited_bucket=self._inherited_snack_bucket(item),
                )
        self._layout_snack_cards()

    def _refresh_invites_view(self) -> None:
        self.invite_composer.set_canonical_text(self._tastes.invite_dialogue)
        self.spouse_invite_composer.set_canonical_text(self._tastes.spouse_invite_dialogue)
        self.reject_composer.set_canonical_text(self._tastes.reject_movie_dialogue)
        self._refresh_reject_hint()

    def _refresh_reject_hint(self) -> None:
        has_decline = any(r.response == "reject" for r in self._tastes.reactions)
        if has_decline and not self._tastes.reject_movie_dialogue.strip():
            self.reject_hint_lbl.setText(
                "At least one movie is set to Decline — write a polite line here so Stardew does not fall back to generic refusal text."
            )
            _set_stylesheet_if_changed(self.reject_hint_lbl, f"color: {COLORS['warning']}; font-weight: 600;")
        else:
            self.reject_hint_lbl.setText(
                "Said when a movie is set to Decline so they politely turn down the ticket."
            )
            _set_stylesheet_if_changed(self.reject_hint_lbl, "")

    # === Interaction Slots ===

    def _set_section(self, section: str) -> None:
        idx_map = {"movies": 0, "concessions": 1, "invites": 2}
        if section not in idx_map:
            return
        self._active_section = section
        self.stack.setCurrentIndex(idx_map[section])
        for key, btn in self._section_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(key == section)

    def _toggle_genre_panel(self, checked: bool) -> None:
        self.genre_panel.setVisible(bool(checked))
        _set_stylesheet_if_changed(self.genre_toggle_btn, _pill_css("gold", active=bool(checked)))

    def _toggle_fallback_panel(self, checked: bool) -> None:
        self.fallback_panel.setVisible(bool(checked))
        _set_stylesheet_if_changed(self.fallback_toggle_btn, _pill_css("gold", active=bool(checked)))

    def _hide_screening_editor(self) -> None:
        self._screening_editor_open = False
        self._refresh_movies_view()

    def _select_movie_target(self, target_tag: str) -> None:
        self._selected_movie_id = target_tag
        self._screening_editor_open = True
        self._refresh_movies_view()
        self._emit_context_if_changed(force=False)

    def _set_phase(self, phase: str) -> None:
        if phase not in ("before_movie", "during_movie", "after_movie"):
            return
        self._selected_phase = phase
        self._refresh_screening_editor()

    def _on_movie_taste_chosen(self, movie_id: str, response: str) -> None:
        if self._loading or response not in MOVIE_RESPONSES:
            return

        def _update(existing: MovieReactionRule | None) -> MovieReactionRule | None:
            if existing is None:
                return MovieReactionRule(id=f"reaction_{movie_id}", tag=movie_id, response=response)  # type: ignore[arg-type]
            return replace(existing, response=response)  # type: ignore[arg-type]

        self._upsert_rule(movie_id, _update)
        self._selected_movie_id = movie_id
        self._screening_editor_open = True
        self._refresh_movies_view()
        self._refresh_invites_view()
        self._emit_changed()

    def _cycle_genre_rule(self, genre: str) -> None:
        if self._loading:
            return
        existing = self._rule_for_tag(genre)
        cur_val = existing.response if existing is not None else None
        nxt = _GENRE_CYCLE[(_GENRE_CYCLE.index(cur_val) + 1) % len(_GENRE_CYCLE)]

        def _update(rule: MovieReactionRule | None) -> MovieReactionRule | None:
            if nxt is None:
                if rule is not None and not rule.special_responses.is_empty:
                    return replace(rule, response="like")
                return None
            if rule is None:
                return MovieReactionRule(id=f"genre_{genre}", tag=genre, response=nxt)
            return replace(rule, response=nxt)

        self._upsert_rule(genre, _update)
        self._refresh_movies_view()
        self._refresh_invites_view()
        self._emit_changed()

    def _mutate_current_phase_line(self, mutator, *, refresh_editor: bool = True) -> None:
        if self._loading or not self._selected_movie_id:
            return
        tag = self._selected_movie_id
        phase = self._selected_phase

        def _update(existing: MovieReactionRule | None) -> MovieReactionRule | None:
            base = existing
            if base is None:
                default_resp: MovieResponse = "like"
                movie_by_id = {m.id: m for m in self._catalog.movies}
                if tag in movie_by_id:
                    inherited = self._inherited_movie_taste(movie_by_id[tag])
                    if inherited in MOVIE_RESPONSES:
                        default_resp = inherited  # type: ignore[assignment]
                base = MovieReactionRule(id=f"reaction_{tag}", tag=tag, response=default_resp)
            cur_line = getattr(base.special_responses, phase) or MovieResponseLine()
            new_line = mutator(cur_line)
            if new_line is not None and new_line.is_empty:
                new_line = None
            new_sr = replace(base.special_responses, **{phase: new_line})
            return replace(base, special_responses=new_sr)

        self._upsert_rule(tag, _update)
        self._refresh_movies_view(refresh_editor=refresh_editor)
        self._emit_changed()

    def _on_screening_text_edited(self, canonical_text: str) -> None:
        if self._loading:
            return
        self._mutate_current_phase_line(lambda line: replace(line, text=canonical_text), refresh_editor=False)

    def _on_during_extras_edited(self, *_args) -> None:
        if self._loading or self._selected_phase != "during_movie":
            return
        rp = str(self.response_point_combo.currentData() or "")
        self._mutate_current_phase_line(lambda line: replace(line, response_point=rp))

    def _on_emote_picked(self, emote_id: int | None) -> None:
        if self._loading or self._selected_phase != "during_movie":
            return
        self._mutate_current_phase_line(
            lambda line: replace(line, script=_update_script_emote(line.script, emote_id))
        )

    def _set_concession_entry_bucket(self, entry: str, target_bucket: str | None) -> None:
        conc = self._tastes.concessions
        loved = [x for x in conc.loved if x != entry]
        liked = [x for x in conc.liked if x != entry]
        disliked = [x for x in conc.disliked if x != entry]
        if target_bucket == "loved":
            loved.append(entry)
        elif target_bucket == "liked":
            liked.append(entry)
        elif target_bucket == "disliked":
            disliked.append(entry)
        self._tastes = replace(
            self._tastes,
            concessions=ConcessionTastes(
                loved=tuple(loved),
                liked=tuple(liked),
                disliked=tuple(disliked),
                extra=conc.extra,
            ),
        )
        self._sync_to_character()
        self._refresh_concessions_view()
        self._emit_changed()

    def _cycle_concession_tag(self, tag: str) -> None:
        if self._loading:
            return
        cur = self._explicit_snack_bucket(tag) or None
        nxt = _TAG_CYCLE[(_TAG_CYCLE.index(cur) + 1) % len(_TAG_CYCLE)]
        self._set_concession_entry_bucket(tag, nxt)

    def _on_snack_taste_toggled(self, snack_name: str, bucket: str) -> None:
        if self._loading:
            return
        cur = self._explicit_snack_bucket(snack_name)
        self._set_concession_entry_bucket(snack_name, None if cur == bucket else bucket)

    def _set_snack_filter(self, bucket: str) -> None:
        self._snack_filter_bucket = bucket
        self._refresh_concessions_view()

    def _on_snack_search_changed(self, text: str) -> None:
        self._snack_search_text = text
        self._layout_snack_cards()

    def _on_invite_edited(self, canonical: str) -> None:
        if self._loading:
            return
        self._tastes = replace(self._tastes, invite_dialogue=canonical)
        self._sync_to_character()
        self._emit_changed()

    def _on_spouse_invite_edited(self, canonical: str) -> None:
        if self._loading:
            return
        self._tastes = replace(self._tastes, spouse_invite_dialogue=canonical)
        self._sync_to_character()
        self._emit_changed()

    def _on_reject_edited(self, canonical: str) -> None:
        if self._loading:
            return
        self._tastes = replace(self._tastes, reject_movie_dialogue=canonical)
        self._sync_to_character()
        self._refresh_reject_hint()
        self._emit_changed()

    def _on_ask_ai_clicked(self) -> None:
        char_name = self._character_display_name()
        if self._active_section == "concessions":
            prompt = (
                f"Pick fitting loved, liked, and disliked movie theater snacks and flavor tags for {char_name}."
            )
        elif self._active_section == "invites":
            prompt = (
                f"Write movie theater invitation, spouse invitation, and polite decline lines in {char_name}'s voice."
            )
        else:
            movie = next((m for m in self._catalog.movies if m.id == self._selected_movie_id), None)
            if movie is not None:
                prompt = (
                    f"Set {char_name}'s movie tastes across all 8 Stardew movies and write "
                    f"Before, During, and After screening reactions for '{movie.title}'."
                )
            else:
                prompt = (
                    f"Set {char_name}'s movie tastes for all 8 Stardew Valley movies and write fitting screening reactions."
                )
        self.openDesignerRequested.emit(prompt)


__all__ = [
    "MoviesPage",
]
