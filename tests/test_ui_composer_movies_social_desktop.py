"""Headless Qt desktop tests for DialogueComposer, SocialCirclePage, MoviesPage, and letters nav icon.

Verifies under real ``apply_theme(app)`` at 636px, 758px, and 1068px:
- Zero clipped buttons (fit inside parent & >= sizeHint & >= text + icon width)
- Zero unescaped '&' mnemonics in button or tab labels
- Zero raw OS emojis in labels, buttons, placeholders, or tooltips
- Zero raw Stardew syntax leaks in human mode
- Active wheel guards on all combos/spinboxes inside scroll areas
- Lossless round-trips, anchor focusing, external refresh, and crisp 20x20 pixel envelope icon.
"""
from __future__ import annotations

from copy import deepcopy
import os
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTabBar,
    QWidget,
)

from meetcute.dialogue_composer import DialogueComposer
from meetcute.movies_page import MoviesPage
from meetcute.navigation_icons import navigation_icon
from meetcute.social_circle_page import AddSocialConnectionDialog, SocialCirclePage
from meetcute.theme import apply_theme
from meetcute_core.movies_festivals import (
    VANILLA_CONCESSIONS,
    VANILLA_MOVIES,
    compile_movie_patches,
    parse_movie_tastes,
)
from meetcute_core.projects import new_project
from meetcute_core.social_circle import (
    VANILLA_RELATIVE_PRESETS,
    compile_friends_and_family,
    parse_social_circle,
)

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000026FF\U00002700-\U000027BF\uFE0F]"
)
_RAW_STARDEW_SYNTAX_RE = re.compile(r"#\$[be]#|\$[hsula]\b|%item\b|\[letterbg|\[textcolor")


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    apply_theme(app, content_root=None)
    return app


def _make_portrait_sheet_with_blank_slot(frame_size: int = 32) -> QImage:
    """Create a 2x5 portrait sheet (10 frames): frames 0..8 painted, frame #9 completely transparent."""
    img = QImage(frame_size * 2, frame_size * 5, QImage.Format.Format_RGBA8888)
    img.fill(QColor(0, 0, 0, 0))
    colors = (
        QColor("#d9a16c"),
        QColor("#e3b57c"),
        QColor("#8aa5c4"),
        QColor("#c785b0"),
        QColor("#e57a7a"),
        QColor("#b84b4b"),
        QColor("#78b57c"),
        QColor("#d4b855"),
        QColor("#78a5b5"),
    )
    for idx, col in enumerate(colors):
        row, col_i = divmod(idx, 2)
        for y in range(row * frame_size + 4, (row + 1) * frame_size - 4):
            for x in range(col_i * frame_size + 4, (col_i + 1) * frame_size - 4):
                img.setPixelColor(x, y, col)
    return img


def _collect_visible_copy(root: QWidget) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for child in root.findChildren(QWidget):
        if isinstance(child, (QLabel, QAbstractButton)):
            txt = child.text()
            if txt:
                found.append((child.objectName() or type(child).__name__, txt))
        if isinstance(child, QLineEdit) and child.placeholderText():
            found.append((child.objectName() or "QLineEdit", child.placeholderText()))
        if isinstance(child, QPlainTextEdit) and child.placeholderText():
            found.append((child.objectName() or "QPlainTextEdit", child.placeholderText()))
        if isinstance(child, QListWidget):
            for row in range(child.count()):
                item = child.item(row)
                if item is not None and item.text():
                    found.append((f"QListWidget[{row}]", item.text()))
        tip = child.toolTip()
        if tip:
            found.append((f"{type(child).__name__}.tooltip", tip))
    return found


def _assert_clean_copy(tc: unittest.TestCase, root: QWidget, ctx: str, *, check_syntax: bool = True) -> None:
    for who, text in _collect_visible_copy(root):
        tc.assertIsNone(
            _EMOJI_RE.search(text),
            f"[{ctx}] Raw OS emoji found in {who}: {text!r}",
        )
        if check_syntax:
            tc.assertIsNone(
                _RAW_STARDEW_SYNTAX_RE.search(text),
                f"[{ctx}] Raw Stardew syntax leak in {who}: {text!r}",
            )


