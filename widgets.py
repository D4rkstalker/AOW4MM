"""Shared native controls and rendering for both mod lists."""
from datetime import datetime
from functools import lru_cache

from PySide6.QtCore import Qt, QRect, QSize, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImageReader, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QStyle, QStyledItemDelegate, QTreeWidget, QTreeWidgetItem)
from manager import ROOT, matches_update_filter

KEY = Qt.ItemDataRole.UserRole
LEFT = Qt.AlignLeft | Qt.AlignVCenter
CENTER = Qt.AlignCenter


def stamp(ts, exact=False):
    fmt = "%d %b %Y %H:%M:%S" if exact else "%d %b %Y"
    return datetime.fromtimestamp(ts).strftime(fmt).lstrip("0") if ts else "Unknown date"


def label(text, name=""):
    widget = QLabel()
    widget.setTextFormat(Qt.PlainText)
    widget.setText(text)
    if name:
        widget.setObjectName(name)
    return widget


def button(text, fn=None, name="", tip=""):
    widget = QPushButton(text)
    if fn:
        widget.clicked.connect(lambda checked=False: fn())
    if name:
        widget.setObjectName(name)
    widget.setToolTip(tip)
    widget.setCursor(Qt.PointingHandCursor)
    return widget


def combo(items):
    widget = QComboBox()
    widget.addItems(items)
    return widget


def line(layout, *items, margin=0, gap=9):
    row = QHBoxLayout()
    row.setContentsMargins(margin, 0, margin, 0)
    row.setSpacing(gap)
    for item in items:
        if item is None:
            row.addStretch()
        elif isinstance(item, tuple):
            row.addWidget(*item)
        else:
            row.addWidget(item)
    layout.addLayout(row)
    return row


def theme(dark):
    if dark:
        bg, paper, text, muted, border = "#141d20", "#1c282c", "#eff4ed", "#acbfbe", "#35474b"
        soft, accent, amber, warm, hover = "#25463e", "#82daba", "#f4bf7a", "#493724", "#26373b"
    else:
        bg, paper, text, muted, border = "#f2f3ef", "#ffffff", "#203733", "#62726f", "#d9e0db"
        soft, accent, amber, warm, hover = "#e1f1e9", "#116044", "#904d10", "#fff2df", "#f2f7f4"
    app = QApplication.instance()
    palette = QPalette()
    for role, value in dict(Window=bg, WindowText=text, Text=text, Base=paper, AlternateBase=hover,
                            Button=paper, ButtonText=text, Highlight="#217459", HighlightedText="#ffffff",
                            ToolTipBase=paper, ToolTipText=text, PlaceholderText=muted, Light=border,
                            Mid=muted, Dark=border, Link=accent).items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(value))
    app.setPalette(palette)
    assets = (ROOT / "ui").as_posix()
    app.setStyleSheet(f"""
    QWidget {{font: 13px 'Segoe UI'; color:{text}}}
    QMainWindow, QDialog, QMessageBox {{background:{bg}}}
    QFrame#banner {{background:#123b33; border-bottom:2px solid #caa46b}}
    #brand {{font: 23px Georgia; color:white}}
    #tag {{font: 600 11px 'Segoe UI';letter-spacing:2px;color:#e9c995}}
    #panel {{background:{paper};border:1px solid {border};border-radius:11px}}
    QTabWidget::pane {{border:0;padding-top:6px}}
    QTabBar::tab {{padding:7px 18px;color:{muted};font-weight:600;border-bottom:2px solid {border}}}
    QTabBar::tab:selected {{color:{accent};border-bottom:2px solid {accent}}}
    QTabBar::tab:hover {{background:{hover}}}
    QLabel#title {{font: 21px Georgia}}
    QLabel#muted {{color:{muted};font-size:12px}}
    QLabel#count {{color:{accent};background:{soft};border-radius:6px;font-weight:600;padding:3px 8px}}
    QPushButton,QComboBox,QLineEdit,QSpinBox,QDateEdit {{
        border:1px solid {border};background:{paper};border-radius:6px;
        min-height:22px;padding:5px 10px}}
    QComboBox,QSpinBox,QDateEdit {{padding-right:18px}}
    QComboBox::drop-down {{width:24px;border:none}}
    QComboBox::down-arrow {{image:url("{assets}/down.svg");width:12px;height:12px}}
    QComboBox#playlist {{font:600 16px 'Segoe UI';min-height:26px}}
    QPushButton {{font-weight:600}}
    QPushButton:hover,QComboBox:hover,QPushButton:checked {{background:{soft};color:{accent}}}
    QLineEdit:focus,QComboBox:focus,QPushButton:focus,QSpinBox:focus,QDateEdit:focus {{border-color:{accent}}}
    QPushButton#launch {{background:#176548;color:white;border:none;padding:9px 24px;font-size:14px}}
    QPushButton#launch:hover {{background:#227f5d}}
    QPushButton#ghost {{background:transparent;color:{accent};border:0;padding:4px 6px}}
    QPushButton#ghost:hover {{background:{soft}}}
    QPushButton#warn,QLabel#warn {{background:{warm};color:{amber};border:0;padding:4px 10px;border-radius:6px}}
    QPushButton#warn:hover {{border:1px solid {amber};padding:3px 9px}}
    #banner QPushButton {{background:#214d44;color:white;border-color:#467167}}
    #banner QPushButton:hover {{background:#326456}}
    QPushButton:disabled,QPushButton#launch:disabled,QComboBox:disabled {{color:{muted}; background:{border}}}
    QTreeWidget,QTextBrowser,QListView {{background:{paper};border:1px solid {border};border-radius:6px;outline:0}}
    QTreeWidget#mods {{border:0;border-radius:0;border-top:1px solid {border}}}
    QTreeWidget::item {{padding:4px}}
    QTreeWidget::item:selected,QListView::item:selected {{background:{soft};color:{accent}}}
    QCheckBox {{spacing:6px}}
    QCheckBox::indicator {{width:14px;height:14px;border:1px solid {muted};border-radius:3px;background:{paper}}}
    QCheckBox::indicator:checked {{background:#207557;border-color:#207557;image:url("{assets}/checked.svg")}}
    QMenu {{background:{paper};padding:5px;border:1px solid {border}}}
    QMenu::item {{padding:7px 24px 7px 12px;border-radius:4px}}
    QMenu::item:selected {{background:{soft};color:{accent}}}
    QMenu::separator {{height:1px;background:{border};margin:4px}}
    QMenu::item:disabled {{color:{muted}}}
    QToolTip {{background:{paper};color:{text};padding:5px;border:1px solid {border}}}
    QScrollBar:vertical {{background:{paper};width:10px;margin:0}}
    QScrollBar::handle:vertical {{background:{border};border-radius:4px;min-height:35px}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0}}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent}}
    """)
    return tuple(map(QColor, (paper, text, muted, border, soft, accent, amber, hover, warm)))


