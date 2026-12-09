"""小窓（メインウィンドウ）。ファイルをドロップすると判別結果を表示する。"""

import os
import shutil
import subprocess
from datetime import datetime

from PySide6.QtCore import QItemSelectionModel, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QBrush, QColor, QDesktopServices, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QMenu,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME
from .detect import (
    MAYBE,
    MISMATCH,
    NOEXT,
    NOEXT_OK,
    OK,
    OK_TEXT,
    UNKNOWN,
    format_size,
    format_size_short,
    inspect,
    name_with_extension,
)
from . import archive, convert, docinfo, folderstats, hashing, mediainfo, nautilus, packer, renamer, splitjoin, textenc
from .trash import TrashOp, move_to_trash
from .dialogs import (
    BulkFixDialog,
    BulkRenameDialog,
    CompareDialog,
    ConvertDialog,
    DuplicatesDialog,
    HashDialog,
    DocInfoDialog,
    FolderStatsDialog,
    MediaInfoDialog,
    TakenTimesDialog,
    CompressDialog,
    HistoryDialog,
    ModeDialog,
    PasswordDialog,
    RenameDialog,
    SplitDialog,
    TimesDialog,
    about_text,
)
from .fileops import (
    GroupOp,
    History,
    RenameOp,
    bulk_rename,
    bulk_set_mode,
    bulk_set_mtimes,
    bulk_set_times,
    UndoConflict,
    UndoError,
    change_extension,
    format_mode,
    rename,
    set_mode,
    set_times,
)
from .jobs import run_job
from .recent import RecentFiles
from .typesdb import TypeDB
from .viewer import ViewerWindow

PATH_ROLE = Qt.UserRole
SEQ_ROLE = Qt.UserRole + 1  # 一覧に入れた順番
FILTERS = [
    ("all", "すべて表示"),
    ("fix", "直すもの（違う・なし）"),
    ("mismatch", "拡張子が違うもの"),
    ("noext", "拡張子がないもの"),
    ("text", "テキスト"),
    ("image", "画像"),
    ("media", "音声・動画"),
    ("archive", "圧縮ファイル"),
    ("dir", "フォルダー"),
    ("unknown", "判定できないもの"),
]
SORTS = [
    ("added", "入れた順"),
    ("name", "名前順"),
    ("type", "種類順"),
    ("size", "大きさ順"),
    ("mtime", "更新日時順"),
    ("status", "直すものを先に"),
]
TXT = "__txt__"  # 「.txt にする」の印
ICON_PATH = os.path.join(os.path.dirname(__file__), "data", "kiwami.svg")
MANY = 100  # これより多いときは、進み具合の窓を出して裏で調べる
FOLDER_LIMIT = 20000  # フォルダーの中身を一覧に入れる上限

RED = "#c62828"
AMBER = "#9a6700"
GREEN = "#2e7d32"

# 判定ごとの帯の色（文字色, 背景色）
BANNER_STYLE = {
    OK: (GREEN, "#e8f5e9"),
    OK_TEXT: (GREEN, "#e8f5e9"),
    NOEXT_OK: (GREEN, "#e8f5e9"),
    MISMATCH: (RED, "#ffebee"),
    NOEXT: (AMBER, "#fff8e1"),
    UNKNOWN: ("#555555", "#eeeeee"),
    MAYBE: ("#555555", "#eeeeee"),
}


def _type_text(info):
    return info.type_name or info.description.split(",")[0]


def _short_type(info):
    if info.error:
        return "エラー"
    text = _type_text(info)
    return text if len(text) <= 40 else text[:39] + "…"


def _matches_filter(info, key):
    if key == "all":
        return True
    if key == "fix":
        return _needs_fix(info) or bool(info.txt_name)
    if key == "mismatch":
        return info.status in (MISMATCH, MAYBE)
    if key == "noext":
        return info.kind == "file" and not info.current_ext
    if key == "text":
        return info.kind == "file" and (info.mime.startswith("text/") or info.status == OK_TEXT)
    if key == "image":
        return info.mime.startswith("image/")
    if key == "media":
        return info.mime.startswith(("audio/", "video/"))
    if key == "archive":
        return archive.is_archive(info.mime)
    if key == "dir":
        return info.kind == "dir"
    if key == "unknown":
        return info.status == UNKNOWN or bool(info.error)
    return True


def _sort_key(info, key, seq):
    if key == "name":
        return (renamer._natural_key(info.name), seq)
    if key == "type":
        return (_short_type(info).casefold(), renamer._natural_key(info.name))
    if key == "size":
        return (info.size if info.kind == "file" else -1, seq)
    if key == "mtime":
        return (info.mtime or datetime.min, seq)
    if key == "status":
        rank = {MISMATCH: 0, NOEXT: 1, MAYBE: 2}.get(info.status, 4)
        if rank == 4 and info.txt_name:
            rank = 3
        return (rank, seq)
    return (seq,)


def _needs_fix(info):
    """拡張子が違う・ないもので、直す候補があるもの。"""
    return info.status in (MISMATCH, NOEXT) and bool(info.suggestions) and info.suggestions[0] != ""


_DOC_MIME_WORDS = ("pdf", "msword", "ms-excel", "ms-powerpoint", "officedocument", "opendocument",
                   "encrypted", "cdfv2", "x-ole-storage", "ms-office")


def _is_doc_mime(info):
    return info.kind == "file" and any(w in info.mime.lower() for w in _DOC_MIME_WORDS)


def _ext_label(ext):
    return "." + ext if ext else "（拡張子なし）"


def _banner_text(info):
    name = _type_text(info)
    if info.status == OK:
        return f"✔ 拡張子は中身（{name}）と合っています"
    if info.status == OK_TEXT:
        return f"✔ 中身は{name}です（テキストなので拡張子は自由）"
    if info.status == NOEXT_OK:
        return f"✔ {name}は拡張子なしが普通です"
    if info.status == MISMATCH:
        return f"✖ 拡張子が中身と違います。中身は{name}です"
    if info.status == NOEXT:
        return f"！ 拡張子がありません。中身は{name}です"
    if info.status == MAYBE:
        return f"？ 中身は{name}かもしれませんが、確実ではありません"
    return "？ 中身の種類が分からないため、拡張子を判定できません"