def _assert_no_clipped_buttons_or_unescaped_amp(tc: unittest.TestCase, root: QWidget, ctx: str) -> None:
    for tabbar in root.findChildren(QTabBar):
        for idx in range(tabbar.count()):
            raw = tabbar.tabText(idx)
            if "&" in raw:
                tc.assertEqual(
                    raw.replace("&&", ""),
                    raw.replace("&&", "").replace("&", ""),
                    f"[{ctx}] Unescaped '&' in tab {raw!r}",
                )

    for btn in root.findChildren(QAbstractButton):
        if not btn.isVisible() or isinstance(btn, (QCheckBox, QRadioButton)):
            continue
        if btn.width() <= 0 or btn.height() <= 0:
            continue
        parent = btn.parentWidget()
        if parent is not None and parent.width() > 0:
            tc.assertLessEqual(
                btn.geometry().right(),
                parent.rect().right() + 2,
                f"[{ctx}] Button {btn.text()!r} overflows parent right edge "
                f"({btn.geometry().right()} > {parent.rect().right()})",
            )
        raw_txt = btn.text()
        if "&" in raw_txt:
            tc.assertEqual(
                raw_txt.replace("&&", ""),
                raw_txt.replace("&&", "").replace("&", ""),
                f"[{ctx}] Unescaped '&' mnemonic in button {raw_txt!r}",
            )
        txt = raw_txt.replace("&&", "&")
        if txt:
            text_w = btn.fontMetrics().horizontalAdvance(txt)
            icon_w = (btn.iconSize().width() + 4) if not btn.icon().isNull() else 0
            chrome_pad = 6 if isinstance(btn, QPushButton) else 4
            tc.assertGreaterEqual(
                btn.width() + 2,
                text_w + icon_w + chrome_pad,
                f"[{ctx}] Button {txt!r} clipped: width={btn.width()} < needed={text_w + icon_w + chrome_pad}",
            )
            tc.assertGreaterEqual(
                btn.width() + 2,
                btn.sizeHint().width(),
                f"[{ctx}] Button {txt!r} narrower than sizeHint: width={btn.width()} < sizeHint={btn.sizeHint().width()}",
            )


def _assert_wheel_guards(tc: unittest.TestCase, root: QWidget, ctx: str) -> None:
    tested = False
    for scroll in root.findChildren(QScrollArea):
        for cls in (QComboBox, QSpinBox, QDoubleSpinBox):
            for ctrl in scroll.findChildren(cls):
                tc.assertEqual(
                    ctrl.focusPolicy(),
                    Qt.FocusPolicy.StrongFocus,
                    f"[{ctx}] Missing StrongFocus wheel guard on {type(ctrl).__name__} ({ctrl.accessibleName()})",
                )
                tc.assertTrue(
                    bool(ctrl.property("_wheelGuardInstalled")),
                    f"[{ctx}] Missing install_wheel_guard on {type(ctrl).__name__} ({ctrl.accessibleName()})",
                )
                if not tested and ctrl.isVisible() and not ctrl.hasFocus():
                    before = ctrl.currentIndex() if isinstance(ctrl, QComboBox) else ctrl.value()
                    ev = QWheelEvent(
                        QPointF(4, 4),
                        QPointF(4, 4),
                        QPoint(0, 0),
                        QPoint(0, 120),
                        Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase,
                        False,
                    )
                    QApplication.sendEvent(ctrl, ev)
                    after = ctrl.currentIndex() if isinstance(ctrl, QComboBox) else ctrl.value()
                    tc.assertEqual(before, after, f"[{ctx}] Unfocused {type(ctrl).__name__} mutated on wheel!")
                    tested = True


def _sample_project() -> dict:
    doc = new_project()
    char = doc["character"]
    char["name"] = "Maren"
    char["internal_name"] = "Maren"
    char["relationships"] = [
        {
            "id": "rel-wizard",
            "name": "Wizard",
            "relation": "Reluctant Arcane Mentor",
            "game_relation": "mentor",
            "export_to_game": True,
            "description": "They trade star charts on rainy Thursdays.",
            "story": {"kind": "villager", "target": "Wizard", "arc": "Lantern lessons"},
            "custom_meta": {"keep": 42},
        },
        {
            "id": "rel-caroline",
            "name": "Caroline",
            "relation": "Tea Companion",
            "game_relation": "",
            "export_to_game": True,
            "description": "",
        },
    ]
    char["movies"] = {
        "version": 1,
        "invite_dialogue": "A movie tonight, @? I will bring tea.$h",
        "spouse_invite_dialogue": "Save me the aisle seat, @!<$l",
        "reject_movie_dialogue": "That one sounds far too loud for tonight.$s",
        "reactions": [
            {
                "id": "reaction_fall_movie_0",
                "tag": "fall_movie_0",
                "response": "love",
                "whitelist": [],
                "special_responses": {
                    "before_movie": {"text": "I have been waiting all autumn for this!$h", "script": "", "response_point": ""},
                    "during_movie": {"text": "Watch the staircase shadow, @!$u", "script": "/emote $npc 20", "response_point": "mysterium_shadow"},
                    "after_movie": {"text": "That ending will stay with me all week.<$l", "script": "", "response_point": ""},
                },
            },
            {
                "id": "reaction_summer_movie_0",
                "tag": "summer_movie_0",
                "response": "reject",
                "whitelist": [],
                "special_responses": {"before_movie": None, "during_movie": None, "after_movie": None},
            },
            {
                "id": "genre_horror",
                "tag": "horror",
                "response": "love",
                "whitelist": [],
                "special_responses": {"before_movie": None, "during_movie": None, "after_movie": None},
            },
        ],
        "concessions": {
            "loved": ["Jasmine Tea", "Truffle Popcorn", "Gourmet"],
            "liked": ["Popcorn"],
            "disliked": ["Joja Cola", "Joja"],
        },
    }
    return doc


