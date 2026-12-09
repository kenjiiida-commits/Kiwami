"""名前・属性・日時を変えるための小さなダイアログ。"""

import os

from PySide6.QtCore import QDateTime, Qt
from PySide6.QtGui import QColor, QRegularExpressionValidator
from PySide6.QtCore import QRegularExpression
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QWidget,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from .detect import split_name
from .fileops import check_name, format_mode

NS = 1_000_000_000


class RenameDialog(QDialog):
    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("名前の変更")
        self.folder = os.path.dirname(path)
        self.old_name = os.path.basename(path)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("新しい名前："))
        self.edit = QLineEdit(self.old_name)
        self.edit.setMinimumWidth(360)
        layout.addWidget(self.edit)
        self.error = QLabel("")
        self.error.setStyleSheet("color: #c62828;")
        self.error.setTextFormat(Qt.PlainText)
        layout.addWidget(self.error)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("変更")
        self.buttons.button(QDialogButtonBox.Cancel).setText("やめる")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.edit.textChanged.connect(self._validate)
        # 拡張子より前だけを選んでおく（すぐ打ち直せるように）
        stem, ext = split_name(self.old_name)
        self.edit.setSelection(0, len(stem) if ext else len(self.old_name))
        self._validate(self.old_name)

    def _validate(self, text):
        reason = check_name(text)
        if not reason and text != self.old_name:
            target = os.path.join(self.folder, text)
            if os.path.lexists(target) and text.lower() != self.old_name.lower():
                reason = "同じ名前のファイルがすでにあります"
        self.error.setText(reason)
        ok = not reason and text != self.old_name
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok)

    def new_name(self):
        return self.edit.text()


