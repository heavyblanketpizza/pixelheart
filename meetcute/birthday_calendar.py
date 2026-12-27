"""An original paper birthday board for the valley's four seasons."""

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QBoxLayout, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from meetcute_core.birthdays import (
    DAYS_PER_SEASON, SEASONS, birthdays_on, festivals_on, festivals_for_season,
)
from .calendar_art import (
    MOTIF_SIZE, draw_day_hover_highlight, draw_lettering, draw_motif,
    draw_wood_calendar_frame, lettering_width,
)
from .calendar_icons import CalendarIconStore
from .skin import COLORS, ui_font
from .widgets import button, label


def _draw_cedar_plaque(painter, rect, *, border, fill, top_hi=None, bottom_lo=None, px=2, pegs=False):
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    if w < 6 * px or h < 6 * px:
        painter.fillRect(rect, QColor(fill))
        return
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.fillRect(x + px, y, w - 2 * px, h, QColor(border))
    painter.fillRect(x, y + px, w, h - 2 * px, QColor(border))
    painter.fillRect(x + 2 * px, y + px, w - 4 * px, h - 2 * px, QColor(fill))
    painter.fillRect(x + px, y + 2 * px, w - 2 * px, h - 4 * px, QColor(fill))
    if top_hi:
        painter.fillRect(x + 2 * px, y + px, w - 4 * px, px, QColor(top_hi))
    if bottom_lo:
        painter.fillRect(x + 2 * px, y + h - 2 * px, w - 4 * px, px, QColor(bottom_lo))
    if pegs and w >= 24 * px:
        peg_y = y + (h - px) // 2
        painter.fillRect(x + 2 * px + 5, peg_y, px, px, QColor(COLORS["cedar_mid"]))
        painter.fillRect(x + w - 3 * px - 5, peg_y, px, px, QColor(COLORS["cedar_mid"]))


class CalendarBoard(QFrame):
    def paintEvent(self, event):
        painter = QPainter(self)
        draw_wood_calendar_frame(
            painter,
            self.rect(),
            outer=COLORS["wood_outer"],
            mid=COLORS["wood_mid"],
            lip=COLORS["wood_lip"],
            fill=COLORS["paper"],
        )