class NavigationLettersIconTests(unittest.TestCase):
    def test_letters_pixel_envelope_icon_crisp_all_modes_and_dpr(self) -> None:
        _app()
        icon = navigation_icon("letters")
        self.assertFalse(icon.isNull())
        for mode in (QIcon.Mode.Normal, QIcon.Mode.Active, QIcon.Mode.Selected, QIcon.Mode.Disabled):
            pix1 = icon.pixmap(QSize(20, 20), mode)
            pix2 = icon.pixmap(QSize(20, 20), 2.0, mode)
            self.assertFalse(pix1.isNull())
            self.assertFalse(pix2.isNull())
            self.assertEqual(pix1.width(), 20)
            self.assertEqual(pix1.height(), 20)
            img = pix1.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            opaque = sum(
                1
                for y in range(20)
                for x in range(20)
                if img.pixelColor(x, y).alpha() > 0
            )
            self.assertGreater(opaque, 40, f"Envelope icon in mode {mode} should draw a crisp envelope")
            # Outside envelope bounds (top-left corner) remains transparent
            self.assertEqual(img.pixelColor(0, 0).alpha(), 0)
            # Envelope outline corner at (2, 5) is opaque
            self.assertGreater(img.pixelColor(2, 5).alpha(), 200)

        # Wax seal at (9, 10) carries gold highlight and (10, 11) carries red seal in Normal mode
        normal_img = icon.pixmap(QSize(20, 20), QIcon.Mode.Normal).toImage()
        self.assertNotEqual(normal_img.pixelColor(9, 10), normal_img.pixelColor(10, 11))
        # Distinct from fallback/other icons
        self.assertNotEqual(
            normal_img.bits().tobytes(),
            navigation_icon("dialogue").pixmap(QSize(20, 20), QIcon.Mode.Normal).toImage().bits().tobytes(),
        )