@lru_cache(maxsize=300)
def thumbnail(path):
    if path:
        reader = QImageReader(str(path))
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) <= 10000:
            reader.setScaledSize(size.scaled(88, 88, Qt.KeepAspectRatioByExpanding))
            image = reader.read()
            if not image.isNull():
                return QPixmap.fromImage(image.copy((image.width()-88)//2, (image.height()-88)//2, 88, 88))
    return QIcon(str(ROOT / "ui/crest.svg")).pixmap(88, 88)


TEST_COLORS = {"Worked":"#26b96f", "Failed":"#e64b50", "Next":"#f3c528"}


class Tiles(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(96, 96)

    def paint(self, painter, opt, index):
        grid = self.parent()
        owner = grid.owner
        key = index.data(KEY)
        color = TEST_COLORS.get(grid.status.get(key))
        tile = opt.rect.adjusted(4, 4, -4, -4)
        painter.save()
        painter.setClipRect(opt.rect)
        painter.fillRect(tile, owner.colors[0])
        off = key in owner.off
        if off:
            painter.setOpacity(0.45)
        painter.drawPixmap(tile, thumbnail(owner.manager.lib.thumbs.get(key)))
        painter.setOpacity(1)
        if color:
            tint = QColor(color)
            tint.setAlpha(72)
            painter.fillRect(tile, tint)
            painter.setPen(QPen(QColor(color), 4))
            painter.drawRect(tile.adjusted(2, 2, -2, -2))
        if opt.state & (QStyle.State_MouseOver | QStyle.State_HasFocus):
            painter.setPen(QPen(owner.colors[1], 1))
            painter.drawRect(tile.adjusted(-2, -2, 2, 2))
        tag = str(owner.positions[key])
        if owner.mod(key).get("missing"):
            tag += "  Missing"
        elif off:
            tag += "  Off"
        painter.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
        badge = QRect(tile.x()+5, tile.bottom()-21, painter.fontMetrics().horizontalAdvance(tag)+10, 17)
        painter.fillRect(badge, QColor(12, 24, 27, 210))
        painter.setPen(Qt.white)
        painter.drawText(badge, CENTER, tag)
        painter.restore()


class ModGrid(QListWidget):
    choose = Signal(str, bool)

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.ids = []
        self.status = {}
        self.setViewMode(QListWidget.IconMode)
        self.setMovement(QListWidget.Static)
        self.setResizeMode(QListWidget.Adjust)
        self.setGridSize(QSize(96, 96))
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setMouseTracking(True)
        self.setItemDelegate(Tiles(self))
        self.setAccessibleName("Playlist test grid")

    def display(self, status, required):
        owner = self.owner
        if self.ids != owner.ids:
            self.clear()
            self.ids = owner.ids.copy()
            for key in self.ids:
                item = QListWidgetItem()
                item.setData(KEY, key)
                self.addItem(item)
        self.status = status
        for i, key in enumerate(self.ids):
            mod = owner.mod(key)
            state = "Missing" if mod.get("missing") else "Disabled" if key in owner.off else "Enabled"
            text = f"{i+1}. {mod['name']}\n{state}   ·   {status.get(key, 'Untested')}"
            if key in required:
                text += "\nRequired by the selection"
            item = self.item(i)
            item.setToolTip(text)
            item.setData(Qt.AccessibleTextRole, text)
        self.viewport().update()

    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item and event.button() in (Qt.LeftButton, Qt.RightButton):
            self.setCurrentItem(item)
            self.choose.emit(item.data(KEY), event.button() == Qt.LeftButton)
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if self.currentItem() and event.key() in (Qt.Key_Space, Qt.Key_Delete):
            self.choose.emit(self.currentItem().data(KEY), event.key() == Qt.Key_Space)
            return
        super().keyPressEvent(event)


class Rows(QStyledItemDelegate):
    def __init__(self, tree):
        super().__init__(tree)
        self.tree = tree

    def sizeHint(self, option, index):
        return QSize(100, 64 if index.data(KEY) else 36)

    def paint(self, painter, opt, index):
        owner, right = self.tree.owner, self.tree.right
        paper, ink, muted, border, soft, accent, amber, hover, warm = owner.colors
        key = index.data(KEY)
        rect = opt.rect
        x, y, end = rect.left()+13, rect.top(), rect.right()
        painter.save()
        painter.setClipRect(rect)
        painter.setRenderHint(QPainter.Antialiasing)
        selected = opt.state & QStyle.State_Selected
        painter.fillRect(rect, soft if selected else hover if opt.state & QStyle.State_MouseOver else paper)
        if selected:
            painter.fillRect(rect.x(), y, 3, rect.height(), accent)

        def text(box, value, color, size=12, bold=False, align=LEFT):
            font = QFont("Segoe UI")
            font.setPixelSize(size)
            if bold:
                font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(box, align, painter.fontMetrics().elidedText(value, Qt.ElideRight, box.width()))

        if not key:
            text(rect.adjusted(6, 0, -6, 0), index.data(), accent, 12, True)
            painter.restore()
            return
        mod = owner.mod(key)
        disabled = key in owner.off
        included = key in owner.positions
        missing = mod.get("missing")
        if right:
            text(QRect(x-5, y, 30, 64), str(owner.positions[key]), muted, align=CENTER)
            x += 34
        pic = QRect(x, y+11, 42, 42)
        mask = QPainterPath()
        mask.addRoundedRect(pic.toRectF(), 6, 6)
        painter.save()
        painter.setClipPath(mask)
        if right and disabled:
            painter.setOpacity(0.45)
        painter.drawPixmap(pic, thumbnail(owner.manager.lib.thumbs.get(key)))
        painter.restore()
        x += 54
        behind = mod.get("behind")
        status = f"{behind} behind" if behind is not None else "Unknown"
        color = amber if matches_update_filter(mod, owner.manager.prefs, owner.latest) is False else muted
        detail = ""
        if right:
            if disabled:
                detail = "Disabled"
            elif key in owner.hits:
                detail = f"{owner.hits[key]} shared"
            stop = end-84
        else:
            stop = end-49
            if disabled:
                detail = "Disabled"
        check = mod.get("hook_status")
        hook_text = mod.get("hook_label", "RPK dates unknown")
        label_box = QRect(stop-135, y+32, 135, 22)
        painter.setPen(Qt.NoPen)
        painter.setBrush(warm if check == "stale" else soft if check == "current" else Qt.NoBrush)
        painter.drawRoundedRect(label_box, 5, 5)
        text(label_box,hook_text,amber if check == "stale" else accent if check == "current" else muted,12,True,CENTER)
        text(QRect(stop-135,y+9,135,21),status,color,12,False,CENTER)
        stop -= 142
        info = ("Local  ·  " if mod.get("local") else "") + mod.get("uploader","") + "  ·  " + stamp(mod.get("updated"))
        text(QRect(x,y+10,stop-x,22), mod["name"], muted if disabled and right else ink, 14, True)
        if detail:
            detail_width = 59
            text(QRect(x,y+33,detail_width,20), detail, muted if disabled else amber,12,True)
            x += detail_width
        text(QRect(x,y+33,stop-x,20), "Missing on disk" if missing else info, amber if missing else muted)
        if right:
            cx = end-64
            painter.setPen(QPen(muted, 1.5) if disabled else Qt.NoPen)
            painter.setBrush(paper if disabled else QColor("#207557"))
            painter.drawRoundedRect(QRect(cx-9,y+23,18,18),4,4)
            if not disabled:
                painter.setPen(QPen(QColor("white"), 1.8))
                painter.drawLine(cx-5,y+32,cx-1,y+36)
                painter.drawLine(cx-1,y+36,cx+5,y+28)
        else:
            painter.setPen(QPen(border, 1) if not included else Qt.NoPen)
            painter.setBrush(soft if included else paper)
            painter.drawRoundedRect(QRect(end-39,y+18,28,28),6,6)
        text(QRect(end-40,y+14,30,35), "×" if right else "✓" if included else "+",
             muted if right or missing else accent, 19, False, CENTER)
        painter.setPen(border)
        painter.drawLine(rect.left()+12, rect.bottom(), end-12, rect.bottom())
        painter.restore()


class ModList(QTreeWidget):
    action = Signal(str, str)

    def __init__(self, owner, right=False):
        super().__init__()
        self.owner, self.right = owner, right
        self.setObjectName("mods")
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setIndentation(18)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setItemDelegate(Rows(self))
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.popup)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setExpandsOnDoubleClick(False)

    def populate(self, groups):
        scroll = self.verticalScrollBar().value()
        current = self.currentItem()
        focus = current.data(0, KEY) if current else None
        expanded = {self.topLevelItem(i).data(0, KEY+1) for i in range(self.topLevelItemCount())
                    if self.topLevelItem(i).isExpanded()}
        self.setUpdatesEnabled(False)
        self.clear()
        self.setRootIsDecorated(None not in groups)
        for group, ids in groups.items():
            parent = self
            if group:
                parent = QTreeWidgetItem(self, [f"{group}   ·   {len(ids)}"])
                parent.setData(0, KEY+1, group)
                parent.setExpanded(group in expanded)
            for key in ids:
                name = self.owner.mod(key)["name"]
                item = QTreeWidgetItem(parent, [name])
                item.setData(0, KEY, key)
                item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)
                if focus == key and (not group or group in expanded):
                    self.setCurrentItem(item)
        self.setUpdatesEnabled(True)
        self.verticalScrollBar().setValue(scroll)

    def zone(self, point):
        offset = self.viewport().width()-point.x()
        if offset < 46:
            return "remove" if self.right else "add"
        if self.right and offset < 86:
            return "toggle"
        return "details"

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        point = event.position().toPoint()
        item = self.itemAt(point)
        if item and (key := item.data(0, KEY)):
            op = self.zone(point)
            item.setToolTip(0, {"remove":"Remove from playlist", "toggle":"Enable or disable",
                                "add":"Remove from playlist" if key in self.owner.positions else "Add to playlist",
                                "details":item.text(0) + "\nDouble-click for details · Right-click for options"}[op])
            self.viewport().setCursor(Qt.PointingHandCursor if op != "details" else Qt.ArrowCursor)

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        item = self.itemAt(pos)
        op = self.zone(pos)
        if item and event.button() == Qt.LeftButton:
            if not (key := item.data(0, KEY)):
                item.setExpanded(not item.isExpanded())
                return
            if op != "details":
                self.action.emit(op, key)
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item and (key := item.data(0, KEY)):
            if self.zone(event.position().toPoint()) == "details":
                self.action.emit("details", key)

    def keyPressEvent(self, event):
        item = self.currentItem()
        if item and (key := item.data(0, KEY)):
            op = {Qt.Key_Return:"details", Qt.Key_Enter:"details", Qt.Key_Space:"toggle" if self.right else "add"}.get(event.key())
            if self.right:
                if event.key() == Qt.Key_Delete:
                    op = "remove"
                if event.modifiers() & Qt.AltModifier:
                    op = {Qt.Key_Up:"up", Qt.Key_Down:"down"}.get(event.key())
            if op:
                self.action.emit(op, key)
                return
        super().keyPressEvent(event)

    def popup(self, point):
        item = self.itemAt(point)
        if item and (key := item.data(0, KEY)):
            self.owner.context(key, self.viewport().mapToGlobal(point))

    def dropEvent(self, event):
        source = self.currentItem()
        if event.source() is not self or not source or not self.right:
            event.ignore()
            return
        key = source.data(0, KEY)
        target = self.itemAt(event.position().toPoint())
        dest = self.indexOfTopLevelItem(target) if target else self.topLevelItemCount()
        if target and event.position().y() > self.visualItemRect(target).center().y():
            dest += 1
        if dest > self.indexOfTopLevelItem(source):
            dest -= 1
        # The manager owns the order. Prevent Qt from deleting a second copy.
        event.ignore()
        self.owner.move_mod(key, dest)