class SeasonPicker(QComboBox):
    """A pixel-lettered wooden plaque with the usual combo box keyboard and popup behavior."""

    def __init__(self, icons=None):
        super().__init__()
        self.icons = icons
        self.setFixedSize(234, 48)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        season = self.currentData()
        active = self.underMouse() or self.hasFocus()
        _draw_cedar_plaque(
            painter,
            self.rect(),
            border=COLORS["wood_outer"] if active else COLORS["cedar_dark"],
            fill=COLORS["gold_soft"] if active else COLORS["dialogue_paper"],
            top_hi=COLORS["paper"],
            bottom_lo=COLORS["rule"],
            pegs=True,
        )
        if season:
            width = lettering_width(season, 3)
            motif_width = MOTIF_SIZE * 2
            chevron_width = 10
            total = motif_width + 10 + width + 12 + chevron_width
            left = max(12, (self.width() - total) // 2)
            draw_motif(painter, season, left, 8, icons=self.icons)
            text_x = left + motif_width + 10
            draw_lettering(painter, season, text_x, 15, 3, COLORS["title_shadow"])
            draw_lettering(painter, season, text_x, 13, 3, COLORS["text"])
            chevron_x = text_x + width + 12
            for row in range(3):
                painter.fillRect(chevron_x + row * 2, 22 + row * 2, 10 - row * 4, 2, QColor(COLORS["cedar_dark"]))
        if self.hasFocus():
            painter.setPen(QPen(QColor(COLORS["cedar_dark"]), 1, Qt.PenStyle.DashLine))
            painter.drawRect(self.rect().adjusted(4, 4, -5, -5))


class CalendarArrow(QPushButton):
    def __init__(self, direction, callback):
        super().__init__()
        self.direction = direction
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(callback)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        down = self.isDown()
        hovered = self.underMouse()
        focused = self.hasFocus()
        border = COLORS["wood_outer"] if down else COLORS["cedar_dark"] if (hovered or focused) else COLORS["cedar_button"]
        fill = COLORS["pressed"] if down else COLORS["gold_soft"] if hovered else COLORS["dialogue_paper"]
        _draw_cedar_plaque(
            painter,
            self.rect(),
            border=border,
            fill=fill,
            top_hi=COLORS["rule"] if down else COLORS["paper"],
            bottom_lo=None if down else COLORS["rule"],
        )
        arrow_color = QColor(COLORS["wood_outer"] if (down or hovered) else COLORS["text"])
        left = (self.width() - 7) // 2
        top = (self.height() - 10) // 2
        for row in range(5):
            offset = abs(2 - row) * 2
            x = left + offset if self.direction < 0 else left + 4 - offset
            painter.fillRect(x, top + row * 2, 3, 2, arrow_color)
        if focused:
            painter.setPen(QPen(QColor(COLORS["cedar_dark"]), 1, Qt.PenStyle.DashLine))
            painter.drawRect(self.rect().adjusted(4, 4, -5, -5))


class CalendarDay(QPushButton):
    """Native button semantics, painted as a paper square rather than a form field."""

    def __init__(self, day, parent=None, *, icons=None):
        super().__init__(parent)
        self.icons = icons
        self.day = day
        self.names = ()
        self.festivals = ()
        self.caption = ""
        self._tile_height = 80
        self._hovered = False
        self.setObjectName("calendarDay")
        self.setCheckable(True)
        self.setMinimumWidth(54)
        self.setFixedHeight(80)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def is_hovered(self):
        return bool(self._hovered and self.isEnabled() and not self.names)

    def enterEvent(self, event):
        if self.isEnabled() and not self.names and not self._hovered:
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._hovered:
            self._hovered = False
            self.update()
        super().leaveEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled() and self._hovered:
            self._hovered = False
            self.update()
        elif event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self.update()

    def set_tile_height(self, height):
        self._tile_height = height
        self.setFixedHeight(height)

    def sizeHint(self):
        return QSize(max(54, self.minimumWidth()), self._tile_height)

    def minimumSizeHint(self):
        return QSize(54, self._tile_height)

    def show_date(self, season, day, selected_birthday=""):
        self.day = day
        self.names = names = birthdays_on(season, day)
        self.festivals = festivals = festivals_on(season, day)
        self.caption = ", ".join(names) or selected_birthday or _festival_caption(festivals)
        if names:
            self._hovered = False
        self.setProperty("occupied", bool(names))
        self.setChecked(bool(selected_birthday))
        self.setEnabled(not names)
        self.setCursor(Qt.CursorShape.ArrowCursor if names else Qt.CursorShape.PointingHandCursor)
        date = f"{season.title()} {day}"
        description = [date]
        if names:
            description.append(f"Birthday: {', '.join(names)}")
            description.append("This birthday is reserved. Choose an open day.")
        else:
            description.append("No existing NPC birthday. Available to choose.")
        if festivals:
            description.append("Festival: " + ", ".join(festivals))
        if selected_birthday:
            description.append(f"{selected_birthday} (selected)")
        self.setAccessibleName(". ".join(description))
        self.setToolTip("\n".join(description))
        self.update()

    def motif_rects(self):
        """Return (main_rect, flag_rect) in tile coordinates without overlap at narrow widths."""
        selected = self.isChecked()
        compact = self.height() < 86
        motif = "gift" if self.names else "heart" if selected else "festival" if self.festivals else None
        has_corner_flag = bool(self.festivals and (self.names or selected))
        main_rect = None
        if motif:
            motif_scale = 1 if (self.width() < 50 or (has_corner_flag and self.width() < 74)) else 2
            motif_px = MOTIF_SIZE * motif_scale
            motif_y = (22 if motif_scale == 2 else 26) if compact else 26
            main_rect = QRect((self.width() - motif_px) // 2, motif_y, motif_px, motif_px)
        flag_rect = None
        if has_corner_flag:
            flag_rect = QRect(self.width() - MOTIF_SIZE - 5, 4 if compact else 5, MOTIF_SIZE, MOTIF_SIZE)
        return main_rect, flag_rect

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            selected = self.isChecked()
            conflict = selected and bool(self.names)
            hovered = self.isEnabled() and not self.names and (self._hovered or self.underMouse())
            pressed = hovered and self.isDown()
            paper = (
                "danger_soft" if conflict
                else "gold_soft" if selected
                else "pressed" if pressed
                else "gold_soft" if hovered
                else "highlight" if self.names
                else "paper"
            )
            painter.fillRect(self.rect(), QColor(COLORS[paper]))
            if conflict or selected:
                painter.fillRect(0, 0, self.width(), 1, QColor(COLORS["wood_lip"] if hovered and not conflict else COLORS["paper"]))
                border = "danger" if conflict else "accent"
                painter.setPen(QPen(QColor(COLORS[border]), 2))
                painter.drawRect(self.rect().adjusted(1, 1, -2, -2))
            elif hovered:
                draw_day_hover_highlight(
                    painter,
                    self.rect(),
                    border=COLORS["cedar_dark"] if pressed else COLORS["gold"],
                    sheen=COLORS["rule"] if pressed else COLORS["wood_lip"],
                    corner=COLORS["gold_rule"],
                )
            else:
                painter.fillRect(0, 0, self.width(), 1, QColor(COLORS["paper"]))
                if self.hasFocus():
                    painter.setPen(QPen(QColor(COLORS["cedar_dark"]), 1))
                    painter.drawRect(self.rect().adjusted(1, 1, -2, -2))
            if self.hasFocus():
                painter.setPen(QPen(QColor(COLORS["cedar_dark"]), 1, Qt.PenStyle.DashLine))
                painter.drawRect(self.rect().adjusted(4, 4, -5, -5))
            compact = self.height() < 86
            day_color = (
                COLORS["danger"] if conflict
                else COLORS["gold_ink"] if selected
                else COLORS["text"] if hovered
                else COLORS["muted"]
            )
            draw_lettering(painter, str(self.day), 7 if compact else 8, 6 if compact else 7, 2 if compact else 3, day_color)
            motif = "gift" if self.names else "heart" if selected else "festival" if self.festivals else None
            main_rect, flag_rect = self.motif_rects()
            if motif and main_rect is not None:
                motif_scale = max(1, main_rect.width() // MOTIF_SIZE)
                draw_motif(painter, motif, main_rect.x(), main_rect.y(), motif_scale, self.icons)
            if flag_rect is not None:
                draw_motif(painter, "festival", flag_rect.x(), flag_rect.y(), 1, self.icons)
            painter.setFont(ui_font(11, bold=selected))
            caption_color = (
                COLORS["danger"] if conflict
                else COLORS["text"] if ((selected or hovered) and not self.names)
                else COLORS["muted"]
            )
            painter.setPen(QColor(caption_color))
            width = max(1, self.width() - 8)
            metrics = painter.fontMetrics()
            if selected and not self.names and metrics.horizontalAdvance(self.caption) > width:
                # Keep "birthday" visible even on compact tiles with long names.
                owner, _, birthday = self.caption.rpartition(" ")
                if max(metrics.horizontalAdvance(owner), metrics.horizontalAdvance(birthday)) > width:
                    painter.setFont(ui_font(10, bold=True))
                    metrics = painter.fontMetrics()
                owner = metrics.elidedText(owner, Qt.TextElideMode.ElideMiddle, width)
                rect = QRect(4, self.height() - 34, width, 30)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{owner}\n{birthday}")
            else:
                caption = metrics.elidedText(self.caption, Qt.TextElideMode.ElideRight, width)
                painter.drawText(QRect(4, 56 if compact else 63, width, 18 if compact else 20), Qt.AlignmentFlag.AlignCenter, caption)
        finally:
            painter.end()


def _festival_caption(festivals):
    """Short tile captions; tooltips and the season notes retain the full names."""
    if not festivals:
        return ""
    return {
        "Dance of the Moonlight Jellies": "Moonlight Jellies",
        "Feast of the Winter Star": "Winter Star",
        "Stardew Valley Fair": "Valley Fair",
        "Festival of Ice": "Ice Festival",
        "Desert Festival": "Desert Fest.",
    }.get(festivals[0], festivals[0])


class CalendarLegend(QLabel):
    def __init__(self, motif, text, icons=None):
        super().__init__(text)
        self.motif = motif
        self.icons = icons
        self.setObjectName("calendarLegend")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setContentsMargins(MOTIF_SIZE * 2 + 6, 0, 0, 0)
        self.setMinimumHeight(MOTIF_SIZE * 2)

    def paintEvent(self, event):
        painter = QPainter(self)
        draw_motif(painter, self.motif, 0, (self.height() - MOTIF_SIZE * 2) // 2, 2, self.icons)
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, rect.width())
        painter.setPen(self.palette().windowText().color())
        painter.drawText(rect, self.alignment(), text)


class BirthdayCalendar(QWidget):
    """Browsing never edits a birthday; only choosing a day emits a change."""

    date_changed = Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.icons = CalendarIconStore()
        self.selected_season = "spring"
        self.selected_day = 1
        self.setAccessibleName("Birthday calendar")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.content_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.content_layout.setSpacing(20)
        root.addLayout(self.content_layout)
        self._wide = False

        left = QWidget()
        left.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(12)
        paper = CalendarBoard()
        self.board = paper
        paper.setObjectName("birthdayCalendar")
        paper_layout = QVBoxLayout(paper)
        paper_layout.setContentsMargins(18, 16, 18, 18)
        paper_layout.setSpacing(10)
        navigation = QHBoxLayout()
        self.previous_button = CalendarArrow(-1, lambda: self._browse(-1))
        self.previous_button.setAccessibleName("Previous season")
        self.previous_button.setToolTip("Previous season")
        self.next_button = CalendarArrow(1, lambda: self._browse(1))
        self.next_button.setAccessibleName("Next season")
        self.next_button.setToolTip("Next season")
        self.season_picker = SeasonPicker(self.icons)
        self.season_picker.setObjectName("calendarSeason")
        self.season_picker.setAccessibleName("Calendar season to view")
        for season in SEASONS:
            self.season_picker.addItem(season.title(), season)
        navigation.addWidget(self.previous_button)
        navigation.addStretch()
        navigation.addWidget(self.season_picker)
        navigation.addStretch()
        navigation.addWidget(self.next_button)
        paper_layout.addLayout(navigation)

        grid_frame = QFrame()
        grid_frame.setObjectName("birthdayGrid")
        grid = QGridLayout(grid_frame)
        grid.setContentsMargins(1, 1, 1, 1)
        grid.setSpacing(1)
        for column, weekday in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
            caption = label(weekday, "calendarWeekday")
            caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(caption, 0, column)
            grid.setColumnStretch(column, 1)
        self.day_buttons = {}
        for day in range(1, DAYS_PER_SEASON + 1):
            day_button = CalendarDay(day, icons=self.icons)
            day_button.clicked.connect(lambda checked=False, d=day: self._select(d))
            day_button.installEventFilter(self)
            grid.addWidget(day_button, 1 + (day - 1) // 7, (day - 1) % 7)
            self.day_buttons[day] = day_button
        paper_layout.addWidget(grid_frame)
        left_layout.addWidget(paper)
        legend = QHBoxLayout()
        legend.setContentsMargins(5, 0, 5, 0)
        legend.setSpacing(18)
        legend.addWidget(CalendarLegend("gift", "NPC birthday", self.icons))
        self.birthday_legend = CalendarLegend("heart", "Their birthday", self.icons)
        self.birthday_legend.setMinimumWidth(100)
        legend.addWidget(self.birthday_legend)
        legend.addWidget(CalendarLegend("festival", "Festival", self.icons))
        legend.addStretch()
        left_layout.addLayout(legend)
        self.content_layout.addWidget(left, 1, Qt.AlignmentFlag.AlignTop)

        self.details = QWidget()

        self.details.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        details_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.details)
        self.details_layout = details_layout
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(18)
        self.receipt = QFrame()
        self.receipt.setObjectName("birthdayReceipt")
        receipt_layout = QVBoxLayout(self.receipt)
        receipt_layout.setContentsMargins(16, 16, 16, 16)
        receipt_layout.setSpacing(9)
        receipt_layout.addWidget(label("SELECTED BIRTHDAY", "calendarDetailsHeading"))
        self.selection_label = label("", "birthdaySelection", True)
        receipt_layout.addWidget(self.selection_label)
        self.conflict_label = label("", "birthdayStatus", True)
        receipt_layout.addWidget(self.conflict_label)
        self.festival_note = label("", "calendarNote", True)
        self.festival_note.hide()
        receipt_layout.addWidget(self.festival_note)
        self.jump_button = button("Jump to selected", self.focus_selected, "quiet")
        self.jump_button.setAccessibleName("Jump calendar to selected birthday")
        self.jump_button.hide()
        receipt_layout.addWidget(self.jump_button, 0, Qt.AlignmentFlag.AlignLeft)
        details_layout.addWidget(self.receipt, 1, Qt.AlignmentFlag.AlignTop)
        festivals = QFrame()
        festivals.setObjectName("panel")
        festival_layout = QVBoxLayout(festivals)
        festival_layout.setContentsMargins(16, 14, 16, 14)
        festival_layout.setSpacing(12)
        self.festival_heading = label("", "calendarDetailsHeading")
        festival_layout.addWidget(self.festival_heading)
        self.festival_rows = QVBoxLayout()
        self.festival_rows.setSpacing(10)
        festival_layout.addLayout(self.festival_rows)
        festival_layout.addWidget(label("Festival days are available unless they share an NPC birthday.", "calendarNote", True))
        festival_layout.addWidget(label("Base-game birthdays, including Leo. Modded NPCs are not included.", "calendarNote", True))
        details_layout.addWidget(festivals, 1, Qt.AlignmentFlag.AlignTop)
        self.content_layout.addWidget(self.details, 0, Qt.AlignmentFlag.AlignTop)
        self._shown_festivals = None

        self.season_picker.currentIndexChanged.connect(self._render)
        self.setFocusProxy(self.season_picker)
        self._render()

    def set_character_name(self, name):
        name = name.strip()
        caption = f"{name}'s birthday" if name and name != "New character" else "Their birthday"
        if self.birthday_legend.text() == caption:
            return
        self.birthday_legend.setText(caption)
        self.birthday_legend.setToolTip(caption)
        if self.season_picker.currentData() == self.selected_season:
            self.day_buttons[self.selected_day].show_date(self.selected_season, self.selected_day, caption)

    def set_date(self, season, day):
        """Load the saved date exactly, including overlaps, without editing it."""
        if season not in SEASONS or type(day) is not int or not 1 <= day <= DAYS_PER_SEASON:
            raise ValueError("Birthday must use a valid season and day from 1 to 28.")
        self.selected_season, self.selected_day = season, day
        self.season_picker.setCurrentIndex(self.season_picker.findData(season))
        self._render()

    def focus_selected(self):
        self.season_picker.setCurrentIndex(self.season_picker.findData(self.selected_season))
        target = self.day_buttons[self.selected_day]
        (target if target.isEnabled() else self.season_picker).setFocus()

    def _browse(self, offset):
        self.season_picker.setCurrentIndex((self.season_picker.currentIndex() + offset) % len(SEASONS))

    def _select(self, day):
        season = self.season_picker.currentData()
        if birthdays_on(season, day):
            return
        changed = (season, day) != (self.selected_season, self.selected_day)
        self.selected_season, self.selected_day = season, day
        self._render()
        if changed:
            self.date_changed.emit(season, day)

    def _render(self):
        self._refresh_icons()
        season = self.season_picker.currentData()
        for day, day_button in self.day_buttons.items():
            selected = (season, day) == (self.selected_season, self.selected_day)
            day_button.show_date(season, day, self.birthday_legend.text() if selected else "")
        date = f"{self.selected_season.title()} {self.selected_day}"
        self.selection_label.setText(date)
        names = birthdays_on(self.selected_season, self.selected_day)
        for widget in (self.conflict_label, self.selection_label, self.receipt):
            widget.setProperty("conflict", bool(names))
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        if names:
            self.conflict_label.setText(f"Shared birthdays are not allowed. This date belongs to {', '.join(names)}. Choose an open day before exporting.")
        else:
            self.conflict_label.setText("An open day — no existing NPC birthday.")
        selected_festivals = festivals_on(self.selected_season, self.selected_day)
        if selected_festivals:
            self.festival_note.setText("Festival on this day: " + ", ".join(selected_festivals) + ".")
            self.festival_note.show()
        else:
            self.festival_note.clear()
            self.festival_note.hide()
        self.jump_button.setVisible(season != self.selected_season)
        self._render_festivals(season)

    def _refresh_icons(self, *, force_repaint=False):
        if self.icons.reload() or force_repaint:
            self.board.update()
            self.season_picker.update()
            self.previous_button.update()
            self.next_button.update()
            for widget in (*self.day_buttons.values(), *self.findChildren(CalendarLegend)):
                widget.update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self._refresh_icons(force_repaint=True)

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_icons()

    def _render_festivals(self, season):
        if self._shown_festivals == season:
            return
        self._shown_festivals = season
        self.festival_heading.setText(f"{season.upper()} FESTIVALS")
        while self.festival_rows.count():
            row = self.festival_rows.takeAt(0).widget()
            row.hide()
            row.deleteLater()
        grouped = {}
        for day, names in festivals_for_season(season).items():
            for name in names:
                grouped.setdefault(name, []).append(day)
        for name, days in grouped.items():
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            date = str(days[0]) if len(days) == 1 else f"{days[0]}–{days[-1]}"
            date_label = label(date, "calendarFestivalDate")
            date_label.setMinimumWidth(46)
            layout.addWidget(date_label, 0, Qt.AlignmentFlag.AlignTop)
            layout.addWidget(label(name, "calendarFestivalName", True), 1)
            self.festival_rows.addWidget(row)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = self.width() >= 900
        if wide != self._wide:
            self._wide = wide
            self.details.setMaximumWidth(224 if wide else 16777215)
            self.details.setMinimumWidth(224 if wide else 0)
            self.content_layout.setDirection(QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom)
            self.details_layout.setDirection(QBoxLayout.Direction.TopToBottom if wide else QBoxLayout.Direction.LeftToRight)
            for day_button in self.day_buttons.values():
                day_button.set_tile_height(90 if wide else 80)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and watched in self.day_buttons.values():
            step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1,
                    Qt.Key.Key_Up: -7, Qt.Key.Key_Down: 7}.get(event.key())
            if step:
                day = next(day for day, widget in self.day_buttons.items() if widget is watched) + step
                while 1 <= day <= DAYS_PER_SEASON:
                    if self.day_buttons[day].isEnabled():
                        self.day_buttons[day].setFocus()
                        break
                    day += step
                return True
        return super().eventFilter(watched, event)