class DialogueComposerDesktopTests(unittest.TestCase):
    def test_round_trip_portraits_next_talk_raw_mode_and_profiles(self) -> None:
        app = _app()
        sheet = _make_portrait_sheet_with_blank_slot()
        composer = DialogueComposer(
            profile="standard",
            compact=False,
            allow_next_talk=True,
            show_preview=True,
        )
        edited_events: list[str] = []
        composer.textEdited.connect(edited_events.append)
        try:
            composer.set_context(speaker_name="Maren", portraits=sheet, farmer_name="Robin")
            # Blank slot #9 hidden; frames 0..8 visible
            self.assertEqual(composer.expression_bar.visible_frame_indices(), list(range(9)))

            # Load canonical with @, <, gendered, #$b#, #$e#, per-box emotions (must NOT emit textEdited)
            raw_in = "Good morning, @!<$h#$b#Take care, ${sir^ma'am}$.$l#$e#See you later.$s"
            composer.set_canonical_text(raw_in)
            app.processEvents()
            self.assertEqual(edited_events, [])
            self.assertFalse(composer.is_raw_mode())
            human = composer.text_edit.toPlainText()
            self.assertIn("{Farmer}", human)
            self.assertIn("--- Next box ---", human)
            self.assertIn("--- Next talk ---", human)
            self.assertNotIn("$h", human)
            self.assertNotIn("#$b#", human)
            self.assertEqual(composer.canonical_text(), raw_in)
            self.assertEqual(composer.box_count(), 3)
            self.assertEqual(composer.preview.page_count(), 3)
            self.assertEqual(composer.preview.pages[0].portrait, 1)
            self.assertIn("\u2665", " ".join(composer.preview.pages[0].lines))
            self.assertEqual(composer.preview.pages[1].portrait, 4)
            self.assertIn("ma'am", " ".join(composer.preview.pages[1].lines))
            self.assertEqual(composer.preview.pages[2].portrait, 2)
            self.assertTrue(composer.preview.pages[2].new_conversation)

            # Toggle Show Stardew codes ON -> raw text visible, toggle OFF -> lossless human text
            composer.set_raw_mode(True)
            app.processEvents()
            self.assertTrue(composer.is_raw_mode())
            self.assertEqual(composer.text_edit.toPlainText(), raw_in)
            composer.set_raw_mode(False)
            app.processEvents()
            self.assertFalse(composer.is_raw_mode())
            self.assertEqual(composer.canonical_text(), raw_in)

            # Expression click updates canonical text and emits textEdited
            composer._on_expression_chosen("$a")
            app.processEvents()
            self.assertTrue(edited_events)
            self.assertTrue(composer.canonical_text().startswith("Good morning, @!<$a#$b#"))

            # Chip insertion works cleanly
            composer.set_canonical_text("Hello ")
            composer.text_edit.moveCursor(composer.text_edit.textCursor().MoveOperation.End)
            composer._insert_format_token("farmer")
            composer._insert_format_token("heart")
            composer._insert_format_token("next_talk")
            composer.text_edit.insertPlainText("Back again.")
            app.processEvents()
            self.assertEqual(composer.canonical_text(), "Hello @<#$e#Back again.")

            # Branching control tags ($q/$r) auto-lock safe raw mode without corruption
            q_line = "$q 991 null#Do you like rain?#$r 991 20 yes#Yes!#$r 991 -10 no#No."
            composer.set_canonical_text(q_line)
            app.processEvents()
            self.assertTrue(composer.is_raw_mode())
            self.assertFalse(composer.raw_control_banner.isHidden())
            self.assertEqual(composer.canonical_text(), q_line)

            # Profile guards: event, gift, and quest_reaction
            event_comp = DialogueComposer(profile="event", compact=True, show_preview=False)
            gift_comp = DialogueComposer(profile="gift", compact=True, show_preview=True)
            quest_comp = DialogueComposer(profile="quest_reaction", compact=True, show_preview=True)
            try:
                self.assertTrue(event_comp.preview.isHidden())
                event_comp.set_canonical_text('She said "hello" / wave')
                self.assertIsNotNone(event_comp.validation_error())
                event_comp.autofix_btn.click()
                app.processEvents()
                self.assertIsNone(event_comp.validation_error())
                self.assertIn("\u201chello\u201d", event_comp.canonical_text())

                gift_comp.set_canonical_text("For me/really?")
                self.assertIsNotNone(gift_comp.validation_error())
                gift_comp.autofix_btn.click()
                app.processEvents()
                self.assertIsNone(gift_comp.validation_error())
                self.assertEqual(gift_comp.canonical_text(), "For me really?")

                quest_comp.set_canonical_text("")
                self.assertIsNotNone(quest_comp.validation_error())
                quest_comp.set_canonical_text("Thanks, ${brother^sister}$! 1/2 done.")
                self.assertIsNotNone(quest_comp.validation_error())
                self.assertFalse(quest_comp.autofix_btn.isHidden())
                quest_comp.autofix_btn.click()
                app.processEvents()
                self.assertIsNone(quest_comp.validation_error())
                self.assertEqual(quest_comp.canonical_text(), "Thanks, ${brother^sister}$! 1 2 done.")
            finally:
                for comp in (event_comp, gift_comp, quest_comp):
                    comp.close()
                    comp.deleteLater()

            # Geometry audit under real apply_theme at 636px, 758px, and 1068px
            composer.set_canonical_text(raw_in)
            composer.show()
            for width in (636, 758, 1068):
                composer.resize(width, 420)
                app.processEvents()
                _assert_clean_copy(self, composer, f"DialogueComposer@{width}")
                _assert_no_clipped_buttons_or_unescaped_amp(self, composer, f"DialogueComposer@{width}")
        finally:
            composer.close()
            composer.deleteLater()
            app.processEvents()


