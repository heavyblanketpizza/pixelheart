"""Headless Qt desktop tests for LettersQuestsPage and CustomItemsPage.

Verifies under real ``apply_theme(app, content_root=None)`` at 636px, 758px,
and 1068px:
- Zero clipped buttons, zero unescaped '&' mnemonics, zero raw OS emojis,
  active wheel guards on all scrolled combos/spinboxes, and strictly one
  visible primary green CTA per view.
- Live painted Stardew parchment letter preview (all 5 [letterbg 0..4] styles,
  all 10 valid 1.6 [textcolor] ink colors, attachment seal cards) and live
  painted Stardew Journal quest card preview produce crisp non-empty pixmaps.
- Full Mailbox Letter + Story Quest authoring, trigger/attachment wiring,
  human-prose codec round-trips (no raw ^/[letterbg]/[#]/%item leaks, no broken
  'Fishing' quest type, mandatory ItemDelivery completion reaction & '/' guard).
- Full Signature 16x16 Custom Items & Recipes Studio: real PixelPainterDialog
  16x16 paint + art_brief + save round-trip, staged pending bytes +
  flush_pending_assets, PNG import, set_artwork_enabled(False) hiding AI button,
  1-click gift taste sync, collapsible buffs, and default mail-unlocked recipes.
- Full Studio bridge APIs: workspace_context, workspace_context_fragment,
  active_subtab/set_active_subtab, focus_anchor (mail/quest/item), and
  refresh_from_external_edit.
"""
from __future__ import annotations

import io
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTabBar,
    QWidget,
)

from meetcute.custom_items_page import (
    CustomItemsPage,
    ItemSpritePreviewWidget,
)
from meetcute.letters_quests_page import (
    LettersQuestsPage,
    MAIL_BACKGROUND_CHOICES,
    MAIL_TEXT_COLOR_CHOICES,
    MailLetterPreview,
    QUEST_TYPE_CHOICES,
    QuestCardPreview,
)
from meetcute.theme import apply_theme
from meetcute_core.custom_items import (
    CustomItem,
    CustomRecipe,
    parse_custom_items,
    parse_custom_recipes,
    serialize_custom_items,
    serialize_custom_recipes,
    validate_custom_items_and_recipes,
)
from meetcute_core.mail_quests import (
    MailAttachment,
    MailLetter,
    MailTrigger,
    StoryQuest,
    parse_mail_letters,
    parse_story_quests,
    serialize_mail_letters,
    serialize_story_quests,
    validate_mail_and_quests,
)
from meetcute_core.projects import new_project

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000026FF\U00002700-\U000027BF\uFE0F]"
)
_VIEWPORT_WIDTHS = (636, 758, 1068)


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    apply_theme(app, content_root=None)
    return app