class DropHint(QLabel):
    def __init__(self):
        super().__init__("ここにファイルや\nフォルダーをドロップ")
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(
            "QLabel { border: 2px dashed palette(mid); border-radius: 8px;"
            " color: palette(placeholder-text); font-size: 15px; padding: 24px; }"
        )


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.settings = QSettings("kenjiiida", "kiwami")
        self.db = TypeDB()
        self.infos = {}  # path -> FileInfo
        self._media_cache = {}  # path -> (更新日時, MediaInfo)
        self._doc_cache = {}  # path -> (更新日時, DocInfo)
        self.items = {}  # path -> 一覧の行
        self.history = History()
        self.recent = RecentFiles()
        if os.path.exists(ICON_PATH):
            self.setWindowIcon(QIcon(ICON_PATH))

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(8, 8, 8, 4)

        # 空のときは案内、ファイルがあるときは一覧
        self.stack = QStackedWidget()
        self.stack.addWidget(DropHint())
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["名前", "種類"])
        self.list.setRootIsDecorated(False)
        self.list.setAlternatingRowColors(True)
        self.list.setSelectionMode(QTreeWidget.ExtendedSelection)  # 圧縮のため複数選べる
        self.list.setColumnWidth(0, 200)
        self.list.currentItemChanged.connect(self._show_current)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemDoubleClicked.connect(lambda *_: self.view_current())
        self._seq = 0

        # 絞り込み・並べ替えの列（一覧の上）
        self.list_page = QWidget()
        page = QVBoxLayout(self.list_page)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(4)
        bar = QHBoxLayout()
        self.filter_combo = QComboBox()
        for key, label in FILTERS:
            self.filter_combo.addItem(label, key)
        self.filter_combo.setToolTip("一覧に出すものを絞り込みます")
        self.filter_combo.currentIndexChanged.connect(self._apply_filter)
        self.search = QLineEdit()
        self.search.setPlaceholderText("名前で絞り込み")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        self.sort_combo = QComboBox()
        for key, label in SORTS:
            self.sort_combo.addItem(label, key)
        self.sort_combo.setToolTip("一覧の並べ方")
        self.sort_combo.currentIndexChanged.connect(self._apply_sort)
        self.sort_desc = QToolButton()
        self.sort_desc.setCheckable(True)
        self.sort_desc.setText("↑")
        self.sort_desc.setToolTip("小さい順・古い順（押すと逆になります）")
        self.sort_desc.toggled.connect(self._sort_direction_changed)
        bar.addWidget(self.filter_combo)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.sort_combo)
        bar.addWidget(self.sort_desc)
        page.addLayout(bar)
        page.addWidget(self.list, 1)
        self.count_label = QLabel()
        self.count_label.setStyleSheet("color: palette(placeholder-text);")
        page.addWidget(self.count_label)
        self.stack.addWidget(self.list_page)
        layout.addWidget(self.stack, 1)

        # 変更操作の列
        ops = QHBoxLayout()
        self.rename_button = QPushButton("名前変更")
        self.rename_button.setToolTip("名前を変える（F2）")
        self.rename_button.clicked.connect(self.rename_current)
        self.mode_button = QPushButton("属性")
        self.mode_button.setToolTip("読み書きなどの許可（パーミッション）を変える")
        self.mode_button.clicked.connect(self.change_mode_current)
        self.times_button = QPushButton("日時")
        self.times_button.setToolTip("更新日時・アクセス日時を変える")
        self.times_button.clicked.connect(self.change_times_current)
        self.view_button = QPushButton("中身を見る")
        self.view_button.setToolTip("テキスト・画像・16進・圧縮ファイルの中身を表示（ダブルクリックでも可）")
        self.view_button.clicked.connect(self.view_current)
        self.undo_button = QPushButton("元に戻す")
        self.undo_button.clicked.connect(self.undo)
        for b in (self.view_button, self.rename_button, self.mode_button, self.times_button):
            ops.addWidget(b)
        ops.addStretch(1)
        ops.addWidget(self.undo_button)
        layout.addLayout(ops)

        # 圧縮・解凍の列
        pack = QHBoxLayout()
        self.extract_button = QPushButton("解凍する")
        self.extract_button.setToolTip("同じ場所に新しいフォルダーを作って、その中へ出します")
        self.extract_button.clicked.connect(self.extract_current)
        self.compress_button = QPushButton("圧縮する…")
        self.compress_button.setToolTip("一覧で選んだもの（Ctrl や Shift で複数選べます）をまとめます")
        self.compress_button.clicked.connect(self.compress_selected)
        self.bulk_fix_button = QPushButton()
        self.bulk_fix_button.setToolTip(
            "拡張子が中身と違うもの・拡張子がないものを、確認してからまとめて直します\n"
            "（複数選んでいれば選んだものだけ、そうでなければ一覧の全部が対象）"
        )
        self.bulk_fix_button.clicked.connect(self.bulk_fix)
        self.select_all_button = QPushButton("すべて選択")
        self.select_all_button.setToolTip("一覧のものを全部選びます（Ctrl+A）。もう一度押すと選択を解除します")
        self.select_all_button.clicked.connect(self.toggle_select_all)
        pack.addWidget(self.extract_button)
        pack.addWidget(self.select_all_button)
        pack.addWidget(self.compress_button)
        pack.addStretch(1)
        pack.addWidget(self.bulk_fix_button)
        layout.addLayout(pack)
        self.list.itemSelectionChanged.connect(self._update_pack_buttons)

        # 判定の帯
        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setTextFormat(Qt.PlainText)
        layout.addWidget(self.banner)

        # 拡張子を直す列
        self.fix_row = QWidget()
        fix_layout = QHBoxLayout(self.fix_row)
        fix_layout.setContentsMargins(0, 0, 0, 0)
        self.fix_label = QLabel("正しい拡張子：")
        fix_layout.addWidget(self.fix_label)
        self.fix_combo = QComboBox()
        fix_layout.addWidget(self.fix_combo, 1)
        self.fix_button = QPushButton("この拡張子に直す")
        self.fix_button.clicked.connect(self.fix_extension)
        fix_layout.addWidget(self.fix_button)
        layout.addWidget(self.fix_row)

        # 詳細欄
        detail = QWidget()
        form = QFormLayout(detail)
        form.setContentsMargins(0, 4, 0, 4)
        form.setLabelAlignment(Qt.AlignRight)
        self.fields = {}
        self.field_labels = {}
        for key, label in [
            ("name", "名前"),
            ("folder", "場所"),
            ("size", "大きさ"),
            ("mtime", "更新日時"),
            ("mode", "属性"),
            ("media", "撮影情報"),
            ("type", "中身の種類"),
            ("description", "詳しい説明"),
            ("mime", "MIME"),
            ("encoding", "文字コード"),
            ("current_ext", "今の拡張子"),
            ("candidates", "中身に合う拡張子"),
        ]:
            value = QLabel("")
            value.setWordWrap(True)
            value.setTextFormat(Qt.PlainText)  # ファイル名の < > をタグと誤解しないように
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            label_widget = QLabel(label + "：")
            form.addRow(label_widget, value)
            self.fields[key] = value
            self.field_labels[key] = label_widget
        layout.addWidget(detail)

        # 下のボタン列
        bottom = QHBoxLayout()
        open_button = QPushButton("開く…")
        open_button.clicked.connect(self.open_dialog)
        clear_button = QPushButton("クリア")
        clear_button.clicked.connect(self.clear)
        history_button = QPushButton("履歴…")
        history_button.setToolTip("最近扱ったファイルを一覧に呼び戻します")
        history_button.clicked.connect(self.show_history)
        more_button = QPushButton("その他")
        more_menu = QMenu(more_button)
        more_menu.addAction("フォルダーの中身を集計する（フォルダーを選んで）…", lambda: self.folder_stats(None))
        more_menu.addAction("同じ中身のファイルを探す（フォルダーを選んで）…",
                            lambda: self.find_duplicates(from_folder=True))
        more_menu.addAction("自分用の辞書を開く…", self.open_user_dict)
        self.nautilus_action = more_menu.addAction("ファイル画面の右クリックに登録する")
        self.nautilus_action.setCheckable(True)
        self.nautilus_action.setToolTip("右クリック →「スクリプト」→「極み窓で調べる」で開けるようにします")
        self.nautilus_action.toggled.connect(self._toggle_nautilus)
        more_menu.aboutToShow.connect(self._sync_nautilus_action)
        more_menu.addSeparator()
        more_menu.addAction("このソフトについて", self.show_about)
        more_button.setMenu(more_menu)
        self.on_top = QCheckBox("常に最前面")
        self.on_top.setChecked(self.settings.value("on_top", True, type=bool))
        self.on_top.toggled.connect(self._set_on_top)
        bottom.addWidget(open_button)
        bottom.addWidget(clear_button)
        bottom.addWidget(history_button)
        bottom.addWidget(more_button)
        bottom.addStretch(1)
        bottom.addWidget(self.on_top)
        layout.addLayout(bottom)

        self.setCentralWidget(central)

        for keys, slot in (
            (QKeySequence.Open, self.open_dialog),
            (QKeySequence(Qt.Key_F2), self.rename_current),
            (QKeySequence.Undo, self.undo),
            (QKeySequence(Qt.Key_Delete), self.remove_selected),
        ):
            action = QAction(self)
            action.setShortcut(keys)
            action.triggered.connect(slot)
            self.addAction(action)

        geometry = self.settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        else:
            self.resize(470, 660)
        # 一覧の中だけで効くキー（Ctrl+A は見えているものだけ、Ctrl+C は場所のコピー）
        for keys, slot in ((QKeySequence.SelectAll, self.select_visible), (QKeySequence.Copy, self.copy_paths)):
            action = QAction(self.list)
            action.setShortcut(keys)
            action.setShortcutContext(Qt.WidgetShortcut)
            action.triggered.connect(slot)
            self.list.addAction(action)
        self._apply_on_top(self.on_top.isChecked())
        self.list.itemSelectionChanged.connect(self._update_selection_buttons)
        self._show_info(None)
        self._update_undo_button()
        self._report_dict_error()

    # ---- 常に最前面 ----
    def _apply_on_top(self, on):
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)

    def _set_on_top(self, on):
        self.settings.setValue("on_top", on)
        self._apply_on_top(on)
        self.show()  # フラグを変えると一度隠れるので出し直す

    # ---- ドラッグ＆ドロップ ----
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.add_paths(paths)

    # ---- 辞書 ----
    def _report_dict_error(self):
        if self.db.user_error:
            self.statusBar().setStyleSheet(f"color: {RED};")
            self.statusBar().showMessage(self.db.user_error)
        else:
            self.statusBar().setStyleSheet("")

    def _reload_dict(self):
        if self.db.reload_if_changed():
            self._report_dict_error()
            # 辞書が変わったら、一覧のファイルも判定し直す
            self._refresh_all()

    def open_user_dict(self):
        try:
            path = self.db.ensure_user_file()
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"自分用辞書を作れませんでした。\n{e}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        self._show_message(f"自分用辞書: {path}（保存すると次の判別から反映されます）")

    # ---- ファイルの追加 ----
    def open_dialog(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "判別するファイルを選ぶ")
        if paths:
            self.add_paths(paths)

    def add_paths(self, paths, remember=True):
        self._reload_dict()
        paths = [p for p in dict.fromkeys(os.path.abspath(p) for p in paths)]
        if len(paths) > MANY:
            def work(progress, cancel):
                infos = []
                for i, p in enumerate(paths):
                    if cancel.is_set():
                        break
                    infos.append(inspect(p, self.db))
                    if i % 20 == 0:
                        progress(i / len(paths), os.path.basename(p))
                return infos
            infos, error = run_job(self, f"{len(paths):,} 個を調べています", work)
            if error is not None:
                self._report_error("調べられませんでした。", error)
                return
        else:
            infos = [inspect(p, self.db) for p in paths]
        if not infos:
            return
        self.list.setUpdatesEnabled(False)
        last_item = None
        for info in infos:
            last_item = self._set_info(info)
        self.list.setUpdatesEnabled(True)
        if remember and self.settings.value("keep_history", True, type=bool):
            self.recent.add([i.path for i in infos])
        self.stack.setCurrentWidget(self.list_page)
        self._apply_sort()
        self.list.setCurrentItem(last_item)
        self._show_info(self.infos[last_item.data(0, PATH_ROLE)])
        self._update_selection_buttons()
        if len(infos) < len(paths):
            self._show_message(f"中止したため、{len(infos):,} 個だけ一覧に入れました")

    def add_folder_contents(self, folder):
        """フォルダーの中のファイル（サブフォルダーの中も）を一覧に入れる。"""
        found = []
        for root, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(root, d)))
            for f in sorted(files):
                found.append(os.path.join(root, f))
                if len(found) >= FOLDER_LIMIT:
                    break
            if len(found) >= FOLDER_LIMIT:
                break
        if not found:
            self._show_message("このフォルダーにはファイルがありません")
            return
        if len(found) >= FOLDER_LIMIT:
            QMessageBox.information(
                self, APP_NAME, f"ファイルが多いため、最初の {FOLDER_LIMIT:,} 個だけ一覧に入れます。")
        self.add_paths(found, remember=False)
        self._show_message(f"「{os.path.basename(folder)}」の中の {len(found):,} 個を一覧に入れました")

    def _set_info(self, info, old_path=None):
        """一覧の行を作るか更新して、その行を返す。"""
        item = self._find_item(old_path or info.path)
        if item is None:
            item = self._find_item(info.path)
        if item is None:
            item = QTreeWidgetItem(self.list)
            self._seq += 1
            item.setData(0, SEQ_ROLE, self._seq)
        if old_path:
            self.infos.pop(old_path, None)
            self.items.pop(old_path, None)
            # 新しい名前の行が別にあれば（古い情報なので）消す
            other = self._find_item(info.path)
            if other is not None and other is not item:
                self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(other))
        self.items[info.path] = item
        item.setData(0, PATH_ROLE, info.path)
        item.setText(0, info.name)
        item.setText(1, _short_type(info))
        item.setToolTip(0, info.path)
        item.setToolTip(1, info.error or info.description)
        color = {MISMATCH: RED, NOEXT: AMBER}.get(info.status)
        brush = QBrush(QColor(color)) if color else QBrush()
        for col in (0, 1):
            item.setForeground(col, brush)
        self.infos[info.path] = info
        item.setHidden(not self._visible(info))
        return item

    def _refresh_all(self):
        for path in list(self.infos):
            self._set_info(inspect(path, self.db))
        self._show_current(self.list.currentItem(), None)

    def _find_item(self, path):
        return self.items.get(path)

    def clear(self):
        self.list.clear()
        self.infos.clear()
        self.items.clear()
        self._seq = 0
        self.stack.setCurrentIndex(0)
        self._show_info(None)

    # ---- 拡張子を直す ----
    def _current_info(self):
        item = self.list.currentItem()
        return self.infos.get(item.data(0, PATH_ROLE)) if item else None

    def fix_extension(self):
        info = self._current_info()
        if info is None or self.fix_combo.currentIndex() < 0:
            return
        new_ext = self.fix_combo.currentData()
        # ドロップしてから中身や名前が変わっていないか確かめ直す
        self._reload_dict()
        fresh = inspect(info.path, self.db)
        if new_ext == TXT:
            self._rename_to_txt(fresh)
            return
        if fresh.status not in (MISMATCH, NOEXT, MAYBE):
            item = self._set_info(fresh)
            self.list.setCurrentItem(item)
            self._show_info(fresh)
            self._show_message("ファイルの状態が変わっていたため、判定し直しました")
            return
        try:
            new_path, op = change_extension(fresh.path, new_ext)
        except FileExistsError:
            QMessageBox.warning(
                self,
                APP_NAME,
                f"同じ名前のファイルがすでにあるため、変更しませんでした。\n\n"
                f"{fresh.name} → {name_with_extension(fresh.name, new_ext)}",
            )
            return
        except (OSError, ValueError) as e:
            self._warn("名前を変更できませんでした。", e)
            return
        self.history.push(op)
        self._path_changed(fresh.path, new_path)
        self._show_message(f"「{fresh.name}」→「{os.path.basename(new_path)}」に変更しました")

    def _rename_to_txt(self, fresh):
        if not fresh.txt_name:
            item = self._set_info(fresh)
            self.list.setCurrentItem(item)
            self._show_info(fresh)
            self._show_message("ファイルの状態が変わっていたため、判定し直しました")
            return
        try:
            new_path, op = rename(fresh.path, fresh.txt_name)
        except FileExistsError:
            QMessageBox.warning(self, APP_NAME, f"「{fresh.txt_name}」がすでにあるため、変更しませんでした。")
            return
        except (OSError, ValueError) as e:
            self._warn("名前を変更できませんでした。", e)
            return
        self.history.push(op)
        self._path_changed(fresh.path, new_path)
        self._show_message(f"「{fresh.name}」→「{os.path.basename(new_path)}」に変更しました")

    # ---- 名前・属性・日時の変更 ----
    def _fresh_current(self):
        """選んでいるファイルを調べ直して返す。見つからなければ知らせて None。"""
        info = self._current_info()
        if info is None:
            return None
        fresh = inspect(info.path, self.db)
        if fresh.kind == "missing":
            self._set_info(fresh)
            self._show_info(fresh)
            self._show_message("ファイルが見つかりません（移動または削除されたようです）")
            return None
        return fresh

    def _warn(self, message, error):
        if isinstance(error, PermissionError):
            reason = "権限がありません（自分が所有者でない、または書き込み禁止の場所です）"
        elif isinstance(error, OSError) and error.strerror:
            reason = error.strerror
        else:
            reason = str(error)
        QMessageBox.warning(self, APP_NAME, f"{message}\n{reason}")

    def _selected_in_order(self):
        """選んでいるファイル・フォルダーを、一覧に並んでいる順に返す。"""
        items = sorted(self._sel(), key=self.list.indexOfTopLevelItem)
        infos = [self.infos.get(i.data(0, PATH_ROLE)) for i in items]
        return [i.path for i in infos if i is not None and i.kind in ("file", "dir", "symlink")
                and os.path.lexists(i.path)]

    def bulk_rename_selected(self):
        paths = self._selected_in_order()
        if not paths:
            info = self._fresh_current()
            paths = [info.path] if info is not None else []
        if not paths:
            return
        dialog = BulkRenameDialog(paths, self)
        if dialog.exec() != BulkRenameDialog.Accepted:
            return
        result = renamer.execute(dialog.plan)
        self.history.push(result.group)
        for old, new in result.moved.items():
            self._path_changed(old, new, select=False)
        self._update_selection_buttons()
        self._show_message(f"{len(result.moved)} 個の名前を変えました（「元に戻す」でまとめて戻せます）")
        self._report_failures(f"{len(result.moved)} 個の名前を変えました。", result.failed)

    def rename_current(self):
        if len(self._sel()) > 1:
            self.bulk_rename_selected()
            return
        info = self._fresh_current()
        if info is None:
            return
        dialog = RenameDialog(info.path, self)
        if dialog.exec() != RenameDialog.Accepted:
            return
        try:
            new_path, op = rename(info.path, dialog.new_name())
        except FileExistsError:
            QMessageBox.warning(self, APP_NAME, "同じ名前のファイルがすでにあるため、変更しませんでした。")
            return
        except (OSError, ValueError) as e:
            self._warn("名前を変更できませんでした。", e)
            return
        if op is None:
            return
        self.history.push(op)
        self._path_changed(info.path, new_path)
        self._show_message(f"「{info.name}」→「{os.path.basename(new_path)}」に変更しました")

    def _targets(self):
        """属性・日時を変える対象。複数選んでいれば選んだもの全部、そうでなければ今の行。"""
        selected = [self.infos.get(i.data(0, PATH_ROLE)) for i in self._sel()]
        selected = [i for i in selected if i is not None and i.kind in ("file", "dir")]
        if len(selected) > 1:
            fresh = [inspect(i.path, self.db) for i in selected]
            return [i for i in fresh if i.kind in ("file", "dir")]
        info = self._fresh_current()
        return [info] if info is not None else []

    def _report_failures(self, title, failed):
        if not failed:
            return
        shown = "\n".join(f"・{os.path.basename(p)}：{why}" for p, why in failed[:15])
        more = f"\nほか {len(failed) - 15} 個" if len(failed) > 15 else ""
        QMessageBox.warning(self, APP_NAME, f"{title}\n次の {len(failed)} 個は変更できませんでした:\n{shown}{more}")

    def change_mode_current(self):
        targets = self._targets()
        if not targets:
            return
        if any(t.kind == "symlink" for t in targets):
            self._show_message("シンボリックリンクの属性は変更できません")
            return
        dialog = ModeDialog(targets[0], self, count=len(targets))
        if dialog.exec() != ModeDialog.Accepted:
            return
        if len(targets) == 1:
            try:
                op = set_mode(targets[0].path, dialog.mode())
            except (OSError, ValueError) as e:
                self._warn("属性を変更できませんでした。", e)
                return
            if op is None:
                return
            self.history.push(op)
            self._refresh_path(targets[0].path)
            self._show_message(f"属性を {format_mode(op.new_mode)} にしました")
            return
        group, failed = bulk_set_mode([t.path for t in targets], dialog.mode())
        self.history.push(group)
        self._refresh_paths([t.path for t in targets])
        self._show_message(f"{len(group.ops)} 個の属性を {format_mode(dialog.mode())} にしました")
        self._report_failures("属性をまとめて変更しました。", failed)

    def change_times_current(self):
        targets = self._targets()
        if not targets:
            return
        first = targets[0]
        try:
            st = os.lstat(first.path)
        except OSError as e:
            self._warn("日時を読み取れませんでした。", e)
            return
        dialog = TimesDialog(first, st.st_atime_ns, st.st_mtime_ns, self, count=len(targets))
        if dialog.exec() != TimesDialog.Accepted:
            return
        if len(targets) == 1:
            try:
                op = set_times(first.path, *dialog.times_ns())
            except (OSError, ValueError, OverflowError) as e:
                self._warn("日時を変更できませんでした。", e)
                return
            if op is None:
                return
            self.history.push(op)
            self._refresh_path(first.path)
            self._show_message("日時を変更しました")
            return
        atime, mtime = dialog.changed_ns()
        if atime is None and mtime is None:
            return
        group, failed = bulk_set_times([t.path for t in targets], atime, mtime)
        self.history.push(group)
        self._refresh_paths([t.path for t in targets])
        self._show_message(f"{len(group.ops)} 個の日時を変更しました")
        self._report_failures("日時をまとめて変更しました。", failed)

    # ---- 拡張子をまとめて直す ----
    def _bulk_candidates(self):
        selected = [self.infos.get(i.data(0, PATH_ROLE)) for i in self._sel()]
        if len(selected) <= 1:  # 選んでいなければ、絞り込みで見えているもの全部
            selected = [self.infos.get(i.data(0, PATH_ROLE)) for i in self._visible_items()]
        return [i for i in selected if i is not None and (_needs_fix(i) or i.txt_name)]

    def bulk_fix(self):
        self._reload_dict()
        fresh = [inspect(i.path, self.db) for i in self._bulk_candidates()]
        fresh = [i for i in fresh if _needs_fix(i) or i.txt_name]
        if not fresh:
            self._refresh_paths([i.path for i in self._bulk_candidates()])
            self._show_message("直すものはありません")
            return
        plan = []
        for i in fresh:
            if _needs_fix(i):
                plan.append((i.path, i.name, name_with_extension(i.name, i.suggestions[0]), i.type_name, True))
            else:
                # テキストを .txt にするのは任意なので、はじめはチェックを外しておく
                plan.append((i.path, i.name, i.txt_name, "テキスト（任意）", False))
        dialog = BulkFixDialog(plan, self)
        if dialog.exec() != BulkFixDialog.Accepted:
            return
        chosen = set(dialog.chosen())
        targets = {p: new for p, _, new, _, _ in plan}
        group, moved, failed = bulk_rename(
            [(p, targets[p]) for p, *_ in plan if p in chosen], label="拡張子をまとめて直す")
        self.history.push(group)
        for old, new in moved.items():
            self._path_changed(old, new, select=False)
        self._update_selection_buttons()
        self._show_message(f"{len(moved)} 個の拡張子を直しました（「元に戻す」でまとめて戻せます）")
        self._report_failures(f"{len(moved)} 個の拡張子を直しました。", failed)

    # ---- 中身を見る ----
    def view_current(self):
        info = self._fresh_current()
        if info is None:
            return
        if info.kind != "file":
            self._show_message("中身を見られるのはファイルだけです")
            return
        try:
            with open(info.path, "rb"):
                pass
        except OSError as e:
            self._warn("ファイルを開けませんでした。", e)
            return
        ViewerWindow(info, self).show()

    # ---- 圧縮・解凍 ----
    def _selected_paths(self):
        paths = []
        for item in self._sel():
            info = self.infos.get(item.data(0, PATH_ROLE))
            if info is not None and info.kind in ("file", "dir"):
                paths.append(info.path)
        return paths

    def _update_pack_buttons(self):
        info = self._current_info()
        self.extract_button.setEnabled(
            info is not None and info.kind == "file" and packer.can_extract(info.mime)
        )
        self.compress_button.setEnabled(bool(self._selected_paths()))

    def extract_current(self):
        info = self._fresh_current()
        if info is None:
            return
        if info.kind != "file" or not packer.can_extract(info.mime):
            self._show_message("このファイルは解凍できる形式ではありません")
            return
        password = None
        while True:
            result, error = run_job(
                self, f"解凍しています：{info.name}",
                lambda progress, cancel: packer.extract(info.path, info.mime, password, progress, cancel),
            )
            if isinstance(error, packer.PasswordNeeded):
                dialog = PasswordDialog(info.name, wrong=error.wrong, parent=self)
                if dialog.exec() != PasswordDialog.Accepted:
                    self._show_message("解凍をやめました")
                    return
                password = dialog.password()
                continue
            break
        if isinstance(error, packer.Cancelled):
            self._show_message("解凍を中止しました（途中まで出したものは消しました）")
            return
        if error is not None:
            self._report_error("解凍できませんでした。", error)
            return
        self._finish_pack(result, f"「{os.path.basename(result.path)}」に解凍しました")

    def compress_selected(self):
        paths = self._selected_paths()
        if not paths:
            return
        dialog = CompressDialog(paths, self)
        if dialog.exec() != CompressDialog.Accepted:
            return
        opts = dialog.options()
        result, error = run_job(
            self, f"圧縮しています：{opts['name']}",
            lambda progress, cancel: packer.create(paths, progress=progress, cancel=cancel, **opts),
        )
        if isinstance(error, packer.Cancelled):
            self._show_message("圧縮を中止しました（作りかけのファイルは消しました）")
            return
        if error is not None:
            self._report_error("圧縮できませんでした。", error)
            return
        self._finish_pack(result, f"「{os.path.basename(result.path)}」を作りました")

    def _report_error(self, message, error):
        if isinstance(error, packer.PackError):
            QMessageBox.warning(self, APP_NAME, f"{message}\n{error}")
        elif isinstance(error, OSError):
            self._warn(message, error)
        else:
            QMessageBox.warning(self, APP_NAME, f"{message}\n思いがけない問題が起きました: {error!r}")

    def _finish_pack(self, result, message):
        self.add_paths([result.path])
        if result.damaged:
            message += f"（壊れていた {len(result.damaged)} 個を除く）"
        self._show_message(message)
        if result.damaged:
            shown = "\n".join("・" + n for n in result.damaged[:15])
            more = f"\nほか {len(result.damaged) - 15} 個" if len(result.damaged) > 15 else ""
            QMessageBox.warning(
                self, APP_NAME,
                "圧縮ファイルの一部が壊れていました。\n"
                f"無事なファイルは「{os.path.basename(result.path)}」に取り出しました。\n\n"
                f"壊れていて取り出せなかったもの（{len(result.damaged)} 個）:\n{shown}{more}"
                + (f"\n\n{result.note}" if result.note else "")
                + "\n\n元の場所（スマホやクラウドなど）にまだ残っていれば、そこからもう一度取ってきてください。",
            )
            result.note = ""
        notes = []
        if result.note:
            notes.append(result.note)
        if result.skipped:
            shown = "\n".join("・" + n for n in result.skipped[:10])
            more = f"\nほか {len(result.skipped) - 10} 個" if len(result.skipped) > 10 else ""
            notes.append(
                f"安全のため、次の {len(result.skipped)} 個は入れていません"
                "（シンボリックリンクや、外の場所を指す名前など）:\n" + shown + more
            )
        if notes:
            QMessageBox.information(self, APP_NAME, message + "\n\n" + "\n\n".join(notes))

    # ---- 元に戻す ----
    def _update_undo_button(self):
        op = self.history.peek()
        self.undo_button.setEnabled(op is not None)
        self.undo_button.setToolTip(f"元に戻す（Ctrl+Z）：{op.describe()}" if op else "元に戻す操作はありません")

    def undo(self):
        op = self.history.peek()
        if op is None:
            return
        try:
            try:
                _, path = self.history.undo()
            except UndoConflict as e:
                answer = QMessageBox.question(
                    self, APP_NAME, f"{e}。\nそれでも元に戻しますか？\n\n{op.describe()}",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return
                _, path = self.history.undo(force=True)
        except UndoError as e:
            QMessageBox.warning(self, APP_NAME, f"元に戻せませんでした。\n{e}")
            self._update_undo_button()
            return
        except OSError as e:
            self._warn("元に戻せませんでした。", e)
            self._update_undo_button()
            return
        if isinstance(op, GroupOp):
            restored = []
            for sub, sub_path in path:
                if isinstance(sub, RenameOp):
                    self._path_changed(sub.new_path, sub.old_path, select=False)
                elif isinstance(sub, TrashOp):
                    restored.append(sub_path)
                elif isinstance(sub, convert.CreatedOp):
                    if sub_path in self.items:
                        self._remove_item(self.items[sub_path])
                else:
                    self._refresh_paths([sub_path])
            if restored:
                self.add_paths(list(reversed(restored)), remember=False)
            self._update_selection_buttons()
            if op.errors:
                shown = "\n".join("・" + e for e in op.errors[:15])
                QMessageBox.warning(self, APP_NAME, f"一部は元に戻せませんでした:\n{shown}")
        elif isinstance(op, RenameOp):
            self._path_changed(op.new_path, op.old_path)
        else:
            self._refresh_path(path)
        self._show_message(f"元に戻しました：{op.describe()}")

    # ---- 一覧の更新 ----
    def _path_changed(self, old, new, select=True):
        """名前が変わったファイル（フォルダーなら中のファイルも）の行を付け替える。"""
        self.recent.rename(old, new)
        old_prefix = old.rstrip("/") + "/"
        current = None
        for path in list(self.infos):
            if path == old:
                moved = new
            elif path.startswith(old_prefix):
                moved = new.rstrip("/") + "/" + path[len(old_prefix):]
            else:
                continue
            item = self._set_info(inspect(moved, self.db), old_path=path)
            if path == old:
                current = item
        if current is not None and select:
            self.list.setCurrentItem(current)
            self._show_info(self.infos[new])
        elif self.list.currentItem() is not None:
            self._show_current(self.list.currentItem(), None)
        self._update_undo_button()
        self._update_selection_buttons()

    def _refresh_paths(self, paths):
        for path in paths:
            if path in self.infos:
                self._set_info(inspect(path, self.db))
        self._show_current(self.list.currentItem(), None)
        self._update_undo_button()

    def _refresh_path(self, path):
        if path in self.infos:
            item = self._set_info(inspect(path, self.db))
            self.list.setCurrentItem(item)
            self._show_info(self.infos[path])
        self._update_undo_button()

    def _context_menu(self, pos):
        item = self.list.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            self.list.setCurrentItem(item)
        else:
            # 複数選んだままにする
            self.list.setCurrentItem(item, 0, QItemSelectionModel.NoUpdate)
        info = self._current_info()
        menu = QMenu(self)
        view_action = menu.addAction("中身を見る", self.view_current)
        view_action.setEnabled(info is not None and info.kind == "file")
        if info is not None and info.kind == "file" and info.mime.startswith(("image/", "video/")):
            menu.addAction("写真・動画の詳しい情報（撮影日時・カメラ・場所）", self.show_media_info)
        if info is not None and _is_doc_mime(info):
            menu.addAction("文書の詳しい情報（作成者・ページ数・パスワードの有無）", self.show_doc_info)
        exists = info is not None and info.kind != "missing"
        open_action = menu.addAction("いつものアプリで開く", self.open_with_default)
        open_action.setEnabled(exists)
        menu.addAction("入っているフォルダーを開く", self.show_in_folder)
        menu.addAction("場所（パス）をコピー（Ctrl+C）", self.copy_paths)
        menu.addAction("名前をコピー", self.copy_names)
        menu.addSeparator()
        files = [p for p in self._chosen_paths() if os.path.isfile(p) and not os.path.islink(p)]
        hash_action = menu.addAction("ハッシュ値を調べる", self.show_hashes)
        hash_action.setEnabled(bool(files))
        compare_action = menu.addAction("2つを比べる", self.compare_two)
        compare_action.setEnabled(len(files) == 2)
        if len(files) != 2:
            compare_action.setText("2つを比べる（ファイルを2つ選んだとき）")
        menu.addAction("同じ中身のファイルを探す", lambda: self.find_duplicates(from_folder=False))
        menu.addSeparator()
        texts = [p for p in files if self._is_text_path(p)]
        conv_action = menu.addAction("文字コードを変換…（Shift_JIS → UTF-8 など）", self.convert_texts)
        conv_action.setEnabled(bool(texts))
        split_action = menu.addAction("分割する…", self.split_current)
        split_action.setEnabled(len(files) == 1)
        join_action = menu.addAction("結合する（名前.001 …）", self.join_current)
        join_action.setEnabled(len(files) >= 1 and splitjoin.is_piece(files[0]))
        menu.addSeparator()
        menu.addAction("名前の変更…", self.rename_current)
        menu.addAction("まとめてリネーム…（連番・置き換え・日時・ランダム）", self.bulk_rename_selected)
        mode_action = menu.addAction("属性の変更…", self.change_mode_current)
        times_action = menu.addAction("日時の変更…", self.change_times_current)
        media_files = [p for p in files if self._is_media_path(p)]
        if media_files:
            menu.addAction(f"日時を撮影日時に合わせる…（{len(media_files)} 個）", self.set_times_to_taken)
        if info is not None and info.kind in ("symlink", "missing"):
            mode_action.setEnabled(False)
            times_action.setEnabled(False)
        menu.addAction("すべて選択（Ctrl+A）", self.select_visible)
        if info is not None and info.kind == "dir":
            menu.addAction("フォルダーの中身を一覧に入れる", lambda: self.add_folder_contents(info.path))
            menu.addAction("フォルダーの中身を集計する", lambda: self.folder_stats(info.path))
        menu.addSeparator()
        menu.addAction("一覧から外す（Delete）", self.remove_selected)
        trash_action = menu.addAction("ゴミ箱へ移す…", self.trash_selected)
        trash_action.setEnabled(exists)
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def _remove_item(self, item):
        path = item.data(0, PATH_ROLE)
        self.infos.pop(path, None)
        self.items.pop(path, None)
        self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(item))
        if not self.infos:
            self.clear()
        else:
            self._update_count()

    def remove_selected(self):
        for item in list(self._sel()):
            self._remove_item(item)
        self._update_selection_buttons()

    # ---- 見えているもの・絞り込み・並べ替え ----
    def _visible_items(self):
        return [self.list.topLevelItem(i) for i in range(self.list.topLevelItemCount())
                if not self.list.topLevelItem(i).isHidden()]

    def _sel(self):
        """選んでいて、絞り込みで隠れていない行。"""
        return [i for i in self.list.selectedItems() if not i.isHidden()]

    def select_visible(self):
        self.list.clearSelection()
        for item in self._visible_items():
            item.setSelected(True)

    def _visible(self, info):
        key = self.filter_combo.currentData() if hasattr(self, "filter_combo") else "all"
        word = self.search.text().strip().casefold() if hasattr(self, "search") else ""
        return _matches_filter(info, key) and (not word or word in info.name.casefold())

    def _apply_filter(self):
        for path, item in self.items.items():
            info = self.infos.get(path)
            item.setHidden(info is None or not self._visible(info))
        current = self.list.currentItem()
        if current is not None and current.isHidden():
            self.list.setCurrentItem(None)
            self._show_info(None)
        self._update_count()
        self._update_selection_buttons()

    def _update_count(self):
        total = self.list.topLevelItemCount()
        shown = len(self._visible_items())
        filtered = self.filter_combo.currentData() != "all" or self.search.text().strip()
        self.count_label.setText(f"{shown:,} / {total:,} 個を表示" if filtered else f"{total:,} 個")

    def _sort_direction_changed(self, desc):
        self.sort_desc.setText("↓" if desc else "↑")
        self.sort_desc.setToolTip("大きい順・新しい順（押すと逆になります）" if desc
                                  else "小さい順・古い順（押すと逆になります）")
        self._apply_sort()

    def _apply_sort(self):
        key = self.sort_combo.currentData()
        selected = {i.data(0, PATH_ROLE) for i in self.list.selectedItems()}
        current = self.list.currentItem()
        current_path = current.data(0, PATH_ROLE) if current is not None else None
        items = [self.list.takeTopLevelItem(0) for _ in range(self.list.topLevelItemCount())]

        def sort_key(item):
            info = self.infos.get(item.data(0, PATH_ROLE))
            seq = item.data(0, SEQ_ROLE) or 0
            return _sort_key(info, key, seq) if info is not None else (seq,)

        items.sort(key=sort_key, reverse=self.sort_desc.isChecked())
        self.list.blockSignals(True)
        self.list.addTopLevelItems(items)
        for item in items:
            if item.data(0, PATH_ROLE) in selected:
                item.setSelected(True)
            info = self.infos.get(item.data(0, PATH_ROLE))
            item.setHidden(info is None or not self._visible(info))
        if current_path in self.items:
            self.list.setCurrentItem(self.items[current_path], 0, QItemSelectionModel.NoUpdate)
        self.list.blockSignals(False)
        self._update_count()
        self._update_selection_buttons()

    # ---- 開く・コピー・ゴミ箱 ----
    def _chosen_paths(self):
        paths = self._selected_in_order()
        if not paths:
            info = self._current_info()
            paths = [info.path] if info is not None else []
        return paths

    def open_with_default(self):
        paths = [p for p in self._chosen_paths() if os.path.lexists(p)]
        if len(paths) > 10:
            answer = QMessageBox.question(self, APP_NAME, f"{len(paths)} 個をまとめて開きます。よろしいですか？")
            if answer != QMessageBox.Yes:
                return
        for p in paths:
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def show_in_folder(self):
        paths = self._chosen_paths()
        if not paths:
            return
        # ファイル画面でそのファイルを選んだ状態にする。できなければフォルダーを開く
        uris = "[" + ", ".join(repr(QUrl.fromLocalFile(p).toString()) for p in paths[:20]) + "]"
        if shutil.which("gdbus"):
            try:
                done = subprocess.run(
                    ["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                     "--object-path", "/org/freedesktop/FileManager1",
                     "--method", "org.freedesktop.FileManager1.ShowItems", uris, ""],
                    capture_output=True, timeout=5)
                if done.returncode == 0:
                    return
            except (OSError, subprocess.TimeoutExpired):
                pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(paths[0])))

    def copy_paths(self):
        paths = self._chosen_paths()
        if paths:
            QGuiApplication.clipboard().setText("\n".join(paths))
            self._show_message(f"{len(paths)} 個の場所をコピーしました" if len(paths) > 1 else f"コピーしました：{paths[0]}")

    def copy_names(self):
        paths = self._chosen_paths()
        if paths:
            QGuiApplication.clipboard().setText("\n".join(os.path.basename(p.rstrip("/")) for p in paths))
            self._show_message(f"{len(paths)} 個の名前をコピーしました")

    def trash_selected(self):
        self._trash_paths([p for p in self._chosen_paths() if os.path.lexists(p)])

    def _trash_paths(self, paths):
        if not paths:
            return
        what = f"「{os.path.basename(paths[0])}」" if len(paths) == 1 else f"{len(paths)} 個"
        answer = QMessageBox.question(
            self, APP_NAME,
            f"{what}をゴミ箱へ移します。\n\nゴミ箱から復元するか、「元に戻す」（Ctrl+Z）で戻せます。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        ops, failed = [], []
        for p in paths:
            try:
                ops.append(move_to_trash(p))
            except OSError as e:
                failed.append((p, e.strerror or str(e)))
        self.history.push(GroupOp("ゴミ箱へ移す", ops))
        for op in ops:
            prefix = op.path.rstrip("/") + "/"
            for path in [k for k in self.items if k == op.path or k.startswith(prefix)]:
                self._remove_item(self.items[path])
        self._update_undo_button()
        self._update_selection_buttons()
        if self.infos:
            self._update_count()
        self._show_message(f"{len(ops)} 個をゴミ箱へ移しました（「元に戻す」で戻せます）")
        self._report_failures(f"{len(ops)} 個をゴミ箱へ移しました。", failed)

    # ---- 写真・動画の情報 ----
    def _media_for(self, info):
        """写真・動画なら MediaInfo（覚えておいて、同じファイルは読み直さない）。"""
        if info is None or info.kind != "file" or info.error:
            return None
        if not (info.mime.startswith(("image/", "video/")) or info.mime in ("application/octet-stream",)):
            return None
        key = info.mtime
        cached = self._media_cache.get(info.path)
        if cached and cached[0] == key:
            return cached[1]
        media = mediainfo.read(info.path)
        if media is not None and media.kind == "photo" and not media.width:
            from PySide6.QtGui import QImageReader
            reader = QImageReader(info.path)
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid():
                media.width, media.height = size.width(), size.height()
                if media.orientation in (5, 6, 7, 8):
                    media.width, media.height = media.height, media.width
        if len(self._media_cache) > 2000:
            self._media_cache.clear()
        self._media_cache[info.path] = (key, media)
        return media

    def show_media_info(self):
        info = self._fresh_current()
        media = self._media_for(info)
        if media is None:
            self._show_message("写真・動画の情報は見つかりませんでした")
            return
        MediaInfoDialog(info.path, media, self).exec()

    def _doc_for(self, info):
        """PDF・Office 文書なら DocInfo（覚えておいて、同じファイルは読み直さない）。"""
        if info is None or info.kind != "file" or info.error or not _is_doc_mime(info):
            return None
        cached = self._doc_cache.get(info.path)
        if cached and cached[0] == info.mtime:
            return cached[1]
        doc = docinfo.read(info.path)
        if len(self._doc_cache) > 2000:
            self._doc_cache.clear()
        self._doc_cache[info.path] = (info.mtime, doc)
        return doc

    def show_doc_info(self):
        info = self._fresh_current()
        doc = self._doc_for(info)
        if doc is None:
            self._show_message("文書の情報は読み取れませんでした")
            return
        DocInfoDialog(info.path, doc, self).exec()

    def _is_media_path(self, path):
        info = self.infos.get(path)
        return info is not None and info.kind == "file" and info.mime.startswith(("image/", "video/"))

    def set_times_to_taken(self):
        paths = [p for p in self._chosen_paths()
                 if os.path.isfile(p) and not os.path.islink(p) and self._is_media_path(p)]
        if not paths:
            self._show_message("写真・動画を選んでください")
            return
        if len(paths) > 20:
            def work(progress, cancel):
                out = []
                for i, p in enumerate(paths):
                    if cancel.is_set():
                        return None
                    out.extend(mediainfo.plan_file_times([p]))
                    if i % 10 == 0:
                        progress(i / len(paths), os.path.basename(p))
                return out
            plan, error = run_job(self, f"{len(paths):,} 個の撮影日時を読んでいます", work)
            if error is not None:
                self._report_error("撮影日時を読めませんでした。", error)
                return
            if plan is None:
                return
        else:
            plan = mediainfo.plan_file_times(paths)
        dialog = TakenTimesDialog(plan, self)
        if dialog.exec() != TakenTimesDialog.Accepted or not dialog.changes:
            return
        group, failed = bulk_set_mtimes([(p, mediainfo.mtime_ns(t)) for p, _, t in dialog.changes])
        if group.ops:
            self.history.push(group)
        self._refresh_paths([p for p, _, _ in plan])
        self._show_message(f"{len(group.ops)} 個の更新日時を撮影日時に合わせました（「元に戻す」で戻せます）")
        self._report_failures(f"{len(group.ops)} 個の日時を合わせました。", failed)

    def folder_stats(self, folder=None):
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, "集計するフォルダーを選んでください",
                                                      os.path.expanduser("~"))
            if not folder:
                return
        self._reload_dict()
        db = self.db

        def work(progress, cancel):
            return folderstats.scan(folder, db, progress, cancel)

        stats, error = run_job(self, f"「{os.path.basename(folder) or folder}」の中身を集計しています", work)
        if error is not None:
            self._report_error("集計できませんでした。", error)
            return
        if stats is None:
            return
        if stats.files == 0:
            self._show_message("このフォルダーにはファイルがありません")
            return
        dialog = FolderStatsDialog(stats, format_size_short, self)
        if dialog.exec() != FolderStatsDialog.Accepted or not dialog.chosen:
            return
        chosen = dialog.chosen
        if len(chosen) > FOLDER_LIMIT:
            QMessageBox.information(
                self, APP_NAME, f"数が多いため、最初の {FOLDER_LIMIT:,} 個だけ一覧に入れます。")
            chosen = chosen[:FOLDER_LIMIT]
        self.add_paths(chosen, remember=False)
        if dialog.chosen_label in ("mismatch", "noext"):
            index = self.filter_combo.findData("fix")
            if index >= 0:
                self.filter_combo.setCurrentIndex(index)
            self.select_visible()
            how = "「この拡張子に直す」" if len(chosen) == 1 else "「拡張子をまとめて直す」"
            self._show_message(f"{len(chosen):,} 個を一覧に入れました。{how}で直せます")
        else:
            self._show_message(f"{len(chosen):,} 個を一覧に入れました")

    # ---- 文字コードの変換・分割・結合 ----
    def _is_text_path(self, path):
        info = self.infos.get(path)
        if info is None:
            return False
        return info.kind == "file" and (info.mime.startswith("text/") or info.status == OK_TEXT
                                        or info.mime == "application/json")

    def convert_texts(self):
        paths = [p for p in self._chosen_files() if self._is_text_path(p)]
        if not paths:
            self._show_message("変換できるテキストを選んでください")
            return
        dialog = ConvertDialog(paths, self)
        if dialog.exec() != ConvertDialog.Accepted:
            return
        ops, written, failed = convert.apply(dialog.items)
        self.history.push(GroupOp("文字コードの変換", ops))
        new_files = [w for p, w in written.items() if w != p]
        self._refresh_paths([p for p, w in written.items() if w == p])
        if new_files:
            self.add_paths(new_files, remember=False)
        self._update_undo_button()
        self._show_message(f"{len(written)} 個を変換しました（「元に戻す」で戻せます）")
        self._report_failures(f"{len(written)} 個を変換しました。", failed)

    def split_current(self):
        files = self._chosen_files()
        if len(files) != 1:
            self._show_message("分けるファイルを1つ選んでください")
            return
        path = files[0]
        dialog = SplitDialog(path, self)
        if dialog.exec() != SplitDialog.Accepted:
            return
        size, dest, checksum = dialog.piece_size(), dialog.dest.text(), dialog.checksum.isChecked()
        made, error = run_job(self, f"分割しています：{os.path.basename(path)}",
                              lambda progress, cancel: splitjoin.split_file(path, size, dest, progress, cancel,
                                                                            write_checksum=checksum))
        if isinstance(error, splitjoin.Cancelled):
            self._show_message("分割を中止しました（作りかけのものは消しました）")
            return
        if isinstance(error, splitjoin.SplitError):
            QMessageBox.warning(self, APP_NAME, f"分割できませんでした。\n{error}")
            return
        if error is not None:
            self._report_error("分割できませんでした。", error)
            return
        pieces = [m for m in made if splitjoin.is_piece(m)]
        self.add_paths(pieces, remember=False)
        self._show_message(f"{len(pieces)} 個に分けました（元のファイルはそのまま残っています）")

    def join_current(self):
        files = self._chosen_files()
        if not files or not splitjoin.is_piece(files[0]):
            self._show_message("「名前.001」のような分割ファイルを選んでください")
            return
        try:
            series = splitjoin.find_series(files[0])
        except (OSError, splitjoin.SplitError) as e:
            QMessageBox.warning(self, APP_NAME, f"結合できませんでした。\n{e}")
            return
        if series.missing:
            shown = "、".join(f"{n:03d}" for n in series.missing[:10])
            QMessageBox.warning(self, APP_NAME, f"足りない番号があるため、結合できません：{shown}")
            return
        answer = QMessageBox.question(
            self, APP_NAME,
            f"{len(series.pieces)} 個をつないで「{series.name}」を作ります（{format_size(series.total_size)}）。\n"
            + ("チェック用の値があるので、元どおりになったか確かめます。" if series.checksum
               else "チェック用の値（.sha256）がないので、元どおりかは確かめられません。"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if answer != QMessageBox.Yes:
            return
        result, error = run_job(self, f"結合しています：{series.name}",
                                lambda progress, cancel: splitjoin.join_series(series, None, progress, cancel))
        if isinstance(error, splitjoin.Cancelled):
            self._show_message("結合を中止しました（作りかけのものは消しました）")
            return
        if error is not None:
            if isinstance(error, splitjoin.SplitError):
                QMessageBox.warning(self, APP_NAME, f"結合できませんでした。\n{error}")
            else:
                self._report_error("結合できませんでした。", error)
            return
        out, verified = result
        self.add_paths([out], remember=False)
        if verified is False:
            QMessageBox.warning(self, APP_NAME,
                                f"「{os.path.basename(out)}」を作りましたが、チェック用の値と合いません。\n"
                                "分割ファイルのどれかが壊れているか、別のファイルが混ざっているかもしれません。")
        else:
            extra = "（元どおりであることを確かめました）" if verified else ""
            self._show_message(f"「{os.path.basename(out)}」を作りました{extra}")

    # ---- ハッシュ値・比較・同じ中身 ----
    def _chosen_files(self):
        return [p for p in self._chosen_paths() if os.path.isfile(p) and not os.path.islink(p)]

    def show_hashes(self):
        paths = self._chosen_files()
        if not paths:
            self._show_message("ハッシュ値を調べられるのはファイルだけです")
            return
        results, error = run_job(self, f"ハッシュ値を計算しています（{len(paths)} 個）",
                                 lambda progress, cancel: hashing.hash_files(paths, progress, cancel))
        if isinstance(error, hashing.Cancelled):
            self._show_message("ハッシュ値の計算を中止しました")
            return
        if error is not None:
            self._report_error("ハッシュ値を計算できませんでした。", error)
            return
        HashDialog(results, self).exec()

    def compare_two(self):
        paths = self._chosen_files()
        if len(paths) != 2:
            QMessageBox.information(self, APP_NAME, "比べるファイルを2つ選んでください（Ctrl を押しながらクリック）。")
            return
        a, b = paths
        result, error = run_job(self, "2つのファイルを比べています",
                                lambda progress, cancel: hashing.compare_files(a, b, progress, cancel))
        if isinstance(error, hashing.Cancelled):
            return
        if error is not None:
            self._report_error("比べられませんでした。", error)
            return
        texts = None
        infos = [inspect(p, self.db) for p in paths]
        is_text = all(i.mime.startswith("text/") or i.status == OK_TEXT or i.mime == "application/json"
                      for i in infos)
        if not result.same and is_text and max(result.size_a, result.size_b) <= CompareDialog.MAX_TEXT:
            texts = []
            for p in paths:
                with open(p, "rb") as f:
                    data = f.read()
                texts.append(textenc.decode(data, textenc.detect(data)))
        CompareDialog(a, b, result, texts, self).exec()

    def find_duplicates(self, from_folder=False):
        if from_folder:
            folder = QFileDialog.getExistingDirectory(self, "同じ中身のファイルを探すフォルダーを選ぶ",
                                                      os.path.expanduser("~"))
            if not folder:
                return
            roots = [folder]
        else:
            roots = self._selected_in_order() if len(self._sel()) > 0 else []
            if len(roots) <= 1 and not any(os.path.isdir(r) for r in roots):
                # 選んでいない（1つだけ）ときは、一覧に見えているもの全部から探す
                roots = [self.infos[i.data(0, PATH_ROLE)].path for i in self._visible_items()
                         if i.data(0, PATH_ROLE) in self.infos]
            if not roots:
                return

        def work(progress, cancel):
            progress(None, "ファイルを集めています")
            files = hashing.collect_files(roots, cancel=cancel)
            return len(files), hashing.find_duplicates(files, progress, cancel)

        result, error = run_job(self, "同じ中身のファイルを探しています", work)
        if isinstance(error, hashing.Cancelled):
            self._show_message("探すのを中止しました")
            return
        if error is not None:
            self._report_error("探せませんでした。", error)
            return
        count, groups = result
        if not groups:
            QMessageBox.information(self, APP_NAME,
                                    f"同じ中身のファイルは見つかりませんでした（{count:,} 個を調べました）。")
            return
        dialog = DuplicatesDialog(groups, self)
        if dialog.exec() != DuplicatesDialog.Accepted or dialog.action is None:
            return
        action, paths = dialog.action
        if action == "trash":
            self._trash_paths(paths)
        else:
            self.add_paths(paths, remember=False)

    def toggle_select_all(self):
        total = len(self._visible_items())
        if total and len(self._sel()) == total:
            self.list.clearSelection()
        else:
            self.select_visible()
        self.list.setFocus()

    def _update_selection_buttons(self):
        """複数選んだときのボタンの文字と、まとめて直すボタンの表示。"""
        count = len(self._sel())
        total = len(self._visible_items())
        multi = count > 1
        self.select_all_button.setEnabled(total > 0)
        self.select_all_button.setText("選択を解除" if total > 1 and count == total else "すべて選択")
        current = self._current_info()
        self.rename_button.setEnabled(multi or (current is not None and current.kind != "missing"))
        self.rename_button.setText(f"名前変更（{count}）" if multi else "名前変更")
        self.rename_button.setToolTip("選んだものの名前をまとめて変えます（連番・置き換え・日時・ランダム）"
                                      if multi else "名前を変える（F2）。右クリックの「まとめてリネーム」もあります")
        self.mode_button.setText(f"属性（{count}）" if multi else "属性")
        self.times_button.setText(f"日時（{count}）" if multi else "日時")
        n = len(self._bulk_candidates())
        self.bulk_fix_button.setText(f"拡張子をまとめて直す（{n}）")
        self.bulk_fix_button.setVisible(n > 1 or (n == 1 and multi))
        self._update_pack_buttons()

    # ---- 履歴・情報 ----
    def show_history(self):
        dialog = HistoryDialog(self.recent, self.settings.value("keep_history", True, type=bool), self)
        accepted = dialog.exec() == HistoryDialog.Accepted
        self.settings.setValue("keep_history", dialog.keep_history())
        if not dialog.keep_history():
            self.recent.clear()
        if accepted:
            paths = dialog.selected_paths()
            if paths:
                self.add_paths(paths)

    def _sync_nautilus_action(self):
        self.nautilus_action.blockSignals(True)
        self.nautilus_action.setChecked(nautilus.is_installed())
        self.nautilus_action.blockSignals(False)

    def _toggle_nautilus(self, on):
        try:
            if on:
                nautilus.install()
                QMessageBox.information(
                    self, APP_NAME,
                    "登録しました。\nファイル画面でファイルを右クリック →「スクリプト」→"
                    f"「{nautilus.SCRIPT_NAME}」で、極み窓に送れます。\n"
                    "（メニューに出ないときは、ファイル画面を一度閉じて開き直してください）")
            else:
                nautilus.uninstall()
                self._show_message("右クリックメニューから外しました")
        except OSError as e:
            self._warn("登録を変更できませんでした。", e)
        self._sync_nautilus_action()

    def show_about(self):
        box = QMessageBox(self)
        box.setWindowTitle(f"{APP_NAME}について")
        box.setTextFormat(Qt.RichText)
        box.setText(about_text())
        box.setTextInteractionFlags(Qt.TextBrowserInteraction)  # リンクを押せるように
        if os.path.exists(ICON_PATH):
            box.setIconPixmap(QIcon(ICON_PATH).pixmap(64, 64))
        box.exec()

    def bring_to_front(self):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def _show_message(self, text):
        self.statusBar().setStyleSheet("")
        self.statusBar().showMessage(text, 10000)

    # ---- 詳細表示 ----
    def _show_current(self, current, _previous):
        if current is None:
            self._show_info(None)
        else:
            self._show_info(self.infos.get(current.data(0, PATH_ROLE)))

    def _show_banner(self, info):
        if info is None or info.status is None:
            self.banner.hide()
            return
        fg, bg = BANNER_STYLE[info.status]
        self.banner.setStyleSheet(
            f"QLabel {{ color: {fg}; background: {bg}; border-radius: 6px;"
            " padding: 6px 8px; font-weight: bold; }"
        )
        self.banner.setText(_banner_text(info))
        self.banner.show()

    def _show_fix_row(self, info):
        if info is not None and info.txt_name:
            self.fix_combo.clear()
            self.fix_combo.addItem(info.txt_name, TXT)
            self.fix_label.setText("新しい名前：")
            self.fix_button.setText(".txt にする")
            self.fix_button.setToolTip("テキストなので、.txt にしておくと他のソフトでも開きやすくなります（任意）")
            self.fix_row.show()
            return
        self.fix_label.setText("正しい拡張子：")
        self.fix_button.setToolTip("")
        if info is None or info.status not in (MISMATCH, NOEXT, MAYBE) or not info.suggestions:
            self.fix_row.hide()
            return
        self.fix_combo.clear()
        for ext in info.suggestions:
            self.fix_combo.addItem(_ext_label(ext), ext)
        self.fix_button.setText("拡張子を付ける" if info.status == NOEXT else "この拡張子に直す")
        self.fix_row.show()

    def _show_info(self, info):
        self._show_banner(info)
        self._show_fix_row(info)
        usable = info is not None and info.kind not in ("missing",)
        self.view_button.setEnabled(usable and info.kind == "file")
        self.rename_button.setEnabled(usable)
        self.mode_button.setEnabled(usable and info.kind != "symlink")
        self.times_button.setEnabled(usable and info.kind != "symlink")
        self._update_selection_buttons()
        f = self.fields
        if info is None:
            for label in f.values():
                label.setText("")
                label.setStyleSheet("")
            return
        f["name"].setText(info.name)
        f["folder"].setText(os.path.dirname(info.path))
        f["size"].setText(format_size(info.size) if info.kind == "file" else "")
        f["mtime"].setText(info.mtime.strftime("%Y-%m-%d %H:%M:%S") if info.mtime else "")
        media = self._media_for(info)
        doc = None if media else self._doc_for(info)
        if doc is not None:
            self.field_labels["media"].setText("文書の情報：")
            f["media"].setText(doc.summary())
            f["media"].setStyleSheet(f"color: {RED};" if doc.encrypted or doc.has_macro else "")
        else:
            self.field_labels["media"].setText("撮影情報：")
            f["media"].setText(media.summary() if media else "")
            f["media"].setStyleSheet("")
        f["mode"].setText(
            f"{format_mode(info.mode)}　{info.owner}:{info.group}" if info.mtime and info.kind != "symlink" else ""
        )
        if info.error:
            f["type"].setStyleSheet(f"color: {RED};")
            f["type"].setText(info.error)
        else:
            f["type"].setStyleSheet("")
            text = info.type_name or "（辞書にない形式）"
            if info.from_signature:
                text += "　※辞書の先頭バイト列で判別"
            f["type"].setText(text)
        f["description"].setText(info.description if len(info.description) <= 100
                                 else info.description[:99] + "…")
        f["description"].setToolTip(info.description if len(info.description) > 100 else "")
        f["mime"].setText(info.mime)
        is_text = info.mime.startswith("text/") or info.status == OK_TEXT
        f["encoding"].setText(info.encoding if is_text else "")
        if info.kind == "file" and not info.error:
            f["current_ext"].setText(_ext_label(info.current_ext))
            exts = [e for e in info.suggestions if e]
            if info.status == OK and info.current_ext:
                exts = [info.current_ext] + exts
            f["candidates"].setText("  ".join("." + e for e in exts) if exts else "（判別できず）")
        else:
            f["current_ext"].setText("")
            f["candidates"].setText("")
        self._fit_labels()
        # 画面の配置が決まったあとで、もう一度高さを合わせる
        QTimer.singleShot(0, self._fit_labels)

    def _fit_labels(self):
        # 折り返した文字が切れないよう、各欄の高さを内容に合わせる
        for label in self.fields.values():
            width = label.width()
            if width < 50:
                continue  # まだ配置が決まっていない
            label.setMinimumHeight(0)  # 前のファイルの高さが残らないように一度戻す
            label.setMinimumHeight(max(0, label.heightForWidth(width)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_labels()

    def closeEvent(self, event):
        self.settings.setValue("geometry", self.saveGeometry())
        convert.remove_session_backups()  # 元に戻す用の控えは、閉じたら要らない
        super().closeEvent(event)