class SocialCirclePageDesktopTests(unittest.TestCase):
    def test_social_circle_crud_grammar_lossless_story_and_responsive_layout(self) -> None:
        app = _app()
        doc = _sample_project()
        page = SocialCirclePage()
        changed_calls: list[bool] = []
        ctx_calls: list[bool] = []
        ai_prompts: list[str] = []
        page.changed.connect(lambda: changed_calls.append(True))
        page.contextChanged.connect(lambda: ctx_calls.append(True))
        page.openDesignerRequested.connect(ai_prompts.append)

        try:
            page.load_document(doc)
            app.processEvents()
            self.assertEqual(changed_calls, [])
            self.assertEqual(len(page.links()), 2)
            self.assertEqual(
                page.workspace_context_fragment(),
                {"social_circle_count": 2, "selected_social_npc": "Wizard"},
            )
            self.assertIn("my mentor", page.gossip_preview_label.text())

            # Typing "my rival" triggers live grammar hint & 1-click Fix normalizes to "rival"
            page.game_relation_edit.setText("my rival")
            app.processEvents()
            self.assertFalse(page.grammar_bar.isHidden())
            page.grammar_fix_btn.click()
            app.processEvents()
            self.assertEqual(page.game_relation_edit.text(), "rival")
            self.assertTrue(page.grammar_bar.isHidden())
            self.assertIn("my rival", page.gossip_preview_label.text())

            # Existing story dict & extra metadata stay 100% intact!
            self.assertEqual(
                doc["character"]["relationships"][0]["story"],
                {"kind": "villager", "target": "Wizard", "arc": "Lantern lessons"},
            )
            self.assertEqual(doc["character"]["relationships"][0]["custom_meta"], {"keep": 42})

            # Vanilla relative preset works cleanly
            sister_token = VANILLA_RELATIVE_PRESETS["sister"]
            idx = page.relative_preset_combo.findData(sister_token)
            self.assertGreater(idx, 0)
            page.relative_preset_combo.setCurrentIndex(idx)
            app.processEvents()
            self.assertEqual(page.links()[0].game_relation, sister_token)
            self.assertIn("my sister", page.gossip_preview_label.text())

            # Focus anchor switches cleanly to Caroline (Friend blank mode)
            self.assertTrue(page.focus_anchor("social:Caroline"))
            app.processEvents()
            self.assertEqual(page.selected_npc_name(), "Caroline")
            self.assertTrue(page.mode_friend_radio.isChecked())
            self.assertIn("Caroline loves", page.gossip_preview_label.text())

            # Toggle export_to_game checkbox and verify compile_friends_and_family reflects it
            page.export_checkbox.setChecked(False)
            app.processEvents()
            compiled = compile_friends_and_family(doc["character"])
            self.assertIn("Wizard", compiled)
            self.assertNotIn("Caroline", compiled)

            # Add custom NPC programmatically + test AddSocialConnectionDialog search & custom entry
            page.add_connection("Alder", relation="Field Partner", game_relation="colleague")
            app.processEvents()
            self.assertEqual(len(page.links()), 3)
            self.assertEqual(page.selected_npc_name(), "Alder")

            dlg = AddSocialConnectionDialog(existing_names={"Wizard", "Caroline", "Alder"})
            try:
                dlg.show()
                dlg.search_edit.setText("Ell")
                app.processEvents()
                self.assertEqual(dlg.villager_list.count(), 1)
                self.assertEqual(dlg.villager_list.item(0).text(), "Elliott")
                dlg.custom_edit.setText("Clara")
                app.processEvents()
                self.assertTrue(dlg.add_btn.isEnabled())
                self.assertEqual(dlg._resolve_candidate(), "Clara")
            finally:
                dlg.close()
                dlg.deleteLater()

            # Delete removes selected connection cleanly and syncs character dict
            page.delete_btn.click()
            app.processEvents()
            self.assertEqual(len(page.links()), 2)
            self.assertEqual(len(doc["character"]["relationships"]), 2)

            # Empty state renders cleanly across 636/758/1068px
            empty_doc = new_project()
            empty_doc["character"]["name"] = "Clara"
            empty_page = SocialCirclePage()
            try:
                empty_page.load_document(empty_doc)
                empty_page.show()
                for width in (636, 758, 1068):
                    empty_page.resize(width, 640)
                    app.processEvents()
                    _assert_clean_copy(self, empty_page, f"SocialCircleEmpty@{width}")
                    _assert_no_clipped_buttons_or_unescaped_amp(self, empty_page, f"SocialCircleEmpty@{width}")
            finally:
                empty_page.close()
                empty_page.deleteLater()

            # Ask AI emits non-empty prompt
            page.ask_ai_btn.click()
            self.assertEqual(len(ai_prompts), 1)
            self.assertIn("Maren", ai_prompts[0])

            # refresh_from_external_edit preserves selection & emits ZERO changed signals
            before_changed = len(changed_calls)
            ext_doc = deepcopy(doc)
            ext_doc["character"]["relationships"].append(
                {
                    "id": "rel-gus",
                    "name": "Gus",
                    "relation": "Saloon Regular",
                    "game_relation": "",
                    "export_to_game": True,
                    "description": "Shares soup recipes.",
                }
            )
            page.refresh_from_external_edit(ext_doc, receipt={"anchor": "social:Gus"})
            app.processEvents()
            self.assertEqual(len(changed_calls), before_changed)
            self.assertEqual(page.selected_npc_name(), "Gus")
            self.assertEqual(len(parse_social_circle(ext_doc["character"])), 3)

            # Responsive layout, zero clipping, wheel guards, clean copy at 636px, 758px, 1068px
            from PySide6.QtWidgets import QStyle, QStyleOptionComboBox

            page.focus_anchor("social:Wizard")
            page.game_relation_edit.setText("my mentor")
            page.notes_toggle_btn.setChecked(True)
            page.show()
            self.assertEqual(page.relative_preset_combo.itemText(0), "Vanilla preset...")
            for width in (600, 636, 758, 1068):
                page.resize(width, 760)
                app.processEvents()
                _assert_clean_copy(self, page, f"SocialCirclePage@{width}")
                _assert_no_clipped_buttons_or_unescaped_amp(self, page, f"SocialCirclePage@{width}")
                _assert_wheel_guards(self, page, f"SocialCirclePage@{width}")
                cb = page.relative_preset_combo
                opt = QStyleOptionComboBox()
                cb.initStyleOption(opt)
                edit_rect = cb.style().subControlRect(
                    QStyle.ComplexControl.CC_ComboBox,
                    opt,
                    QStyle.SubControl.SC_ComboBoxEditField,
                    cb,
                )
                self.assertGreaterEqual(
                    edit_rect.width(),
                    cb.fontMetrics().horizontalAdvance(cb.currentText()),
                    f"SocialCirclePage@{width}: relative_preset_combo clipped {cb.currentText()!r}",
                )
        finally:
            page.close()
            page.deleteLater()
            app.processEvents()