def _make_16x16_png_bytes(rgba: tuple[int, int, int, int] = (72, 168, 112, 255)) -> bytes:
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    for y in range(2, 14):
        for x in range(2, 14):
            img.putpixel((x, y), rgba)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _pixmap_signature(pixmap) -> tuple[int, set[int]]:
    """Return (non-transparent pixel count, distinct RGB colors) for a grabbed widget pixmap."""
    qimg = pixmap.toImage()
    colors: set[int] = set()
    opaque = 0
    step_x = max(1, qimg.width() // 24)
    step_y = max(1, qimg.height() // 24)
    for y in range(0, qimg.height(), step_y):
        for x in range(0, qimg.width(), step_x):
            px = qimg.pixelColor(x, y)
            if px.alpha() > 0:
                opaque += 1
                colors.add((px.red() << 16) | (px.green() << 8) | px.blue())
    return opaque, colors


def _sample_document(project_root: Path | None = None) -> dict:
    doc = new_project()
    char = doc["character"]
    char["name"] = "Maren"
    char["internal_name"] = "Maren"
    char["events"] = [
        {"id": "ev-pier-2h", "name": "Lanterns on the Pier", "hearts": 2, "status": "ready"},
        {"id": "ev-bridge-4h", "name": "Tea by the Bridge", "hearts": 4, "status": "ready"},
    ]

    tea_rel = "custom_items/silverleaf_tea.png"
    if project_root is not None:
        target = project_root / tea_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_make_16x16_png_bytes((92, 166, 128, 255)))

    items = [
        CustomItem(
            id="item-tea",
            slug="silverleaf_tea",
            display_name="Silverleaf Tea",
            description="Steeped in cool spring water with dried pine needles.",
            category=-7,
            item_type="Cooking",
            price=240,
            edibility=30,
            is_drink=True,
            sprite_ref=tea_rel if project_root is not None else None,
            placeholder=project_root is None,
            placeholder_description="A ceramic teacup with pale silver-green steam wisps",
            gift_taste="love",
        ),
        CustomItem(
            id="item-compass",
            slug="brass_compass",
            display_name="Brass Star Compass",
            description="A pocket brass compass etched with mountain constellations.",
            category=0,
            item_type="Basic",
            price=450,
            edibility=-300,
            placeholder=True,
            placeholder_description="Antique golden-brass pocket compass with a tiny blue crystal",
            gift_taste="like",
        ),
    ]
    recipes = [
        CustomRecipe(
            id="rec-tea",
            item_id="item-tea",
            recipe_kind="cooking",
            display_name="Silverleaf Tea",
            ingredients=(("245", 1), ("815", 1)),
            yield_count=1,
            unlock_mode="mail",
            unlock_hearts=3,
        ),
        CustomRecipe(
            id="rec-compass",
            item_id="item-compass",
            recipe_kind="crafting",
            display_name="Brass Star Compass",
            ingredients=(("338", 1), ("335", 2)),
            yield_count=1,
            unlock_mode="mail",
            unlock_hearts=5,
            station="Home",
        ),
    ]
    quests = [
        StoryQuest(
            id="quest-compass",
            slug="polishing_compass",
            quest_type="ItemDelivery",
            title="Polishing the Compass",
            description="Maren's brass star compass lost its sighting crystal. Bring Refined Quartz.",
            objective="Bring 1 Refined Quartz to Maren.",
            target_npc="$npc",
            target_item_id="338",
            count=1,
            reaction_text="Thank you, @! Now the needle catches starlight again.$h",
            money_reward=650,
            can_be_cancelled=True,
            start_mode="mail",
            trigger_hearts=3,
        ),
        StoryQuest(
            id="quest-visit",
            slug="meet_at_pier",
            quest_type="Location",
            title="Walk to the Beach Pier",
            description="Maren left a chalk marker by the old pier boards.",
            objective="Visit the Beach.",
            target_location="Beach",
            money_reward=200,
            can_be_cancelled=True,
            start_mode="trigger",
            trigger_hearts=4,
        ),
    ]
    letters = [
        MailLetter(
            id="mail-tea",
            slug="silverleaf_tea_letter",
            title="Steeping Silverleaf Tea",
            body="Dear @,^^Since you enjoyed our afternoon walk, here is my tea recipe.^^-- Maren",
            background=1,
            text_color="white",
            attachment=MailAttachment(kind="cooking_recipe", recipe_name="Silverleaf Tea"),
            trigger=MailTrigger(kind="hearts", hearts=3, send_same_day=False),
        ),
        MailLetter(
            id="mail-quest",
            slug="compass_favor",
            title="A Quick Favor",
            body="Hello @,^^Could you help me replace a compass crystal?^^-- Maren",
            background=0,
            text_color="black",
            attachment=MailAttachment(kind="quest", quest_id="quest-compass"),
            trigger=MailTrigger(kind="event", event_id="ev-pier-2h", send_same_day=True),
        ),
    ]

    char["custom_items"] = serialize_custom_items(items)
    char["custom_recipes"] = serialize_custom_recipes(recipes)
    char["quests"] = serialize_story_quests(quests)
    char["mail"] = serialize_mail_letters(letters)
    return doc


def _assert_clean_copy(tc: unittest.TestCase, root: QWidget, ctx: str) -> None:
    for child in root.findChildren(QWidget):
        if isinstance(child, (QLabel, QAbstractButton)):
            txt = child.text()
            if txt:
                tc.assertIsNone(_EMOJI_RE.search(txt), f"[{ctx}] Raw OS emoji in {type(child).__name__}: {txt!r}")
        if isinstance(child, QLineEdit) and child.placeholderText():
            tc.assertIsNone(_EMOJI_RE.search(child.placeholderText()), f"[{ctx}] Emoji in placeholder: {child.placeholderText()!r}")
        if isinstance(child, QPlainTextEdit) and child.placeholderText():
            tc.assertIsNone(_EMOJI_RE.search(child.placeholderText()), f"[{ctx}] Emoji in placeholder: {child.placeholderText()!r}")
        if child.toolTip():
            tc.assertIsNone(_EMOJI_RE.search(child.toolTip()), f"[{ctx}] Emoji in tooltip: {child.toolTip()!r}")
    for bar in root.findChildren(QTabBar):
        for i in range(bar.count()):
            txt = bar.tabText(i)
            tc.assertIsNone(_EMOJI_RE.search(txt), f"[{ctx}] Raw OS emoji in tab {i}: {txt!r}")
            if "&" in txt:
                tc.assertEqual(txt.replace("&&", ""), txt.replace("&&", "").replace("&", ""), f"[{ctx}] Unescaped '&' in tab: {txt!r}")


def _assert_geometry_and_cta(tc: unittest.TestCase, root: QWidget, ctx: str) -> None:
    primary_visible: list[str] = []
    for btn in root.findChildren(QAbstractButton):
        if not btn.isVisible():
            continue
        raw_txt = btn.text()
        if "&" in raw_txt:
            tc.assertEqual(
                raw_txt.replace("&&", ""),
                raw_txt.replace("&&", "").replace("&", ""),
                f"[{ctx}] Unescaped '&' mnemonic in button/check {raw_txt!r}",
            )
        if btn.objectName() == "primary":
            primary_visible.append(raw_txt)
        if isinstance(btn, (QCheckBox, QRadioButton)):
            continue
        if btn.width() <= 0 or btn.height() <= 0:
            continue
        parent = btn.parentWidget()
        if parent is not None and parent.width() > 0:
            tc.assertLessEqual(
                btn.geometry().right(),
                parent.rect().right() + 2,
                f"[{ctx}] Button {raw_txt!r} overflows parent ({btn.geometry().right()} > {parent.rect().right()})",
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
    tc.assertLessEqual(
        len(primary_visible),
        1,
        f"[{ctx}] Multiple visible primary green CTAs found: {primary_visible}",
    )
    for scroll in root.findChildren(QScrollArea):
        if not scroll.isVisible():
            continue
        inner = scroll.widget()
        vp = scroll.viewport()
        if inner is not None and vp is not None and vp.width() > 0:
            tc.assertLessEqual(
                inner.width(),
                vp.width() + 2,
                f"[{ctx}] Scroll content overflows viewport horizontally ({inner.width()} > {vp.width()})",
            )


def _assert_wheel_guards(tc: unittest.TestCase, root: QWidget, ctx: str) -> None:
    tested = False
    for scroll in root.findChildren(QScrollArea):
        for cls in (QComboBox, QSpinBox, QDoubleSpinBox):
            for ctrl in scroll.findChildren(cls):
                tc.assertEqual(
                    ctrl.focusPolicy(),
                    Qt.FocusPolicy.StrongFocus,
                    f"[{ctx}] Missing StrongFocus on {type(ctrl).__name__} ({ctrl.accessibleName()})",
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


class TestLettersQuestsPageDesktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _app()

    def test_responsive_layout_zero_clips_single_cta_and_wheel_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            doc = _sample_document(root_dir)
            page = LettersQuestsPage()
            page.load_document(doc, project_file=root_dir / "character.json")
            page.show()
            try:
                for width in _VIEWPORT_WIDTHS:
                    page.resize(width, 760)
                    for tab_name in ("mail", "quests"):
                        page.set_active_subtab(tab_name)
                        self.app.processEvents()
                        ctx = f"LettersQuestsPage/{tab_name}@{width}px"
                        _assert_clean_copy(self, page, ctx)
                        _assert_geometry_and_cta(self, page, ctx)
                        _assert_wheel_guards(self, page, ctx)
                    # Wide desk places preview side-by-side; narrow/medium stacks cleanly inside scroll.
                    if width >= 1000:
                        self.assertFalse(page._mail_preview_in_scroll)
                        self.assertFalse(page._quest_preview_in_scroll)
                    else:
                        self.assertTrue(page._mail_preview_in_scroll)
                        self.assertTrue(page._quest_preview_in_scroll)
            finally:
                page.close()
                page.deleteLater()

    def test_live_parchment_preview_all_5_backgrounds_10_inks_and_attachments(self) -> None:
        preview = MailLetterPreview()
        preview.resize(360, 290)
        preview.show()
        try:
            bg_palettes: list[set[int]] = []
            for bg_id, _bg_name in MAIL_BACKGROUND_CHOICES:
                letter = MailLetter(
                    id=f"m-{bg_id}",
                    slug=f"bg_{bg_id}",
                    title=f"Style {bg_id}",
                    body="Dear @,^^Here is a warm note from Maren.",
                    background=bg_id,
                    text_color="white" if bg_id in (1, 2, 3) else "black",
                    attachment=MailAttachment(kind="money", money=500),
                )
                preview.set_letter(
                    letter,
                    npc_name="Maren",
                    farmer_name="Alder",
                    attachment_badge_title="Enclosed Gold",
                    attachment_summary="500g",
                )
                self.app.processEvents()
                pix = preview.grab()
                self.assertFalse(pix.isNull())
                opaque, colors = _pixmap_signature(pix)
                self.assertGreater(opaque, 100)
                self.assertGreaterEqual(len(colors), 4)
                bg_palettes.append(colors)
            # Every parchment style produces distinct colors.
            for i in range(len(bg_palettes)):
                for j in range(i + 1, len(bg_palettes)):
                    self.assertNotEqual(bg_palettes[i], bg_palettes[j], f"Backgrounds {i} and {j} rendered identically!")

            # Verify all 10 Stardew 1.6 ink colors render cleanly without error.
            self.assertEqual(len(MAIL_TEXT_COLOR_CHOICES), 10)
            for color_key, _label, _hex in MAIL_TEXT_COLOR_CHOICES:
                letter = MailLetter(
                    id=f"ink-{color_key}",
                    slug=f"ink_{color_key}",
                    title="Ink Test",
                    body="Hello @, testing ink rendering.",
                    background=0,
                    text_color=color_key,
                )
                preview.set_letter(letter, npc_name="Maren")
                self.app.processEvents()
                pix = preview.grab()
                opaque, _ = _pixmap_signature(pix)
                self.assertGreater(opaque, 100)
        finally:
            preview.close()
            preview.deleteLater()

    def test_mail_letter_preview_elides_overflow_with_attachment_clearance(self) -> None:
        from PySide6.QtGui import QColor

        preview = MailLetterPreview()
        long_body = (
            "Dear @,^^"
            "Word reached me via Caroline that you have been boiling green tea leaves at a rolling roar. "
            "A crime against agriculture and civilization alike.^^"
            "Since you survived our first afternoon in Dawnspire without tracking mud across the rug, "
            "I am enclosing my own silverleaf blend. Steep three minutes just below a boil, "
            "never a second longer, and tell me how it tastes next time you pass the ridge.^^"
            "Line nine should stay cleanly elided instead of colliding with the recipe card.^^-- Maren"
        )
        letter = MailLetter(
            id="mail-long",
            slug="proper_water_temp",
            title="Proper Water Temperature",
            body=long_body,
            background=1,
            text_color="white",
            attachment=MailAttachment(kind="cooking_recipe", recipe_name="Silverleaf Frost Tea"),
        )
        preview.set_letter(
            letter,
            npc_name="Maren",
            farmer_name="Alder",
            attachment_badge_title="Cooking Recipe",
            attachment_summary="Silverleaf Frost Tea",
        )
        preview.show()
        try:
            for size in ((360, 290), (260, 220)):
                preview.resize(*size)
                self.app.processEvents()
                lines, truncated, body_rect, card_rect = preview.body_layout_metrics()
                self.assertTrue(truncated, f"Long letter should truncate cleanly at {size}")
                self.assertTrue(lines)
                self.assertTrue(lines[-1].endswith("\u2026"), f"Last visible line must end with ellipsis: {lines[-1]!r}")
                self.assertIsNotNone(card_rect)
                gap_px = card_rect.top() - body_rect.bottom() - 1
                self.assertGreaterEqual(gap_px, 8, f"Expected >= 8px clearance above attachment card, got {gap_px}px")

                # Verify real rendered pixels in the 8px clearance gap contain ZERO white ink pixels.
                img = preview.grab().toImage()
                paper = QColor("#284166")
                gap_top = max(0, card_rect.top() - 8)
                gap_bottom = card_rect.top() - 1
                ink_leaks = 0
                for y in range(gap_top, gap_bottom + 1):
                    for x in range(body_rect.left(), body_rect.right() + 1):
                        px = img.pixelColor(x, y)
                        if (
                            abs(px.red() - paper.red()) > 20
                            or abs(px.green() - paper.green()) > 20
                            or abs(px.blue() - paper.blue()) > 20
                        ):
                            ink_leaks += 1
                self.assertEqual(ink_leaks, 0, f"Found {ink_leaks} non-paper pixels in clearance gap at {size}")

            # Short letter fits cleanly without spurious ellipsis.
            short_letter = MailLetter(
                id="mail-short",
                slug="short_note",
                title="Quick Note",
                body="Dear @,^^See you at the bridge.^^-- Maren",
                background=0,
                text_color="black",
                attachment=MailAttachment(kind="money", money=100),
            )
            preview.resize(360, 290)
            preview.set_letter(
                short_letter,
                npc_name="Maren",
                farmer_name="Alder",
                attachment_badge_title="Enclosed Gold",
                attachment_summary="100g",
            )
            self.app.processEvents()
            short_lines, short_truncated, _, _ = preview.body_layout_metrics()
            self.assertFalse(short_truncated)
            self.assertFalse(any(line.endswith("\u2026") for line in short_lines))
        finally:
            preview.close()
            preview.deleteLater()

    def test_live_journal_card_preview_renders_non_empty_pixmap(self) -> None:
        preview = QuestCardPreview()
        preview.resize(360, 280)
        preview.show()
        try:
            quest = StoryQuest(
                id="q1",
                slug="polishing_compass",
                quest_type="ItemDelivery",
                title="Polishing the Compass",
                description="Maren's compass needs a new sighting crystal.",
                objective="Bring 1 Refined Quartz to Maren.",
                reaction_text="Thank you, @! It shines like new.",
                money_reward=650,
            )
            preview.set_quest(quest, npc_name="Maren", start_caption="Via: A Quick Favor")
            self.app.processEvents()
            pix = preview.grab()
            self.assertFalse(pix.isNull())
            opaque, colors = _pixmap_signature(pix)
            self.assertGreater(opaque, 100)
            self.assertGreaterEqual(len(colors), 5)
        finally:
            preview.close()
            preview.deleteLater()

    def test_mail_codec_triggers_attachments_contrast_and_raw_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            doc = _sample_document(root_dir)
            page = LettersQuestsPage()
            changed_hits = 0
            page.changed.connect(lambda: (None))
            changed_events: list[int] = []
            page.changed.connect(lambda: changed_events.append(1))
            page.load_document(doc, project_file=root_dir / "character.json")
            self.assertEqual(len(changed_events), 0, "load_document must not emit changed")

            # Human prose has ZERO raw '^', '[letterbg]', '[#]', or '%item'
            body_txt = page.mail_body_edit.toPlainText()
            self.assertIn("{Farmer}", body_txt)
            self.assertNotIn("^", body_txt)
            self.assertNotIn("[letterbg", body_txt)
            self.assertNotIn("[#]", body_txt)
            self.assertNotIn("%item", body_txt)

            # Event trigger dropdown lists real authored events
            event_ids = [page.mail_event_combo.itemData(i) for i in range(page.mail_event_combo.count())]
            self.assertIn("ev-pier-2h", event_ids)
            self.assertIn("ev-bridge-4h", event_ids)

            # Low-contrast warning appears for black ink on Sky/winter blue, and Switch ink fixes it
            page.mail_bg_combo.setCurrentIndex(page.mail_bg_combo.findData(1))
            page.mail_color_combo.setCurrentIndex(page.mail_color_combo.findData("black"))
            self.assertTrue(page.mail_contrast_bar.isVisibleTo(page))
            page.mail_contrast_fix_btn.click()
            self.assertEqual(page.mail_color_combo.currentData(), "white")

            # Raw tag guard detects forbidden tags and Clean tags strips them
            page.mail_body_edit.setPlainText("Dear {Farmer},\n\n%item money 50 %% [#]Bad")
            self.assertTrue(page.mail_raw_guard_bar.isVisibleTo(page))
            page.mail_raw_fix_btn.click()
            self.assertNotIn("%item", page.mail_body_edit.toPlainText())
            self.assertNotIn("[#]", page.mail_body_edit.toPlainText())

            # Insert chips work and encode cleanly back to Stardew syntax
            page.mail_body_edit.setPlainText("Hi ")
            page.mail_chip_farmer.click()
            page.mail_chip_heart.click()
            page.mail_same_day_check.setChecked(True)
            letters = parse_mail_letters(doc["character"]["mail"])
            self.assertIn("@", letters[0].body)
            self.assertIn("<", letters[0].body)
            self.assertTrue(letters[0].trigger.send_same_day)

            # Attachment switching to Item gift with custom signature item
            page.mail_att_kind_combo.setCurrentIndex(page.mail_att_kind_combo.findData("item"))
            page.mail_att_item_picker.set_value("custom:silverleaf_tea")
            page.mail_att_count_spin.setValue(2)
            letters = parse_mail_letters(doc["character"]["mail"])
            self.assertEqual(letters[0].attachment.kind, "item")
            self.assertEqual(letters[0].attachment.item_id, "custom:silverleaf_tea")
            self.assertEqual(letters[0].attachment.count, 2)

            # Duplicate and create new letter
            created = page.add_new_letter()
            self.assertEqual(len(parse_mail_letters(doc["character"]["mail"])), 3)
            self.assertEqual(page.selected_mail().id, created.id)
            issues = validate_mail_and_quests(
                parse_mail_letters(doc["character"]["mail"]),
                parse_story_quests(doc["character"]["quests"]),
                custom_items=parse_custom_items(doc["character"]["custom_items"]),
                custom_recipes=parse_custom_recipes(doc["character"]["custom_recipes"]),
                events=doc["character"]["events"],
            )
            errors = [i for i in issues if i["level"] == "error"]
            self.assertEqual(errors, [], f"Unexpected mail/quest validation errors: {errors}")
            self.assertGreater(len(changed_events), 0)
            self.assertEqual(changed_hits, 0)
            page.deleteLater()

    def test_quests_no_fishing_mandatory_reaction_slash_guard_and_starting_letter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            doc = _sample_document(root_dir)
            page = LettersQuestsPage()
            page.load_document(doc, project_file=root_dir / "character.json")
            page.set_active_subtab("quests")

            # Verify valid 1.6 quest types ONLY (NEVER broken 'Fishing'!)
            quest_types = [page.quest_type_combo.itemData(i) for i in range(page.quest_type_combo.count())]
            self.assertNotIn("Fishing", quest_types)
            self.assertEqual(len(quest_types), len(QUEST_TYPE_CHOICES))
            for expected in ("ItemDelivery", "Location", "Basic", "Social", "ItemHarvest", "Crafting", "Monster", "Building"):
                self.assertIn(expected, quest_types)

            # Custom signature items appear in Quest item picker alongside vanilla items
            item_values = [page.quest_item_picker.combo.itemData(i) for i in range(page.quest_item_picker.combo.count())]
            self.assertIn("custom:silverleaf_tea", item_values)
            self.assertIn("338", item_values)

            # ItemDelivery reaction card visible, human-decoded, slash guard + Auto-fix works
            self.assertTrue(page.quest_reaction_card.isVisibleTo(page))
            self.assertIn("{Farmer}", page.quest_reaction_edit.toPlainText())
            page.quest_reaction_edit.setPlainText("Thanks / appreciate it, {Farmer}!")
            self.assertTrue(page.quest_slash_bar.isVisibleTo(page))
            page.quest_slash_fix_btn.click()
            self.assertNotIn("/", page.quest_reaction_edit.toPlainText())
            self.assertFalse(page.quest_slash_bar.isVisibleTo(page))

            # Add new quest and create a starting letter for it in 1 click
            new_q = page.add_new_quest()
            self.assertEqual(page.quest_mail_link_btn.text(), "Create starting letter")
            page.quest_mail_link_btn.click()
            self.assertEqual(page.active_subtab(), "mail")
            linked = page.selected_mail()
            self.assertIsNotNone(linked)
            self.assertEqual(linked.attachment.kind, "quest")
            self.assertEqual(linked.attachment.quest_id, new_q.id)
            page.deleteLater()

    def test_anchors_workspace_context_and_external_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            doc = _sample_document(root_dir)
            page = LettersQuestsPage()
            page.load_document(doc, project_file=root_dir / "character.json", game_root=root_dir)

            # Focus quest anchor switches tab and selects target quest
            self.assertTrue(page.focus_anchor("quest:quest-visit"))
            self.assertEqual(page.active_subtab(), "quests")
            self.assertEqual(page.selected_quest().id, "quest-visit")

            ctx = page.workspace_context()
            self.assertEqual(ctx.section, "letters")
            self.assertEqual(ctx.subtab, "quests")
            self.assertEqual(ctx.selected_quest_id, "quest-visit")
            self.assertEqual(ctx.mail_count, 2)
            self.assertEqual(ctx.quest_count, 2)
            self.assertTrue(ctx.game_connected)

            # Focus mail anchor switches back to mail tab
            self.assertTrue(page.focus_anchor("mail:mail-quest"))
            self.assertEqual(page.active_subtab(), "mail")
            self.assertEqual(page.selected_mail().id, "mail-quest")
            self.assertFalse(page.focus_anchor("mail:does-not-exist"))
            self.assertFalse(page.focus_anchor("item:item-tea"))

            # External edit refresh preserves state or focuses receipt anchor without emitting changed
            changed_hits: list[int] = []
            page.changed.connect(lambda: changed_hits.append(1))
            page.refresh_from_external_edit(
                doc,
                project_file=root_dir / "character.json",
                receipt={"anchor": "quest:quest-compass"},
            )
            self.assertEqual(len(changed_hits), 0)
            self.assertEqual(page.active_subtab(), "quests")
            self.assertEqual(page.selected_quest().id, "quest-compass")

            # Ask AI emits prompt via openDesignerRequested
            prompts: list[str] = []
            page.openDesignerRequested.connect(prompts.append)
            page.quest_ask_ai_btn.click()
            self.assertEqual(len(prompts), 1)
            self.assertIn("Maren", prompts[0])
            page.deleteLater()


class TestCustomItemsPageDesktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _app()

    def test_responsive_layout_zero_clips_single_cta_and_wheel_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            doc = _sample_document(root_dir)
            page = CustomItemsPage()
            page.load_document(doc, project_file=root_dir / "character.json")
            page.buffs_toggle_btn.setChecked(True)
            page.show()
            try:
                for width in _VIEWPORT_WIDTHS:
                    page.resize(width, 760)
                    self.app.processEvents()
                    ctx = f"CustomItemsPage@{width}px"
                    _assert_clean_copy(self, page, ctx)
                    _assert_geometry_and_cta(self, page, ctx)
                    _assert_wheel_guards(self, page, ctx)
            finally:
                page.close()
                page.deleteLater()

    def test_pixel_painter_16x16_real_save_and_art_brief_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            doc = _sample_document(root_dir)
            page = CustomItemsPage()
            page.load_document(doc, project_file=root_dir / "character.json")
            self.assertTrue(page.focus_anchor("item:item-compass"))
            item = page.selected_item()
            self.assertIsNotNone(item)
            self.assertTrue(item.placeholder)

            # Build real PixelPainterDialog and verify art_brief + fixed 16x16 geometry + real save()
            dlg, pixel_doc = page._build_pixel_painter_dialog(item)
            try:
                self.assertEqual((pixel_doc.width, pixel_doc.height), (16, 16))
                self.assertEqual(dlg.art_brief(), item.placeholder_description)
                self.assertTrue(dlg.art_brief_banner.isVisibleTo(dlg))
                self.assertFalse(dlg.actions["add_row"].isEnabled())
                self.assertFalse(dlg.actions["remove_row"].isEnabled())

                # Paint pixels on the document and save through real PixelPainterDialog.save()
                pixel_doc.begin_edit("Test pixel")
                pixel_doc.active_layer.image.putpixel((8, 8), (218, 165, 58, 255))
                pixel_doc.active_layer.image.putpixel((7, 8), (64, 148, 212, 255))
                pixel_doc.commit_edit()
                dlg.save()
                self.assertIsNotNone(dlg.result_png)

                ok = page._store_item_sprite_bytes(item, dlg.result_png, layer_doc=pixel_doc)
                self.assertTrue(ok)
            finally:
                dlg.deleteLater()

            saved_path = root_dir / "custom_items" / "brass_compass.png"
            self.assertTrue(saved_path.is_file())
            with Image.open(saved_path) as img:
                self.assertEqual(img.size, (16, 16))
                self.assertEqual(img.getpixel((8, 8)), (218, 165, 58, 255))

            updated = parse_custom_items(doc["character"]["custom_items"])
            compass = next(it for it in updated if it.id == "item-compass")
            self.assertFalse(compass.placeholder)
            self.assertEqual(compass.sprite_ref, "custom_items/brass_compass.png")
            self.assertTrue(page.sprite_preview.has_sprite())

            # Grab 4x sprite preview widget to confirm non-empty pixels
            self.assertIsInstance(page.sprite_preview, ItemSpritePreviewWidget)
            page.sprite_preview.show()
            self.app.processEvents()
            pix = page.sprite_preview.grab()
            opaque, colors = _pixmap_signature(pix)
            self.assertGreater(opaque, 40)
            self.assertGreaterEqual(len(colors), 3)
            page.deleteLater()

    def test_empty_states_and_all_expanded_controls_at_636px(self) -> None:
        empty_doc = new_project()
        empty_doc["character"]["name"] = "Clara"
        empty_doc["character"]["internal_name"] = "Clara"

        lq = LettersQuestsPage()
        lq.load_document(empty_doc)
        lq.show()
        try:
            for width in _VIEWPORT_WIDTHS:
                lq.resize(width, 740)
                for tab in ("mail", "quests"):
                    lq.set_active_subtab(tab)
                    self.app.processEvents()
                    _assert_clean_copy(self, lq, f"EmptyLetters/{tab}@{width}px")
                    _assert_geometry_and_cta(self, lq, f"EmptyLetters/{tab}@{width}px")
        finally:
            lq.close()
            lq.deleteLater()

        ci = CustomItemsPage()
        ci.load_document(empty_doc)
        ci.show()
        try:
            for width in _VIEWPORT_WIDTHS:
                ci.resize(width, 740)
                self.app.processEvents()
                _assert_clean_copy(self, ci, f"EmptyCustomItems@{width}px")
                _assert_geometry_and_cta(self, ci, f"EmptyCustomItems@{width}px")

            # Expand every collapsible section at narrowest 636px viewport
            ci.resize(636, 760)
            ci.add_new_item()
            ci.slug_toggle_btn.setChecked(True)
            ci.consume_buttons["drink"].click()
            ci.buffs_toggle_btn.setChecked(True)
            ci.include_recipe_check.setChecked(True)
            ci.recipe_kind_buttons["crafting"].click()
            ci.recipe_unlock_combo.setCurrentIndex(ci.recipe_unlock_combo.findData("hearts"))
            ci._add_ingredient_row()
            self.app.processEvents()
            _assert_clean_copy(self, ci, "ExpandedCustomItems@636px")
            _assert_geometry_and_cta(self, ci, "ExpandedCustomItems@636px")
            _assert_wheel_guards(self, ci, "ExpandedCustomItems@636px")
        finally:
            ci.close()
            ci.deleteLater()

    def test_unsaved_project_staging_and_flush_pending_assets(self) -> None:
        doc = _sample_document(project_root=None)
        page = CustomItemsPage()
        page.load_document(doc, project_file=None)
        self.assertTrue(page.focus_anchor("item:item-tea"))
        item = page.selected_item()
        self.assertIsNotNone(item)

        png_bytes = _make_16x16_png_bytes((204, 88, 66, 255))
        self.assertTrue(page._store_item_sprite_bytes(item, png_bytes))
        self.assertTrue(page.sprite_preview.has_sprite())

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            flushed = page.flush_pending_assets(proj_root, document=doc)
            self.assertEqual(flushed, 1)
            out_file = proj_root / "custom_items" / "silverleaf_tea.png"
            self.assertTrue(out_file.is_file())
            with Image.open(out_file) as img:
                self.assertEqual(img.size, (16, 16))
            # Flushing again is idempotent (0 pending left)
            self.assertEqual(page.flush_pending_assets(proj_root), 0)
        page.deleteLater()

    def test_import_png_validation_and_resize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            doc = _sample_document(root_dir)
            page = CustomItemsPage()
            page.load_document(doc, project_file=root_dir / "character.json")
            self.assertTrue(page.focus_anchor("item:item-compass"))

            # 32x32 square PNG resizes cleanly to crisp 16x16
            big_png = root_dir / "source_32.png"
            img32 = Image.new("RGBA", (32, 32), (80, 120, 210, 255))
            img32.save(big_png, format="PNG")
            self.assertTrue(page.import_sprite_from_path(big_png))
            dest = root_dir / "custom_items" / "brass_compass.png"
            self.assertTrue(dest.is_file())
            with Image.open(dest) as imported:
                self.assertEqual(imported.size, (16, 16))

            # Non-PNG file rejected cleanly with error notice
            bad_file = root_dir / "not_a_png.png"
            bad_file.write_bytes(b"not valid image data")
            self.assertFalse(page.import_sprite_from_path(bad_file))
            self.assertTrue(page.notice_label.isVisibleTo(page))
            page.deleteLater()

    def test_artwork_toggle_1click_gift_taste_buffs_recipes_and_anchors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            doc = _sample_document(root_dir)
            # Pre-seed a conflicting gift entry to ensure 1-click gift taste clears conflicts!
            doc["character"]["gifts"]["dislike"] = ["custom:silverleaf_tea"]

            page = CustomItemsPage()
            page.load_document(doc, project_file=root_dir / "character.json")
            page.show()
            try:
                # set_artwork_enabled(False) hides Generate with AI button
                self.assertTrue(page.generate_art_btn.isVisible())
                page.set_artwork_enabled(False)
                self.assertFalse(page.generate_art_btn.isVisible())
                page.set_artwork_enabled(True)
                self.assertTrue(page.generate_art_btn.isVisible())

                # Clicking Generate with AI emits (item_id, description)
                gen_calls: list[tuple[str, str]] = []
                page.generateItemArtworkRequested.connect(lambda iid, desc: gen_calls.append((iid, desc)))
                page.generate_art_btn.click()
                self.assertEqual(len(gen_calls), 1)
                self.assertEqual(gen_calls[0][0], "item-tea")
                self.assertIn("teacup", gen_calls[0][1])

                # 1-Click Gift Taste pill updates gift_taste AND removes conflict in character["gifts"]
                page.gift_taste_buttons["love"].click()
                self.assertNotIn("custom:silverleaf_tea", doc["character"]["gifts"]["dislike"])
                items = parse_custom_items(doc["character"]["custom_items"])
                self.assertEqual(items[0].gift_taste, "love")

                # Buffs round-trip cleanly
                page.buff_spins["Speed"].setValue(1)
                page.buff_spins["LuckLevel"].setValue(2)
                page.buff_duration_spin.setValue(300)
                items = parse_custom_items(doc["character"]["custom_items"])
                self.assertEqual(len(items[0].buffs), 1)
                self.assertEqual(items[0].buffs[0].duration, 300)
                self.assertEqual(items[0].buffs[0].attributes_dict()["Speed"], 1.0)
                self.assertEqual(items[0].buffs[0].attributes_dict()["LuckLevel"], 2.0)

                # Recipe card defaults to unlock_mode="mail" and supports adding ingredients
                new_item = page.add_new_item()
                self.assertFalse(page.include_recipe_check.isChecked())
                page.include_recipe_check.setChecked(True)
                self.assertEqual(page.recipe_unlock_combo.currentData(), "mail")
                page._add_ingredient_row()
                recipes = parse_custom_recipes(doc["character"]["custom_recipes"])
                new_rec = next(r for r in recipes if r.item_id == new_item.id)
                self.assertEqual(new_rec.unlock_mode, "mail")
                self.assertEqual(len(new_rec.ingredients), 2)

                # Validate items & recipes via core validator (0 errors on ready item + recipe!)
                issues = validate_custom_items_and_recipes(
                    parse_custom_items(doc["character"]["custom_items"]),
                    parse_custom_recipes(doc["character"]["custom_recipes"]),
                    project_root=root_dir,
                )
                errors = [i for i in issues if i["level"] == "error"]
                self.assertEqual(errors, [], f"Unexpected custom item validation errors: {errors}")

                # Anchors: item:<id>, item:<id>:recipe, item:<id>:gen, item:<id>:paint
                self.assertTrue(page.focus_anchor("item:item-tea"))
                self.assertEqual(page.selected_item().id, "item-tea")
                self.assertTrue(page.focus_anchor("item:item-compass:recipe"))
                self.assertEqual(page.selected_item().id, "item-compass")
                self.assertTrue(page.focus_anchor("item:item-compass:gen"))
                self.assertEqual(gen_calls[-1][0], "item-compass")

                with patch.object(page, "open_pixel_painter", return_value=True) as mock_paint:
                    self.assertTrue(page.focus_anchor("item:item-tea:paint"))
                    mock_paint.assert_called_once()

                frag = page.workspace_context_fragment()
                self.assertEqual(frag["subtab"], "custom_items")
                self.assertEqual(frag["selected_custom_item_id"], "item-tea")
                self.assertEqual(frag["custom_item_count"], 3)

                # External refresh preserves selection cleanly without emitting changed
                changed_hits: list[int] = []
                page.changed.connect(lambda: changed_hits.append(1))
                page.refresh_from_external_edit(
                    doc,
                    project_file=root_dir / "character.json",
                    receipt={"anchor": "item:item-compass"},
                )
                self.assertEqual(len(changed_hits), 0)
                self.assertEqual(page.selected_item().id, "item-compass")
            finally:
                page.close()
                page.deleteLater()


if __name__ == "__main__":
    unittest.main()