class ModeDialog(QDialog):
    """属性（パーミッション）を、チェックボックスか数字（644 など）で変える。"""

    WHO = [("所有者", 6), ("グループ", 3), ("その他", 0)]
    WHAT = [("読み取り", 4), ("書き込み", 2), ("実行", 1)]

    def __init__(self, info, parent=None, count=1):
        super().__init__(parent)
        self.setWindowTitle("属性の変更")
        self._updating = False
        layout = QVBoxLayout(self)
        title = QLabel(info.name if count == 1 else f"選んだ {count} 個をまとめて変更（最初の「{info.name}」の値を表示）")
        title.setWordWrap(True)
        title.setTextFormat(Qt.PlainText)
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)
        owner = QLabel(f"所有者：{info.owner}　グループ：{info.group}")
        owner.setTextFormat(Qt.PlainText)
        layout.addWidget(owner)

        grid = QGridLayout()
        what_labels = self.WHAT
        if info.kind == "dir":
            # フォルダーの「実行」は「中に入れる」という意味
            what_labels = [("一覧を見る", 4), ("中身を変える", 2), ("中に入る", 1)]
        for col, (label, _) in enumerate(what_labels, start=1):
            grid.addWidget(QLabel(label), 0, col, Qt.AlignCenter)
        self.boxes = {}
        for row, (who, shift) in enumerate(self.WHO, start=1):
            grid.addWidget(QLabel(who), row, 0)
            for col, (_, bit) in enumerate(self.WHAT, start=1):
                box = QCheckBox()
                box.setChecked(bool(info.mode & (bit << shift)))
                box.toggled.connect(self._boxes_changed)
                grid.addWidget(box, row, col, Qt.AlignCenter)
                self.boxes[(shift, bit)] = box
        layout.addLayout(grid)

        number_row = QHBoxLayout()
        number_row.addWidget(QLabel("数字で："))
        self.number = QLineEdit(f"{info.mode & 0o777:03o}")
        self.number.setMaxLength(3)
        self.number.setFixedWidth(60)
        self.number.setValidator(QRegularExpressionValidator(QRegularExpression("[0-7]{0,3}")))
        self.number.textEdited.connect(self._number_changed)
        number_row.addWidget(self.number)
        self.preview = QLabel(format_mode(info.mode))
        number_row.addWidget(self.preview)
        number_row.addStretch(1)
        layout.addLayout(number_row)

        note = QLabel("※ 自分が所有者でないファイルは変更できないことがあります")
        note.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("変更")
        buttons.button(QDialogButtonBox.Cancel).setText("やめる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def mode(self):
        value = 0
        for (shift, bit), box in self.boxes.items():
            if box.isChecked():
                value |= bit << shift
        return value

    def _boxes_changed(self):
        if self._updating:
            return
        m = self.mode()
        self.number.setText(f"{m:03o}")
        self.preview.setText(format_mode(m))

    def _number_changed(self, text):
        if len(text) != 3:
            return
        m = int(text, 8)
        self._updating = True
        for (shift, bit), box in self.boxes.items():
            box.setChecked(bool(m & (bit << shift)))
        self._updating = False
        self.preview.setText(format_mode(m))


class _TimeRow:
    def __init__(self, grid, row, label, ns):
        self.original_ns = ns
        grid.addWidget(QLabel(label), row, 0)
        self.edit = QDateTimeEdit()
        self.edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.edit.setCalendarPopup(True)
        self.original = QDateTime.fromSecsSinceEpoch(ns // NS)
        self.edit.setDateTime(self.original)
        grid.addWidget(self.edit, row, 1)
        now_button = QPushButton("今")
        now_button.setToolTip("今の日時にする")
        now_button.clicked.connect(lambda: self.edit.setDateTime(QDateTime.currentDateTime()))
        grid.addWidget(now_button, row, 2)

    def value_ns(self):
        # 触っていなければ、秒より細かい部分も含めて元のまま
        if self.edit.dateTime() == self.original:
            return self.original_ns
        return self.edit.dateTime().toSecsSinceEpoch() * NS


class TimesDialog(QDialog):
    def __init__(self, info, atime_ns, mtime_ns, parent=None, count=1):
        super().__init__(parent)
        self.setWindowTitle("日時の変更")
        layout = QVBoxLayout(self)
        title = QLabel(info.name if count == 1 else
                       f"選んだ {count} 個をまとめて変更（最初の「{info.name}」の値を表示。"
                       "触らなかった方の日時は、それぞれのファイルのまま）")
        title.setWordWrap(True)
        title.setTextFormat(Qt.PlainText)
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)
        grid = QGridLayout()
        self.mtime = _TimeRow(grid, 0, "更新日時", mtime_ns)
        self.atime = _TimeRow(grid, 1, "アクセス日時", atime_ns)
        layout.addLayout(grid)
        same = QPushButton("アクセス日時を更新日時と同じにする")
        same.clicked.connect(lambda: self.atime.edit.setDateTime(self.mtime.edit.dateTime()))
        layout.addWidget(same)
        note = QLabel("※ 作成日時は Linux の仕組み上、変更できません")
        note.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("変更")
        buttons.button(QDialogButtonBox.Cancel).setText("やめる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def times_ns(self):
        return self.atime.value_ns(), self.mtime.value_ns()

    def changed_ns(self):
        """変えた方だけ値を返し、触らなかった方は None。"""
        a, m = self.times_ns()
        return (None if a == self.atime.original_ns else a,
                None if m == self.mtime.original_ns else m)


# ------------------------------------------------------------------ 圧縮・解凍

class PasswordDialog(QDialog):
    """解凍のときのパスワード入力。"""

    def __init__(self, archive_name, wrong=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("パスワード")
        layout = QVBoxLayout(self)
        title = QLabel(f"「{archive_name}」はパスワード付きです。")
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        layout.addWidget(title)
        if wrong:
            warn = QLabel("パスワードが違います。もう一度入力してください。")
            warn.setStyleSheet("color: #c62828;")
            layout.addWidget(warn)
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.Password)
        self.edit.setMinimumWidth(300)
        layout.addWidget(self.edit)
        show = QCheckBox("パスワードを表示する")
        show.toggled.connect(lambda on: self.edit.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        layout.addWidget(show)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("解凍")
        buttons.button(QDialogButtonBox.Cancel).setText("やめる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setEnabled(False)
        self.edit.textChanged.connect(lambda t: self.ok.setEnabled(bool(t)))

    def password(self):
        return self.edit.text()


class CompressDialog(QDialog):
    """形式・名前・パスワードを決めて圧縮する。"""

    def __init__(self, paths, parent=None):
        from . import packer  # 循環を避けるためここで読む

        super().__init__(parent)
        self.packer = packer
        self.paths = paths
        self.setWindowTitle("圧縮")
        layout = QVBoxLayout(self)
        count = QLabel(
            f"{os.path.basename(paths[0].rstrip('/'))} をまとめます" if len(paths) == 1
            else f"選んだ {len(paths)} 個をまとめます"
        )
        count.setTextFormat(Qt.PlainText)
        count.setStyleSheet("font-weight: bold;")
        layout.addWidget(count)

        grid = QGridLayout()
        grid.addWidget(QLabel("形式："), 0, 0)
        self.fmt = QComboBox()
        for key, (label, _, _) in packer.FORMATS.items():
            self.fmt.addItem(label, key)
        grid.addWidget(self.fmt, 0, 1)
        grid.addWidget(QLabel("ファイル名："), 1, 0)
        self.name = QLineEdit()
        self.name.setMinimumWidth(320)
        grid.addWidget(self.name, 1, 1)
        grid.addWidget(QLabel("保存先："), 2, 0)
        dest_row = QHBoxLayout()
        self.dest = QLineEdit(os.path.dirname(os.path.abspath(paths[0].rstrip("/"))))
        dest_row.addWidget(self.dest, 1)
        choose = QPushButton("選ぶ…")
        choose.clicked.connect(self._choose_dest)
        dest_row.addWidget(choose)
        grid.addLayout(dest_row, 2, 1)
        grid.addWidget(QLabel("入れる種類："), 3, 0)
        kind_row = QHBoxLayout()
        self.kind = QComboBox()
        for key, (label, _) in packer.KINDS.items():
            self.kind.addItem(label, key)
        kind_row.addWidget(self.kind)
        self.custom_exts = QLineEdit()
        self.custom_exts.setPlaceholderText("例：jpg, png, heic")
        kind_row.addWidget(self.custom_exts, 1)
        grid.addLayout(kind_row, 3, 1)
        layout.addLayout(grid)
        base = packer.common_base(paths)
        folders = {os.path.dirname(os.path.abspath(p.rstrip("/"))) for p in paths}
        hint = "同じ名前があれば番号を付けます。"
        if len(folders) > 1:
            hint = (f"違うフォルダーのものは、「{base}」から下の元のフォルダー構成のまま入れます。" + hint)
        where = QLabel(hint)
        where.setTextFormat(Qt.PlainText)
        where.setWordWrap(True)
        where.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(where)
        self.summary = QLabel("")
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.use_pw = QCheckBox("パスワードを付ける")
        layout.addWidget(self.use_pw)
        self.pw_box = QWidget()
        pw = QGridLayout(self.pw_box)
        pw.setContentsMargins(20, 0, 0, 0)
        pw.addWidget(QLabel("パスワード："), 0, 0)
        self.pw1 = QLineEdit()
        self.pw1.setEchoMode(QLineEdit.Password)
        pw.addWidget(self.pw1, 0, 1)
        pw.addWidget(QLabel("もう一度："), 1, 0)
        self.pw2 = QLineEdit()
        self.pw2.setEchoMode(QLineEdit.Password)
        pw.addWidget(self.pw2, 1, 1)
        self.show_pw = QCheckBox("パスワードを表示する")
        self.show_pw.toggled.connect(self._toggle_show)
        pw.addWidget(self.show_pw, 2, 1)
        self.zip_method_label = QLabel("暗号の方式：")
        pw.addWidget(self.zip_method_label, 3, 0)
        self.zip_method = QComboBox()
        self.zip_method.addItem("AES-256（安全。Windows の標準機能では開けず、7-Zip などが必要）", False)
        self.zip_method.addItem("ZipCrypto（Windows の標準機能で開ける。ただし破られやすい）", True)
        pw.addWidget(self.zip_method, 3, 1)
        self.hide_names = QCheckBox("ファイル名も隠す（パスワードなしでは中身の一覧も見えない）")
        pw.addWidget(self.hide_names, 4, 1)
        layout.addWidget(self.pw_box)

        self.error = QLabel("")
        self.error.setTextFormat(Qt.PlainText)
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color: #c62828;")
        layout.addWidget(self.error)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("圧縮")
        buttons.button(QDialogButtonBox.Cancel).setText("やめる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._name_edited = False
        self.name.textEdited.connect(lambda _: setattr(self, "_name_edited", True))
        self.fmt.currentIndexChanged.connect(self._format_changed)
        for w in (self.name, self.pw1, self.pw2):
            w.textChanged.connect(self._validate)
        self.use_pw.toggled.connect(self._update_pw)
        self.dest.textChanged.connect(self._validate)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.custom_exts.textChanged.connect(self._kind_changed)
        self._count_gen = 0
        self._counted = None  # (数, 大きさ) 。数え終わるまで None
        from PySide6.QtCore import QObject, QTimer, Signal

        class _Bridge(QObject):
            done = Signal(int, int, int)  # 世代, 数, 大きさ

        self._bridge = _Bridge()
        self._bridge.done.connect(self._counted_done)
        self._count_timer = QTimer(self)
        self._count_timer.setSingleShot(True)
        self._count_timer.setInterval(300)
        self._count_timer.timeout.connect(self._start_count)
        self._format_changed()
        self._kind_changed()

    def _choose_dest(self):
        from PySide6.QtWidgets import QFileDialog

        folder = QFileDialog.getExistingDirectory(self, "保存先のフォルダーを選ぶ", self.dest.text())
        if folder:
            self.dest.setText(folder)

    def exts(self):
        return self.packer.kind_exts(self.kind.currentData(), self.custom_exts.text())

    def _kind_changed(self):
        self.custom_exts.setVisible(self.kind.currentData() == "custom")
        self._counted = None
        self.summary.setText("入るものを数えています…")
        self._count_timer.start()
        self._validate()

    def _start_count(self):
        import threading

        self._count_gen += 1
        gen, paths, exts = self._count_gen, list(self.paths), self.exts()
        bridge = self._bridge

        def work():
            try:
                count, total = self.packer.summarize(paths, exts)
            except Exception:
                count, total = -1, 0
            try:
                bridge.done.emit(gen, count, total)
            except RuntimeError:
                pass  # 数え終わる前に窓が閉じられた

        threading.Thread(target=work, daemon=True).start()

    def _counted_done(self, gen, count, total):
        if gen != self._count_gen:
            return  # 古い数え直しの結果
        from .detect import format_size

        self._counted = (count, total)
        if count < 0:
            self.summary.setText("入るものを数えられませんでした")
        else:
            label = self.kind.currentText() if self.kind.currentData() != "all" else "ファイル"
            self.summary.setText(f"入るもの：{label} {count:,} 個・合計 {format_size(total)}")
        self._validate()

    def _toggle_show(self, on):
        mode = QLineEdit.Normal if on else QLineEdit.Password
        self.pw1.setEchoMode(mode)
        self.pw2.setEchoMode(mode)

    def _format_changed(self):
        key = self.fmt.currentData()
        ext = self.packer.FORMATS[key][1]
        if not self._name_edited:
            self.name.setText(self.packer.default_archive_name(self.paths, key))
        else:
            # 自分で付けた名前は残し、拡張子だけ付け替える
            stem = self.name.text()
            for k in self.packer.FORMATS.values():
                if stem.lower().endswith("." + k[1]):
                    stem = stem[: -len(k[1]) - 1]
                    break
            self.name.setText(f"{stem}.{ext}")
        can_pw = self.packer.FORMATS[key][2]
        self.use_pw.setEnabled(can_pw)
        if not can_pw:
            self.use_pw.setChecked(False)
        self.use_pw.setToolTip("" if can_pw else "この形式はパスワードを付けられません（zip か 7z を選んでください）")
        self._update_pw()

    def _update_pw(self):
        key = self.fmt.currentData()
        self.pw_box.setVisible(self.use_pw.isChecked())
        self.zip_method_label.setVisible(key == "zip")
        self.zip_method.setVisible(key == "zip")
        self.hide_names.setVisible(key == "7z")
        self._validate()
        self.adjustSize()

    def _validate(self):
        from .fileops import check_name

        reason = check_name(self.name.text())
        if not reason and not os.path.isdir(self.dest.text()):
            reason = "保存先のフォルダーが見つかりません"
        if not reason and self.kind.currentData() == "custom" and not self.exts():
            reason = "入れる拡張子を書いてください（例：jpg, png）"
        if not reason and self._counted is not None and self._counted[0] == 0:
            reason = "選んだ種類のファイルが見つかりません"
        if not reason and self.use_pw.isChecked():
            p1, p2 = self.pw1.text(), self.pw2.text()
            if not p1:
                reason = "パスワードを入力してください"
            elif p1 != p2:
                reason = "2つのパスワードが一致しません"
            elif self.fmt.currentData() == "zip":
                reason = self.packer.zip_password_problem(p1)
        self.error.setText(reason)
        self.ok.setEnabled(not reason)

    def options(self):
        use = self.use_pw.isChecked()
        return {
            "name": self.name.text(),
            "fmt": self.fmt.currentData(),
            "password": self.pw1.text() if use else None,
            "zip_crypto": bool(self.zip_method.currentData()) if use else False,
            "hide_names": self.hide_names.isChecked() if use else False,
            "dest": self.dest.text(),
            "exts": self.exts(),
        }


# ------------------------------------------------------------------ まとめて直す

class BulkFixDialog(QDialog):
    """拡張子をまとめて直す前に、変更の一覧を見せて確かめてもらう。"""

    def __init__(self, plan, parent=None):
        """plan: [(パス, 今の名前, 新しい名前, 中身の種類, はじめにチェックするか), ...]"""
        from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

        super().__init__(parent)
        self.setWindowTitle("拡張子をまとめて直す")
        self.resize(640, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"次の {len(plan)} 個の拡張子を直せます。直すものにチェックを付けてください。"))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["今の名前", "新しい名前", "中身"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 220)
        self.tree.setColumnWidth(1, 220)
        for path, old, new, kind, checked in plan:
            item = QTreeWidgetItem([old, new, kind])
            item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
            item.setData(0, Qt.UserRole, path)
            item.setToolTip(0, path)
            self.tree.addTopLevelItem(item)
        layout.addWidget(self.tree, 1)
        note = QLabel("※ 同じ名前のファイルがすでにあるものは変更しません。あとで「元に戻す」でまとめて戻せます。")
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("直す")
        buttons.button(QDialogButtonBox.Cancel).setText("やめる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.tree.itemChanged.connect(lambda *_: self.ok.setEnabled(bool(self.chosen())))
        self.ok.setEnabled(bool(self.chosen()))

    def chosen(self):
        result = []
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item.checkState(0) == Qt.Checked:
                result.append(item.data(0, Qt.UserRole))
        return result


# ------------------------------------------------------------------ 履歴

class HistoryDialog(QDialog):
    """最近扱ったファイルの一覧。選んだものを小窓の一覧に呼び戻せる。"""

    def __init__(self, recent, keep_history, parent=None):
        import time as _time

        from PySide6.QtWidgets import QAbstractItemView, QTreeWidget, QTreeWidgetItem

        super().__init__(parent)
        self.recent = recent
        self.setWindowTitle("履歴")
        self.resize(640, 460)
        layout = QVBoxLayout(self)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["名前", "場所", "扱った日時"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setColumnWidth(0, 200)
        self.tree.setColumnWidth(1, 260)
        for e in recent.entries:
            path = e["path"]
            exists = os.path.lexists(path)
            item = QTreeWidgetItem([
                os.path.basename(path.rstrip("/")) or path,
                os.path.dirname(path.rstrip("/")),
                _time.strftime("%Y-%m-%d %H:%M", _time.localtime(e["time"])) + ("" if exists else "（見つかりません）"),
            ])
            item.setData(0, Qt.UserRole, path)
            item.setToolTip(0, path)
            if not exists:
                for col in range(3):
                    item.setForeground(col, self.palette().placeholderText())
            self.tree.addTopLevelItem(item)
        self.tree.itemDoubleClicked.connect(lambda *_: self.accept())
        layout.addWidget(self.tree, 1)
        if not recent.entries:
            layout.addWidget(QLabel("履歴はまだありません。"))

        row = QHBoxLayout()
        remove = QPushButton("履歴から外す")
        remove.clicked.connect(self._remove_selected)
        clear = QPushButton("すべて消す")
        clear.clicked.connect(self._clear)
        row.addWidget(remove)
        row.addWidget(clear)
        row.addStretch(1)
        self.keep = QCheckBox("履歴を残す")
        self.keep.setChecked(keep_history)
        row.addWidget(self.keep)
        layout.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Close)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("一覧に追加")
        buttons.button(QDialogButtonBox.Close).setText("閉じる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.tree.itemSelectionChanged.connect(self._update)
        self._update()

    def _update(self):
        self.ok.setEnabled(bool(self.tree.selectedItems()))

    def _remove_selected(self):
        paths = [i.data(0, Qt.UserRole) for i in self.tree.selectedItems()]
        self.recent.remove(paths)
        for item in self.tree.selectedItems():
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))

    def _clear(self):
        self.recent.clear()
        self.tree.clear()

    def selected_paths(self):
        return [i.data(0, Qt.UserRole) for i in self.tree.selectedItems()
                if os.path.lexists(i.data(0, Qt.UserRole))]

    def keep_history(self):
        return self.keep.isChecked()


# ------------------------------------------------------------------ このソフトについて

def about_text():
    from . import APP_NAME, __version__

    return (
        f"<h3>{APP_NAME}（Kiwami） Ver.{__version__}</h3>"
        "<p>小さな窓にファイルをドロップするだけで、中身の本当の種類を見分けたり、"
        "名前・属性・日時の変更、中身の表示、圧縮・解凍ができる Ubuntu 用ソフトです。</p>"
        "<p>Windows 用のフリーソフト「極窓」（NTSOFT）の使い心地を目標にした、"
        "別の作者による新しいソフトです。元の極窓とは関係ありません。</p>"
        "<p>作者：飯田顕治<br>ライセンス：MIT<br>"
        "<a href='https://github.com/kenjiiida-commits/Kiwami'>https://github.com/kenjiiida-commits/Kiwami</a></p>"
    )


# ------------------------------------------------------------------ まとめてリネーム

class BulkRenameDialog(QDialog):
    """やり方を選ぶと、変更前後の一覧がその場で変わる。「変更」で self.plan のとおりに変える。"""

    MODES = [
        ("number", "連番（写真_001、写真_002 …）"),
        ("replace", "文字の置き換え"),
        ("affix", "前後に文字を付け足す"),
        ("date", "撮影日時で名前を付ける"),
        ("random", "ランダムな名前"),
    ]

    def __init__(self, paths, parent=None):
        import re as _re

        from PySide6.QtWidgets import QSpinBox, QStackedWidget, QTreeWidget

        from . import mediainfo, renamer
        from .detect import split_name

        super().__init__(parent)
        self.renamer = renamer
        self.paths = paths
        self.plan = []
        self._taken_cache = {}
        self._media = mediainfo
        self._rng_seed = 0
        self.setWindowTitle("まとめてリネーム")
        self.resize(780, 620)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"{len(paths)} 個の名前をまとめて変えます。"))

        top = QHBoxLayout()
        top.addWidget(QLabel("やり方："))
        self.mode = QComboBox()
        for key, label in self.MODES:
            self.mode.addItem(label, key)
        top.addWidget(self.mode, 1)
        layout.addLayout(top)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        def page():
            w = QWidget()
            g = QGridLayout(w)
            g.setContentsMargins(0, 4, 0, 4)
            g.setColumnStretch(0, 0)
            g.setColumnStretch(1, 1)
            g.setColumnStretch(3, 1)
            g.setAlignment(Qt.AlignTop)
            self.stack.addWidget(w)
            return g

        # 連番
        first_stem = split_name(os.path.basename(paths[0].rstrip("/")))[0] if paths else ""
        guess = _re.sub(r"[\s_\-.]*\d+$", "", first_stem) or "ファイル"
        g = page()
        g.addWidget(QLabel("名前："), 0, 0)
        self.base = QLineEdit(guess)
        g.addWidget(self.base, 0, 1, 1, 3)
        g.addWidget(QLabel("区切り："), 1, 0)
        self.sep = QLineEdit("_")
        self.sep.setMaximumWidth(60)
        g.addWidget(self.sep, 1, 1)
        self.number_first = QCheckBox("番号を前にする")
        g.addWidget(self.number_first, 1, 2, 1, 2)
        g.addWidget(QLabel("始まりの番号："), 2, 0)
        self.start = QSpinBox()
        self.start.setRange(0, 9999999)
        self.start.setValue(1)
        g.addWidget(self.start, 2, 1)
        g.addWidget(QLabel("桁数："), 2, 2)
        self.digits = QSpinBox()
        self.digits.setRange(1, 8)
        self.digits.setValue(3)
        g.addWidget(self.digits, 2, 3)
        g.addWidget(QLabel("番号を振る順："), 3, 0)
        self.order = QComboBox()
        for key, label in renamer.ORDERS.items():
            self.order.addItem(label, key)
        g.addWidget(self.order, 3, 1, 1, 3)

        # 置き換え
        g = page()
        g.addWidget(QLabel("探す文字："), 0, 0)
        self.find = QLineEdit()
        self.find.setPlaceholderText("例：IMG_")
        g.addWidget(self.find, 0, 1)
        g.addWidget(QLabel("置き換える文字："), 1, 0)
        self.repl = QLineEdit()
        self.repl.setPlaceholderText("例：旅行_　（空にすると、探す文字を消します）")
        g.addWidget(self.repl, 1, 1)
        self.case = QCheckBox("大文字と小文字を区別する")
        self.case.setChecked(True)
        g.addWidget(self.case, 2, 1)

        # 付け足し
        g = page()
        g.addWidget(QLabel("前に付ける："), 0, 0)
        self.prefix = QLineEdit()
        self.prefix.setPlaceholderText("例：2026年_")
        g.addWidget(self.prefix, 0, 1)
        g.addWidget(QLabel("後ろに付ける："), 1, 0)
        self.suffix = QLineEdit()
        self.suffix.setPlaceholderText("例：_済（拡張子の前に付きます）")
        g.addWidget(self.suffix, 1, 1)

        # 撮影日時
        g = page()
        g.addWidget(QLabel("名前の形："), 0, 0)
        self.date_fmt = QComboBox()
        for fmt, example in renamer.DATE_FORMATS:
            self.date_fmt.addItem(example, fmt)
        g.addWidget(self.date_fmt, 0, 1)
        self.fallback = QCheckBox("撮影日時が記録されていないものは、更新日時を使う")
        self.fallback.setChecked(True)
        g.addWidget(self.fallback, 1, 1)
        note = QLabel("同じ秒に撮った写真には「_2」「_3」を付けて、名前がぶつからないようにします。")
        note.setStyleSheet("color: palette(placeholder-text);")
        g.addWidget(note, 2, 1)

        # ランダム
        g = page()
        g.addWidget(QLabel("長さ："), 0, 0)
        self.length = QSpinBox()
        self.length.setRange(4, 64)
        self.length.setValue(12)
        g.addWidget(self.length, 0, 1)
        g.addWidget(QLabel("使う文字："), 1, 0)
        self.charset = QComboBox()
        for key, (label, _) in renamer.CHARSETS.items():
            self.charset.addItem(label, key)
        g.addWidget(self.charset, 1, 1)
        reroll = QPushButton("別の名前で作り直す")
        reroll.clicked.connect(self._reroll)
        g.addWidget(reroll, 2, 1)
        note = QLabel("元の名前がわからなくなるので、人に渡すときなどに使えます（「元に戻す」で戻せます）。")
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(placeholder-text);")
        g.addWidget(note, 3, 1)

        self.keep_ext = QCheckBox("拡張子はそのまま残す")
        self.keep_ext.setChecked(True)
        layout.addWidget(self.keep_ext)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["今の名前", "新しい名前", "補足"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 250)
        self.tree.setColumnWidth(1, 270)
        layout.addWidget(self.tree, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("変更")
        buttons.button(QDialogButtonBox.Cancel).setText("やめる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.mode.currentIndexChanged.connect(self._mode_changed)
        for w in (self.base, self.sep, self.find, self.repl, self.prefix, self.suffix):
            w.textChanged.connect(self._update)
        for w in (self.start, self.digits, self.length):
            w.valueChanged.connect(self._update)
        for w in (self.order, self.date_fmt, self.charset):
            w.currentIndexChanged.connect(self._update)
        for w in (self.number_first, self.case, self.fallback, self.keep_ext):
            w.toggled.connect(self._update)
        self._mode_changed()

    def _taken(self, path):
        # 撮影日時は読むのに時間がかかるので、1回だけ読んで覚えておく
        if path not in self._taken_cache:
            self._taken_cache[path] = self._media.taken_at(path)
        return self._taken_cache[path]

    def _mode_changed(self):
        self.stack.setCurrentIndex(self.mode.currentIndex())
        self._update()

    def _reroll(self):
        self._rng_seed += 1
        self._update()

    def rule(self):
        r = self.renamer
        return r.Rule(
            mode=self.mode.currentData(), keep_ext=self.keep_ext.isChecked(), order=self.order.currentData(),
            base=self.base.text(), start=self.start.value(), digits=self.digits.value(), sep=self.sep.text(),
            number_first=self.number_first.isChecked(),
            find=self.find.text(), repl=self.repl.text(), case_sensitive=self.case.isChecked(),
            prefix=self.prefix.text(), suffix=self.suffix.text(),
            date_fmt=self.date_fmt.currentData(), fallback_mtime=self.fallback.isChecked(),
            length=self.length.value(), charset=self.charset.currentData(),
        )

    def _update(self):
        from PySide6.QtWidgets import QTreeWidgetItem

        rule = self.rule()
        if rule.mode != "number":
            rule.order = "taken" if rule.mode == "date" else "list"
        import random as _random
        rng = _random.Random(f"{id(self)}-{self._rng_seed}")
        self.plan = self.renamer.make_plan(self.paths, rule, rng=rng, taken=self._taken)
        self.tree.clear()
        changes = problems = 0
        for it in self.plan:
            row = QTreeWidgetItem([it.old, it.new if not it.problem else "（変更しません）", it.problem or it.note])
            row.setToolTip(0, it.path)
            if it.problem:
                problems += 1
                for col in range(3):
                    row.setForeground(col, QColor("#c62828"))
            elif not it.changes:
                for col in range(3):
                    row.setForeground(col, self.palette().placeholderText())
                row.setText(2, "名前は変わりません")
            else:
                changes += 1
            self.tree.addTopLevelItem(row)
        text = f"変更するもの：{changes} 個"
        if problems:
            text += f"　／　赤字の {problems} 個は、理由のとおり変更しません"
        unchanged = len(self.plan) - changes - problems
        if unchanged:
            text += f"　／　名前が変わらないもの：{unchanged} 個"
        self.summary.setText(text)
        self.ok.setEnabled(changes > 0)


# ------------------------------------------------------------------ ハッシュ値

class HashDialog(QDialog):
    """ハッシュ値の表示。公開されている値を貼り付けると、合っているか確かめられる。"""

    def __init__(self, results, parent=None):
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

        from . import hashing

        super().__init__(parent)
        self.hashing = hashing
        self.results = results
        self.setWindowTitle("ハッシュ値")
        self.resize(820, 420)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("方式："))
        self.algo = QComboBox()
        for a in hashing.ALGORITHMS:
            self.algo.addItem(hashing.DISPLAY[a], a)
        top.addWidget(self.algo)
        top.addStretch(1)
        layout.addLayout(top)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["名前", "ハッシュ値"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 220)
        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        for path, value in results:
            item = QTreeWidgetItem([os.path.basename(path), ""])
            item.setToolTip(0, path)
            item.setFont(1, mono)
            self.tree.addTopLevelItem(item)
        self.tree.itemDoubleClicked.connect(lambda *_: self._copy_selected())
        layout.addWidget(self.tree, 1)

        check = QHBoxLayout()
        check.addWidget(QLabel("比べる値："))
        self.expected = QLineEdit()
        self.expected.setPlaceholderText("公開されているハッシュ値をここに貼り付けると、合っているか確かめます")
        check.addWidget(self.expected, 1)
        layout.addLayout(check)
        self.verdict = QLabel("")
        self.verdict.setTextFormat(Qt.PlainText)
        self.verdict.setWordWrap(True)
        layout.addWidget(self.verdict)

        row = QHBoxLayout()
        copy_one = QPushButton("選んだ値をコピー")
        copy_one.clicked.connect(self._copy_selected)
        copy_all = QPushButton("すべてをコピー（sha256sum などの形）")
        copy_all.clicked.connect(self._copy_all)
        row.addWidget(copy_one)
        row.addWidget(copy_all)
        row.addStretch(1)
        close = QPushButton("閉じる")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        layout.addLayout(row)

        self.algo.currentIndexChanged.connect(self._show_values)
        self.expected.textChanged.connect(self._check)
        self._show_values()
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _value(self, i):
        value = self.results[i][1]
        return value.get(self.algo.currentData(), "") if isinstance(value, dict) else ""

    def _show_values(self):
        for i, (_, value) in enumerate(self.results):
            item = self.tree.topLevelItem(i)
            if isinstance(value, dict):
                item.setText(1, value[self.algo.currentData()])
            else:
                item.setText(1, f"読めません：{value}")
                item.setForeground(1, QColor("#c62828"))
        self._check()

    def _check(self):
        text = self.expected.text()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            item.setBackground(0, self.palette().base())
            item.setBackground(1, self.palette().base())
        if not text.strip():
            self.verdict.setText("")
            return
        for i, (path, value) in enumerate(self.results):
            if not isinstance(value, dict):
                continue
            algo = self.hashing.match_hash(text, value)
            if algo:
                if algo != self.algo.currentData():
                    self.algo.blockSignals(True)
                    self.algo.setCurrentIndex(self.algo.findData(algo))
                    self.algo.blockSignals(False)
                    self._show_values_only()
                item = self.tree.topLevelItem(i)
                for col in (0, 1):
                    item.setBackground(col, QColor("#e8f5e9"))
                self.tree.setCurrentItem(item)
                self.verdict.setStyleSheet("color: #2e7d32; font-weight: bold;")
                self.verdict.setText(f"✔ 「{os.path.basename(path)}」の {self.hashing.DISPLAY[algo]} と一致しました。"
                                     "ファイルは壊れていません。")
                return
        guess = self.hashing.guess_algorithm(text)
        self.verdict.setStyleSheet("color: #c62828; font-weight: bold;")
        if not self.hashing.normalize_hash(text):
            self.verdict.setText("✖ ハッシュ値として読めません（0〜9 と a〜f の文字だけのはずです）")
        else:
            kind = f"（{self.hashing.DISPLAY[guess]} の長さです）" if guess else ""
            self.verdict.setText(f"✖ どのファイルの値とも一致しません{kind}。"
                                 "ダウンロードが途中で切れたか、別のファイルかもしれません。")

    def _show_values_only(self):
        for i, (_, value) in enumerate(self.results):
            if isinstance(value, dict):
                self.tree.topLevelItem(i).setText(1, value[self.algo.currentData()])

    def _copy_selected(self):
        from PySide6.QtGui import QGuiApplication

        item = self.tree.currentItem()
        if item is not None and item.text(1) and not item.text(1).startswith("読めません"):
            QGuiApplication.clipboard().setText(item.text(1))

    def _copy_all(self):
        from PySide6.QtGui import QGuiApplication

        lines = [f"{v[self.algo.currentData()]}  {os.path.basename(p)}"
                 for p, v in self.results if isinstance(v, dict)]
        QGuiApplication.clipboard().setText("\n".join(lines) + "\n")


# ------------------------------------------------------------------ 2つのファイルの比較

class CompareDialog(QDialog):
    MAX_TEXT = 2 * 1024 * 1024

    def __init__(self, a, b, result, texts=None, parent=None):
        """texts: 両方テキストなら (a の文字列, b の文字列)。違う行を表示する。"""
        import difflib
        import html

        from PySide6.QtWidgets import QTextBrowser

        from .detect import format_size

        super().__init__(parent)
        self.setWindowTitle("2つのファイルの比較")
        self.resize(820, 560)
        layout = QVBoxLayout(self)
        for mark, path, size in (("A", a, result.size_a), ("B", b, result.size_b)):
            label = QLabel(f"{mark}：{path}（{format_size(size)}）")
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
        verdict = QLabel()
        verdict.setTextFormat(Qt.PlainText)
        verdict.setWordWrap(True)
        if result.same:
            verdict.setStyleSheet("color: #2e7d32; font-weight: bold; font-size: 15px;")
            verdict.setText("✔ 中身はまったく同じです")
        else:
            verdict.setStyleSheet("color: #c62828; font-weight: bold; font-size: 15px;")
            where = result.first_diff
            text = f"✖ 中身が違います。最初に違うのは先頭から {where:,} バイト目（16進で {where:X}）です"
            if result.size_a != result.size_b:
                text += "。大きさも違います"
            verdict.setText(text)
        layout.addWidget(verdict)

        if texts is not None and not result.same:
            ta, tb = texts
            diff = list(difflib.unified_diff(ta.splitlines(), tb.splitlines(), "A", "B", lineterm="", n=2))
            view = QTextBrowser()
            from PySide6.QtGui import QFontDatabase
            view.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
            rows = []
            for line in diff[:5000]:
                esc = html.escape(line)
                if line.startswith("@@"):
                    rows.append(f"<div style='color:#555; background:#eeeeee'>{esc}</div>")
                elif line.startswith("+") and not line.startswith("+++"):
                    rows.append(f"<div style='background:#e8f5e9'>{esc}</div>")
                elif line.startswith("-") and not line.startswith("---"):
                    rows.append(f"<div style='background:#ffebee'>{esc}</div>")
                else:
                    rows.append(f"<div>{esc or '&nbsp;'}</div>")
            if len(diff) > 5000:
                rows.append("<div>…（多すぎるので、ここまでにしています）</div>")
            view.setHtml("<pre style='margin:0'>" + "".join(rows) + "</pre>" if rows else
                         "（行の内容は同じで、改行や文字コードだけが違うようです）")
            layout.addWidget(QLabel("違う行（赤：A だけにある行、緑：B だけにある行）："))
            layout.addWidget(view, 1)
        else:
            layout.addStretch(1)

        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText("閉じる")
        close.rejected.connect(self.reject)
        layout.addWidget(close)


# ------------------------------------------------------------------ 同じ中身のファイル

class DuplicatesDialog(QDialog):
    """同じ中身のファイルの組を見せ、チェックしたものをゴミ箱へ移す（または一覧に入れる）。"""

    def __init__(self, groups, parent=None):
        from datetime import datetime

        from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

        from .detect import format_size

        super().__init__(parent)
        self.groups = groups
        self.action = None  # ("trash" | "add", [パス])
        self.setWindowTitle("同じ中身のファイル")
        self.resize(860, 560)
        layout = QVBoxLayout(self)
        wasted = sum(g.wasted for g in groups)
        head = QLabel(f"中身がまったく同じファイルが {len(groups)} 組見つかりました。"
                      f"1つずつ残せば {format_size(wasted)} 空きます。")
        head.setWordWrap(True)
        layout.addWidget(head)
        note = QLabel("消してよいものにチェックを付けてください。ゴミ箱へ移すので、あとで戻せます。")
        note.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(note)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["場所", "更新日時"])
        self.tree.setColumnWidth(0, 620)
        self._building = True
        for n, g in enumerate(groups, 1):
            parent_item = QTreeWidgetItem([f"組 {n}：{len(g.paths)} 個・各 {format_size(g.size)}", ""])
            font = parent_item.font(0)
            font.setBold(True)
            parent_item.setFont(0, font)
            self.tree.addTopLevelItem(parent_item)
            for p in g.paths:
                try:
                    when = datetime.fromtimestamp(os.lstat(p).st_mtime).strftime("%Y-%m-%d %H:%M")
                except OSError:
                    when = ""
                child = QTreeWidgetItem([p, when])
                child.setCheckState(0, Qt.Unchecked)
                child.setData(0, Qt.UserRole, p)
                parent_item.addChild(child)
            parent_item.setExpanded(True)
        self._building = False
        self.tree.itemChanged.connect(self._update)
        layout.addWidget(self.tree, 1)

        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        row = QHBoxLayout()
        keep_old = QPushButton("1つ残して全部チェック（いちばん古いものを残す）")
        keep_old.clicked.connect(self._keep_oldest)
        clear = QPushButton("チェックを外す")
        clear.clicked.connect(lambda: self._set_all(False))
        row.addWidget(keep_old)
        row.addWidget(clear)
        row.addStretch(1)
        layout.addLayout(row)

        buttons = QHBoxLayout()
        add = QPushButton("全部を一覧に入れる")
        add.clicked.connect(self._add_to_list)
        self.trash = QPushButton("チェックしたものをゴミ箱へ…")
        self.trash.clicked.connect(self._trash)
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)
        buttons.addWidget(add)
        buttons.addStretch(1)
        buttons.addWidget(self.trash)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self._update()

    def _children(self):
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            yield group, [group.child(j) for j in range(group.childCount())]

    def _set_all(self, on):
        self._building = True
        for _, children in self._children():
            for c in children:
                c.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
        self._building = False
        self._update()

    def _keep_oldest(self):
        self._building = True
        for _, children in self._children():
            def mtime(item):
                try:
                    return os.lstat(item.data(0, Qt.UserRole)).st_mtime
                except OSError:
                    return float("inf")
            oldest = min(children, key=mtime)
            for c in children:
                c.setCheckState(0, Qt.Unchecked if c is oldest else Qt.Checked)
        self._building = False
        self._update()

    def checked(self):
        return [c.data(0, Qt.UserRole) for _, children in self._children()
                for c in children if c.checkState(0) == Qt.Checked]

    def _all_checked_groups(self):
        return [g for g, children in self._children() if all(c.checkState(0) == Qt.Checked for c in children)]

    def _update(self, *_):
        if self._building:
            return
        n = len(self.checked())
        full = self._all_checked_groups()
        if full:
            self.status.setStyleSheet("color: #c62828;")
            self.status.setText(f"組の全部にチェックが付いているところが {len(full)} 組あります。"
                                "全部消すと、その中身がなくなってしまうので、1つは残してください。")
            self.trash.setEnabled(False)
        else:
            self.status.setStyleSheet("")
            self.status.setText(f"チェックしたもの：{n} 個")
            self.trash.setEnabled(n > 0)

    def _trash(self):
        if self._all_checked_groups():
            return
        self.action = ("trash", self.checked())
        self.accept()

    def _add_to_list(self):
        self.action = ("add", [p for g in self.groups for p in g.paths])
        self.accept()


# ------------------------------------------------------------------ 文字コードの変換

class ConvertDialog(QDialog):
    """変換後の文字コード・改行を選ぶと、ファイルごとの「今 → 変換後」がその場で変わる。"""

    def __init__(self, paths, parent=None):
        from PySide6.QtWidgets import QRadioButton, QTreeWidget

        from . import convert, textenc

        super().__init__(parent)
        self.convert = convert
        self.textenc = textenc
        self.paths = paths
        self.items = []
        self.setWindowTitle("文字コードの変換")
        self.resize(820, 520)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"{len(paths)} 個のテキストの文字コード・改行を変えます。"))

        grid = QGridLayout()
        grid.addWidget(QLabel("変換後の文字コード："), 0, 0)
        self.target = QComboBox()
        for key, label in convert.TARGETS:
            self.target.addItem(label, key)
        grid.addWidget(self.target, 0, 1)
        grid.addWidget(QLabel("改行："), 1, 0)
        self.newline = QComboBox()
        for key, label in convert.NEWLINES:
            self.newline.addItem(label, key)
        self.newline.setCurrentIndex(self.newline.findData("lf"))
        grid.addWidget(self.newline, 1, 1)
        grid.addWidget(QLabel("元の文字コード："), 2, 0)
        self.source = QComboBox()
        self.source.addItem("自動で判別（おすすめ）", None)
        for enc, name in textenc.ENCODINGS:
            self.source.addItem(name, enc)
        grid.addWidget(self.source, 2, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        self.overwrite = QRadioButton("上書きする（「元に戻す」で戻せます）")
        self.overwrite.setChecked(True)
        self.save_new = QRadioButton("別のファイルとして保存する（例：メモ_utf8.txt）")
        layout.addWidget(self.overwrite)
        layout.addWidget(self.save_new)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["名前", "今", "変換後", "補足"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 220)
        self.tree.setColumnWidth(1, 200)
        self.tree.setColumnWidth(2, 160)
        layout.addWidget(self.tree, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("変換")
        buttons.button(QDialogButtonBox.Cancel).setText("やめる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for w in (self.target, self.newline, self.source):
            w.currentIndexChanged.connect(self._update)
        self.overwrite.toggled.connect(self._update)
        self._update()

    def _update(self):
        from PySide6.QtWidgets import QTreeWidgetItem

        target = self.target.currentData()
        newline = self.newline.currentData()
        self.items = self.convert.plan(self.paths, target, newline, self.source.currentData(),
                                       save_as_new=self.save_new.isChecked())
        nl_label = dict(self.convert.NEWLINES)[newline]
        self.tree.clear()
        changes = problems = 0
        for it in self.items:
            now = (f"{self.textenc.display_name(it.source)}・{it.source_newline}" if it.source else "")
            after = self.textenc.display_name(target) + ("" if newline == "keep" else f"・{nl_label.split('（')[0]}")
            note = it.problem or it.note or (f"→ {it.new_name}" if it.new_name else "")
            row = QTreeWidgetItem([os.path.basename(it.path), now, after if it.ok else "（変換しません）", note])
            row.setToolTip(0, it.path)
            row.setToolTip(3, note)
            if it.problem:
                problems += 1
                for col in range(4):
                    row.setForeground(col, QColor("#c62828"))
            elif it.note == "変わりません" and not it.new_name:
                for col in range(4):
                    row.setForeground(col, self.palette().placeholderText())
            else:
                changes += 1
            self.tree.addTopLevelItem(row)
        text = f"変換するもの：{changes} 個"
        if problems:
            text += f"　／　赤字の {problems} 個は、理由のとおり変換しません"
        self.summary.setText(text)
        self.ok.setEnabled(changes > 0)


# ------------------------------------------------------------------ 分割

class SplitDialog(QDialog):
    def __init__(self, path, parent=None):
        from PySide6.QtWidgets import QSpinBox

        from . import splitjoin
        from .detect import format_size

        super().__init__(parent)
        self.splitjoin = splitjoin
        self.format_size = format_size
        self.path = path
        self.size = os.path.getsize(path)
        self.setWindowTitle("分割")
        layout = QVBoxLayout(self)
        title = QLabel(f"{os.path.basename(path)}（{format_size(self.size)}）を分けます")
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)

        grid = QGridLayout()
        grid.addWidget(QLabel("1つの大きさ："), 0, 0)
        self.preset = QComboBox()
        for key, label, _ in splitjoin.PRESETS:
            self.preset.addItem(label, key)
        self.preset.setCurrentIndex(self.preset.findData("25mb"))
        grid.addWidget(self.preset, 0, 1)
        self.custom_mb = QSpinBox()
        self.custom_mb.setRange(1, 1024 * 1024)
        self.custom_mb.setValue(50)
        self.custom_mb.setSuffix(" MB")
        grid.addWidget(self.custom_mb, 1, 1)
        self.count = QSpinBox()
        self.count.setRange(2, 999)
        self.count.setValue(2)
        self.count.setSuffix(" 個")
        grid.addWidget(self.count, 2, 1)
        grid.addWidget(QLabel("保存先："), 3, 0)
        dest_row = QHBoxLayout()
        self.dest = QLineEdit(os.path.dirname(os.path.abspath(path)))
        dest_row.addWidget(self.dest, 1)
        choose = QPushButton("選ぶ…")
        choose.clicked.connect(self._choose)
        dest_row.addWidget(choose)
        grid.addLayout(dest_row, 3, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        self.checksum = QCheckBox("チェック用の値（.sha256）も作る（結合したときに元どおりか確かめられます）")
        self.checksum.setChecked(True)
        layout.addWidget(self.checksum)
        self.preview = QLabel()
        self.preview.setTextFormat(Qt.PlainText)
        self.preview.setWordWrap(True)
        layout.addWidget(self.preview)
        note = QLabel("できるもの：名前.001、名前.002 …（7-Zip などでも結合できる形です）")
        note.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("分割")
        buttons.button(QDialogButtonBox.Cancel).setText("やめる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.preset.currentIndexChanged.connect(self._update)
        self.custom_mb.valueChanged.connect(self._update)
        self.count.valueChanged.connect(self._update)
        self.dest.textChanged.connect(self._update)
        self._update()

    def _choose(self):
        from PySide6.QtWidgets import QFileDialog

        folder = QFileDialog.getExistingDirectory(self, "保存先のフォルダーを選ぶ", self.dest.text())
        if folder:
            self.dest.setText(folder)

    def piece_size(self):
        key = self.preset.currentData()
        if key == "custom":
            return self.custom_mb.value() * self.splitjoin.MB
        if key == "count":
            return max(1, -(-self.size // self.count.value()))
        return dict((k, v) for k, _, v in self.splitjoin.PRESETS)[key]

    def _update(self):
        key = self.preset.currentData()
        self.custom_mb.setVisible(key == "custom")
        self.count.setVisible(key == "count")
        size = self.piece_size()
        n = max(1, -(-self.size // size))
        last = self.size - size * (n - 1)
        if not os.path.isdir(self.dest.text()):
            self.preview.setStyleSheet("color: #c62828;")
            self.preview.setText("保存先のフォルダーが見つかりません")
            self.ok.setEnabled(False)
        elif n < 2:
            self.preview.setStyleSheet("color: #c62828;")
            self.preview.setText("この大きさなら1つに収まるので、分ける必要はありません")
            self.ok.setEnabled(False)
        elif n > 9999:
            self.preview.setStyleSheet("color: #c62828;")
            self.preview.setText("分ける数が多すぎます（9999 個まで）")
            self.ok.setEnabled(False)
        else:
            self.preview.setStyleSheet("")
            self.preview.setText(f"{n:,} 個に分かれます（1つ {self.format_size(size)}、"
                                 f"最後だけ {self.format_size(last)}）")
            self.ok.setEnabled(True)


# ------------------------------------------------------------------ 写真・動画の詳しい情報

class MediaInfoDialog(QDialog):
    def __init__(self, path, info, parent=None):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices, QGuiApplication

        super().__init__(parent)
        self.setWindowTitle("写真・動画の詳しい情報")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        title = QLabel(os.path.basename(path))
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)
        grid = QGridLayout()
        rows = info.rows()
        for r, (label, value) in enumerate(rows):
            grid.addWidget(QLabel(label + "："), r, 0, Qt.AlignRight | Qt.AlignTop)
            v = QLabel(value)
            v.setTextFormat(Qt.PlainText)
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(v, r, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        if not rows:
            layout.addWidget(QLabel("撮影日時やカメラなどの記録は見つかりませんでした。"))
        if info.kind == "photo" and info.taken is None and rows:
            note = QLabel("撮影日時は記録されていません（まとめてリネームでは更新日時を使えます）。")
            note.setStyleSheet("color: palette(placeholder-text);")
            note.setWordWrap(True)
            layout.addWidget(note)

        buttons = QHBoxLayout()
        if info.has_location:
            show_map = QPushButton("地理院地図で見る")
            show_map.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(info.map_url())))
            copy = QPushButton("座標をコピー")
            copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(f"{info.lat:.6f}, {info.lon:.6f}"))
            buttons.addWidget(show_map)
            buttons.addWidget(copy)
        buttons.addStretch(1)
        close = QPushButton("閉じる")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        if info.has_location:
            privacy = QLabel("※ 撮影場所が記録された写真を人に渡すと、場所も伝わります。")
            privacy.setStyleSheet("color: palette(placeholder-text);")
            privacy.setWordWrap(True)
            layout.addWidget(privacy)


# ------------------------------------------------------------------ 文書の詳しい情報

class DocInfoDialog(QDialog):
    def __init__(self, path, info, parent=None):
        from PySide6.QtGui import QGuiApplication

        super().__init__(parent)
        self.setWindowTitle("文書の詳しい情報")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        title = QLabel(os.path.basename(path))
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)
        grid = QGridLayout()
        rows = info.rows()
        for r, (label, value) in enumerate(rows):
            grid.addWidget(QLabel(label + "："), r, 0, Qt.AlignRight | Qt.AlignTop)
            v = QLabel(value)
            v.setTextFormat(Qt.PlainText)
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if label in ("パスワード", "マクロ", "暗号化"):
                v.setStyleSheet("color: #c62828;")
            grid.addWidget(v, r, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        if info.author or info.last_author or info.company:
            note = QLabel("※ 作成者や会社の名前は、文書を人に渡すとそのまま伝わります。")
            note.setStyleSheet("color: palette(placeholder-text);")
            note.setWordWrap(True)
            layout.addWidget(note)
        buttons = QHBoxLayout()
        copy = QPushButton("まとめてコピー")
        text = "\n".join(f"{k}：{v}" for k, v in rows)
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(f"{os.path.basename(path)}\n{text}"))
        buttons.addWidget(copy)
        buttons.addStretch(1)
        close = QPushButton("閉じる")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)


# ------------------------------------------------------------------ 日時を撮影日時に合わせる

class TakenTimesDialog(QDialog):
    """更新日時を撮影日時に合わせる前に、変わる日時の一覧を見せる。"""

    def __init__(self, plan, parent=None):
        """plan: [(パス, 今の更新日時, 撮影日時 or None)]"""
        from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

        super().__init__(parent)
        self.setWindowTitle("日時を撮影日時に合わせる")
        self.resize(660, 440)
        layout = QVBoxLayout(self)
        changes = [p for p in plan if p[2] is not None and p[1].replace(microsecond=0) != p[2]]
        same = [p for p in plan if p[2] is not None and p[1].replace(microsecond=0) == p[2]]
        missing = [p for p in plan if p[2] is None]
        head = f"{len(changes)} 個の更新日時を、撮影日時（動画は作成日時）に合わせます。"
        if not changes:
            head = "合わせるものはありません。"
        layout.addWidget(QLabel(head))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["名前", "今の更新日時", "撮影日時（合わせる日時）"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 240)
        self.tree.setColumnWidth(1, 170)
        gray = QColor("#888888")
        for path, current, taken in changes + same + missing:
            if taken is None:
                new = "記録なし（そのまま）"
            elif current.replace(microsecond=0) == taken:
                new = "同じ（そのまま）"
            else:
                new = taken.strftime("%Y-%m-%d %H:%M:%S")
            item = QTreeWidgetItem([os.path.basename(path), current.strftime("%Y-%m-%d %H:%M:%S"), new])
            item.setToolTip(0, path)
            if taken is None or current.replace(microsecond=0) == taken:
                for c in range(3):
                    item.setForeground(c, gray)
            self.tree.addTopLevelItem(item)
        layout.addWidget(self.tree, 1)
        notes = []
        if missing:
            notes.append(f"撮影日時の記録がない {len(missing)} 個は、そのままにします。")
        notes.append("アクセス日時は変えません。あとで「元に戻す」でまとめて戻せます。")
        note = QLabel("\n".join(notes))
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok = buttons.button(QDialogButtonBox.Ok)
        ok.setText("合わせる")
        ok.setEnabled(bool(changes))
        buttons.button(QDialogButtonBox.Cancel).setText("やめる" if changes else "閉じる")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.changes = changes


# ------------------------------------------------------------------ フォルダーの中身の集計

class FolderStatsDialog(QDialog):
    """集計の結果。選んだものを小窓の一覧に入れられる（self.chosen にパスが入る）。"""

    def __init__(self, stats, size_fmt, parent=None):
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QProgressBar, QTreeWidget, QTreeWidgetItem

        from .folderstats import report_text

        super().__init__(parent)
        self.stats = stats
        self.chosen = []
        self.chosen_label = ""
        self.setWindowTitle("フォルダーの中身の集計")
        self.resize(660, 600)
        layout = QVBoxLayout(self)
        title = QLabel(stats.folder)
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)
        head = f"ファイル {stats.files:,} 個・フォルダー {stats.dirs:,} 個・合計 {size_fmt(stats.total)}"
        if stats.stopped:
            head += "（途中までの集計）"
        layout.addWidget(QLabel(head))

        # 種類ごと
        self.cats = QTreeWidget()
        self.cats.setHeaderLabels(["種類", "個数", "容量", "割合"])
        self.cats.setRootIsDecorated(False)
        self.cats.setColumnWidth(0, 220)
        self.cats.setColumnWidth(1, 90)
        self.cats.setColumnWidth(2, 110)
        for key, name, count, size, share in stats.rows():
            item = QTreeWidgetItem([name, f"{count:,} 個", size_fmt(size), ""])
            item.setData(0, Qt.UserRole, key)
            item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            item.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            self.cats.addTopLevelItem(item)
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(int(share * 1000))
            bar.setFormat(f"{share * 100:.1f}%")
            bar.setMaximumHeight(18)
            self.cats.setItemWidget(item, 3, bar)
        height = 36 + 26 * len(stats.rows())
        self.cats.setMinimumHeight(min(height, 280))
        self.cats.setMaximumHeight(max(min(height, 280), 120))
        self.cats.itemDoubleClicked.connect(lambda item, _c: self._take_category(item))
        layout.addWidget(self.cats)
        cat_row = QHBoxLayout()
        self.cat_button = QPushButton("選んだ種類を一覧に入れる")
        self.cat_button.setEnabled(False)
        self.cat_button.clicked.connect(lambda: self._take_category(self.cats.currentItem()))
        self.cats.currentItemChanged.connect(lambda cur, _p: self.cat_button.setEnabled(cur is not None))
        cat_row.addStretch(1)
        cat_row.addWidget(self.cat_button)
        layout.addLayout(cat_row)

        # 拡張子の食い違い
        fix_box = QGridLayout()
        mm = QLabel(f"拡張子が中身と違うもの：{len(stats.mismatches):,} 個")
        if stats.mismatches:
            mm.setStyleSheet("color: #c62828; font-weight: bold;")
        fix_box.addWidget(mm, 0, 0)
        b1 = QPushButton("一覧に入れて直す")
        b1.setEnabled(bool(stats.mismatches))
        b1.clicked.connect(lambda: self._take(stats.mismatches, "mismatch"))
        fix_box.addWidget(b1, 0, 1)
        ne = QLabel(f"拡張子がないもの（付けられるもの）：{len(stats.noext):,} 個")
        fix_box.addWidget(ne, 1, 0)
        b2 = QPushButton("一覧に入れて直す")
        b2.setEnabled(bool(stats.noext))
        b2.clicked.connect(lambda: self._take(stats.noext, "noext"))
        fix_box.addWidget(b2, 1, 1)
        fix_box.setColumnStretch(0, 1)
        layout.addLayout(fix_box)

        # 大きいファイル
        layout.addWidget(QLabel("大きいファイル："))
        self.big = QTreeWidget()
        self.big.setHeaderLabels(["大きさ", "名前（フォルダーの中の場所）"])
        self.big.setRootIsDecorated(False)
        self.big.setColumnWidth(0, 110)
        for size, path in stats.largest:
            item = QTreeWidgetItem([size_fmt(size), os.path.relpath(path, stats.folder)])
            item.setTextAlignment(0, Qt.AlignRight | Qt.AlignVCenter)
            item.setData(0, Qt.UserRole, path)
            item.setToolTip(1, path)
            self.big.addTopLevelItem(item)
        self.big.itemDoubleClicked.connect(lambda item, _c: self._take([item.data(0, Qt.UserRole)], "big"))
        layout.addWidget(self.big, 1)

        extra = []
        if stats.oldest and stats.newest:
            extra.append(f"更新日時：{stats.oldest[0]:%Y-%m-%d} 〜 {stats.newest[0]:%Y-%m-%d}")
        if stats.links:
            extra.append(f"リンク {stats.links:,} 個は数えていません")
        if stats.unreadable:
            extra.append(f"読めなかったもの {stats.unreadable:,} 個")
        if extra:
            note = QLabel("　".join(extra))
            note.setStyleSheet("color: palette(placeholder-text);")
            note.setWordWrap(True)
            layout.addWidget(note)

        buttons = QHBoxLayout()
        copy = QPushButton("結果をコピー")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(report_text(stats, size_fmt)))
        buttons.addWidget(copy)
        big_all = QPushButton("大きいファイルを一覧に入れる")
        big_all.setEnabled(bool(stats.largest))
        big_all.clicked.connect(lambda: self._take([p for _, p in stats.largest], "big"))
        buttons.addWidget(big_all)
        buttons.addStretch(1)
        close = QPushButton("閉じる")
        close.setDefault(True)
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def _take_category(self, item):
        if item is None:
            return
        key = item.data(0, Qt.UserRole)
        self._take(self.stats.paths_of(key), key)

    def _take(self, paths, label):
        if not paths:
            return
        self.chosen = list(paths)
        self.chosen_label = label
        self.accept()