class MoviesPageDesktopTests(unittest.TestCase):
    def test_movies_tastes_concessions_invites_roundtrip_and_responsive_layout(self) -> None:
        app = _app()
        doc = _sample_project()
        page = MoviesPage()
        changed_calls: list[bool] = []
        ctx_calls: list[bool] = []
        ai_prompts: list[str] = []
        page.changed.connect(lambda: changed_calls.append(True))
        page.contextChanged.connect(lambda: ctx_calls.append(True))
        page.openDesignerRequested.connect(ai_prompts.append)

        try:
            page.load_document(doc)
            app.processEvents()
            self.assertEqual(changed_calls, [])
            self.assertEqual(len(page._movie_cards), len(VANILLA_MOVIES))
            self.assertEqual(len(page._snack_cards), len(VANILLA_CONCESSIONS))

            # Focus Mysterium and inspect Before/During/After + ResponsePoint + Emote
            self.assertTrue(page.focus_anchor("movie:fall_movie_0"))
            app.processEvents()
            self.assertEqual(page.workspace_context_fragment(), {"selected_movie_id": "fall_movie_0"})
            self.assertIn("waiting all autumn", page.screening_composer.text_edit.toPlainText())

            page._phase_buttons["during_movie"].click()
            app.processEvents()
            self.assertFalse(page.during_extras.isHidden())
            self.assertFalse(page.response_point_row.isHidden())
            self.assertEqual(page.response_point_combo.currentData(), "mysterium_shadow")
            self.assertIn("{Farmer}", page.screening_composer.text_edit.toPlainText())

            # Edit screening text (cursor stays intact mid-edit!) & change emote -> updates character["movies"] cleanly
            page.screening_composer.text_edit.setPlainText("Did you see that lantern flicker, {Farmer}?")
            cur = page.screening_composer.text_edit.textCursor()
            cur.setPosition(10)
            page.screening_composer.text_edit.setTextCursor(cur)
            page.screening_composer.text_edit.insertPlainText("ever ")
            app.processEvents()
            self.assertEqual(page.screening_composer.text_edit.textCursor().position(), 15)
            page.screening_composer.text_edit.setPlainText("Did you see that lantern flicker, {Farmer}?")
            page._emote_buttons[56].click()
            app.processEvents()
            parsed = parse_movie_tastes(doc["character"]["movies"])
            myst = next(r for r in parsed.reactions if r.tag == "fall_movie_0")
            self.assertEqual(myst.during_movie.text, "Did you see that lantern flicker, @?$u")
            self.assertEqual(myst.during_movie.script, "/emote $npc 56")
            self.assertEqual(myst.during_movie.response_point, "mysterium_shadow")

            # Click 1-click taste pill on The Zuzu City Express
            page._movie_cards["winter_movie_1"]._taste_buttons["love"].click()
            app.processEvents()
            parsed2 = parse_movie_tastes(doc["character"]["movies"])
            zuzu = next(r for r in parsed2.reactions if r.tag == "winter_movie_1")
            self.assertEqual(zuzu.response, "love")

            # Genre defaults toggle & cycle
            page.genre_toggle_btn.setChecked(True)
            page.fallback_toggle_btn.setChecked(True)
            app.processEvents()
            page._genre_buttons["classic"].click()
            app.processEvents()
            parsed3 = parse_movie_tastes(doc["character"]["movies"])
            self.assertTrue(any(r.tag == "classic" and r.response == "love" for r in parsed3.reactions))

            # Theater snacks tab: search, flavor tag cycle, and snack taste toggle (no bucket overlap)
            self.assertTrue(page.focus_anchor("movie:concessions"))
            app.processEvents()
            self.assertEqual(page.active_section(), "concessions")
            page._snack_cards["Cotton Candy"]._buttons["loved"].click()
            app.processEvents()
            self.assertIn("Cotton Candy", page.movie_tastes().concessions.loved)
            page._snack_cards["Cotton Candy"]._buttons["disliked"].click()
            app.processEvents()
            self.assertNotIn("Cotton Candy", page.movie_tastes().concessions.loved)
            self.assertIn("Cotton Candy", page.movie_tastes().concessions.disliked)

            page.snack_search_edit.setText("Jasmine")
            app.processEvents()
            visible_snacks = [name for name, card in page._snack_cards.items() if not card.isHidden()]
            self.assertEqual(visible_snacks, ["Jasmine Tea"])
            page.snack_search_edit.clear()
            app.processEvents()

            # Invitations tab: edit all 3 invitation lines and verify CP patch compilation!
            self.assertTrue(page.focus_anchor("movie:invites"))
            app.processEvents()
            self.assertEqual(page.active_section(), "invites")
            page.invite_composer.text_edit.setPlainText("Let us catch the evening matinee, {Farmer}!")
            app.processEvents()
            patches = compile_movie_patches(doc["character"]["movies"], "Maren")
            self.assertEqual(len(patches), 4)
            self.assertTrue(any(p["Target"] == "Data/MoviesReactions" for p in patches))
            self.assertTrue(any(p["Target"] == "Data/ConcessionTastes" for p in patches))
            self.assertTrue(any(p["Target"] == "Characters/Dialogue/Maren" for p in patches))
            self.assertTrue(any(p["Target"] == "Strings/Characters" for p in patches))

            # Ask AI emits contextual prompt
            page.ask_ai_btn.click()
            self.assertEqual(len(ai_prompts), 1)
            self.assertIn("Maren", ai_prompts[0])

            # refresh_from_external_edit preserves section & emits ZERO changed signals
            before_changed = len(changed_calls)
            ext_doc = deepcopy(doc)
            ext_doc["character"]["movies"]["invite_dialogue"] = "Meet me by the ticket booth, @!$h"
            page.refresh_from_external_edit(ext_doc, receipt={"anchor": "movie:invites"})
            app.processEvents()
            self.assertEqual(len(changed_calls), before_changed)
            self.assertEqual(page.active_section(), "invites")
            self.assertIn("ticket booth", page.invite_composer.text_edit.toPlainText())

            # Responsive geometry, zero clipping, wheel guards, clean copy at 636px, 758px, 1068px across ALL 3 sections!
            page.show()
            for section_anchor, tag in (
                ("movie:fall_movie_0", "MovieTastes"),
                ("movie:concessions", "TheaterSnacks"),
                ("movie:invites", "Invitations"),
            ):
                page.focus_anchor(section_anchor)
                if section_anchor == "movie:fall_movie_0":
                    page._phase_buttons["during_movie"].click()
                for width in (636, 758, 1068):
                    page.resize(width, 820)
                    app.processEvents()
                    if section_anchor == "movie:fall_movie_0":
                        expected_cols = 4 if width >= 980 else 2
                        self.assertEqual(page._movie_cols, expected_cols)
                    _assert_clean_copy(self, page, f"{tag}@{width}")
                    _assert_no_clipped_buttons_or_unescaped_amp(self, page, f"{tag}@{width}")
                    _assert_wheel_guards(self, page, f"{tag}@{width}")
        finally:
            page.close()
            page.deleteLater()
            app.processEvents()

    def test_compound_movie_emote_scripts_recognized_and_preserve_trailing_commands(self) -> None:
        app = _app()
        doc = _sample_project()
        doc["character"]["movies"]["reactions"][0]["special_responses"]["during_movie"]["script"] = (
            "/emote $npc 32/pause 500"
        )
        page = MoviesPage()
        try:
            page.load_document(doc)
            self.assertTrue(page.focus_anchor("movie:fall_movie_0"))
            page._phase_buttons["during_movie"].click()
            app.processEvents()

            # Happy (32) pill is active; None pill is not active
            self.assertIn("font-weight: 700", page._emote_buttons[32].styleSheet())
            self.assertNotIn("font-weight: 700", page._emote_buttons[None].styleSheet())

            # Changing emote to Heart (20) preserves trailing /pause 500
            page._emote_buttons[20].click()
            app.processEvents()
            parsed = parse_movie_tastes(doc["character"]["movies"])
            myst = next(r for r in parsed.reactions if r.tag == "fall_movie_0")
            self.assertEqual(myst.during_movie.script, "/emote $npc 20/pause 500")
            self.assertIn("font-weight: 700", page._emote_buttons[20].styleSheet())

            # Clearing emote to None removes only the emote command and preserves /pause 500
            page._emote_buttons[None].click()
            app.processEvents()
            parsed = parse_movie_tastes(doc["character"]["movies"])
            myst = next(r for r in parsed.reactions if r.tag == "fall_movie_0")
            self.assertEqual(myst.during_movie.script, "/pause 500")
            self.assertIn("font-weight: 700", page._emote_buttons[None].styleSheet())

            # Picking Music (56) on a non-emote script prepends /emote while keeping /pause 500
            page._emote_buttons[56].click()
            app.processEvents()
            parsed = parse_movie_tastes(doc["character"]["movies"])
            myst = next(r for r in parsed.reactions if r.tag == "fall_movie_0")
            self.assertEqual(myst.during_movie.script, "/emote $npc 56/pause 500")

            # Compound script with leading pause + custom actor preserves surrounding commands and actor
            doc2 = deepcopy(doc)
            doc2["character"]["movies"]["reactions"][0]["special_responses"]["during_movie"]["script"] = (
                "/pause 300/emote Maren 16/pause 500"
            )
            page.refresh_from_external_edit(doc2)
            app.processEvents()
            self.assertIn("font-weight: 700", page._emote_buttons[16].styleSheet())
            page._emote_buttons[12].click()
            app.processEvents()
            parsed2 = parse_movie_tastes(doc2["character"]["movies"])
            myst2 = next(r for r in parsed2.reactions if r.tag == "fall_movie_0")
            self.assertEqual(myst2.during_movie.script, "/pause 300/emote Maren 12/pause 500")
            page._emote_buttons[None].click()
            app.processEvents()
            parsed3 = parse_movie_tastes(doc2["character"]["movies"])
            myst3 = next(r for r in parsed3.reactions if r.tag == "fall_movie_0")
            self.assertEqual(myst3.during_movie.script, "/pause 300/pause 500")
        finally:
            page.close()
            page.deleteLater()
            app.processEvents()

    def test_movies_page_caches_catalog_updates_cards_in_place_and_skips_redundant_stylesheets(self) -> None:
        from dataclasses import replace
        from pathlib import Path
        from unittest.mock import patch
        import meetcute.movies_page as movies_mod
        from meetcute_core.movies_festivals import BUNDLED_MOVIE_CATALOG

        app = _app()
        doc = _sample_project()
        doc["character"]["name"] = "Mira"
        page = MoviesPage()
        try:
            MoviesPage.clear_catalog_cache()
            initial_movie_cards = dict(page._movie_cards)
            initial_snack_cards = dict(page._snack_cards)

            # Build an updated catalog with matching movie IDs & concession names (like live Stardew)
            updated_movies = (
                replace(BUNDLED_MOVIE_CATALOG.movies[0], title="The Brave Little Sapling (Live)"),
                *BUNDLED_MOVIE_CATALOG.movies[1:],
            )
            updated_concessions = (
                replace(BUNDLED_MOVIE_CATALOG.concessions[0], price=777),
                *BUNDLED_MOVIE_CATALOG.concessions[1:],
            )
            live_catalog = replace(
                BUNDLED_MOVIE_CATALOG,
                movies=updated_movies,
                concessions=updated_concessions,
                source="live",
            )

            with patch.object(movies_mod, "load_movie_catalog", return_value=live_catalog) as spy_cat:
                page.load_document(doc, game_root=Path("/tmp/fake-stardew-root"))
                app.processEvents()
                self.assertEqual(spy_cat.call_count, 1)

            # Same 32 card instances updated in-place (zero widget teardown/recreation!)
            self.assertEqual(
                {k: id(v) for k, v in page._movie_cards.items()},
                {k: id(v) for k, v in initial_movie_cards.items()},
            )
            self.assertEqual(
                {k: id(v) for k, v in page._snack_cards.items()},
                {k: id(v) for k, v in initial_snack_cards.items()},
            )
            self.assertEqual(
                page._movie_cards[BUNDLED_MOVIE_CATALOG.movies[0].id].title_lbl.text(),
                "The Brave Little Sapling (Live)",
            )
            self.assertEqual(
                page._snack_cards[BUNDLED_MOVIE_CATALOG.concessions[0].name].price_lbl.text(),
                "777g",
            )

            # Reloading the same unchanged document skips redundant card setStyleSheet calls
            sample_movie_card = page._movie_cards[BUNDLED_MOVIE_CATALOG.movies[0].id]
            sample_snack_card = page._snack_cards[BUNDLED_MOVIE_CATALOG.concessions[0].name]
            with (
                patch.object(sample_movie_card, "setStyleSheet", wraps=sample_movie_card.setStyleSheet) as spy_mc_css,
                patch.object(sample_snack_card, "setStyleSheet", wraps=sample_snack_card.setStyleSheet) as spy_sc_css,
                patch.object(movies_mod, "load_movie_catalog", return_value=live_catalog),
            ):
                page.load_document(doc, game_root=Path("/tmp/fake-stardew-root"))
                app.processEvents()
                self.assertEqual(spy_mc_css.call_count, 0)
                self.assertEqual(spy_sc_css.call_count, 0)

            # Class-level cache deduplicates repeated real load_movie_catalog calls for same game_root
            MoviesPage.clear_catalog_cache()
            fake_root = Path("/tmp/nonexistent-stardew-cache-check")
            call_counter = 0
            orig_loader = movies_mod._DEFAULT_LOAD_MOVIE_CATALOG

            def _counting_loader(root):
                nonlocal call_counter
                call_counter += 1
                return orig_loader(root)

            with (
                patch.object(movies_mod, "load_movie_catalog", _counting_loader),
                patch.object(movies_mod, "_DEFAULT_LOAD_MOVIE_CATALOG", _counting_loader),
            ):
                page.load_document(doc, game_root=fake_root, defer_catalog=True)
                self.assertEqual(call_counter, 0)
                self.assertTrue(page.ensure_catalog_loaded())
                self.assertEqual(call_counter, 1)
                page.load_document(doc, game_root=fake_root, defer_catalog=False)
                self.assertEqual(call_counter, 1)
        finally:
            MoviesPage.clear_catalog_cache()
            page.close()
            page.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
