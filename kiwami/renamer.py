"""まとめてリネーム：新しい名前の計算（変更前後の一覧）と、その実行。

やり方:
- number  連番（写真_001、写真_002 …）
- replace 名前の中の文字を置き換える
- affix   名前の前後に文字を付け足す
- date    撮影日時（なければ更新日時）から名前を作る
- random  ランダムな名前にする

実行するときは、新しい名前どうしが入れ替わる場合（a→b と b→a、001→002 …）でも
上書きしないよう、いったん仮の名前にしてから本当の名前にする。
"""

import os
import random
import re
import secrets
import string
from dataclasses import dataclass, field
from datetime import datetime

from . import mediainfo
from .detect import split_name
from .fileops import GroupOp, check_name, rename

DATE_FORMATS = [
    ("%Y-%m-%d_%H%M%S", "2026-12-06_143012"),
    ("%Y%m%d_%H%M%S", "20261206_143012"),
    ("%Y-%m-%d %H.%M.%S", "2026-12-06 14.30.12"),
    ("%Y年%m月%d日 %H時%M分%S秒", "2026年12月06日 14時30分12秒"),
    ("%Y-%m-%d", "2026-12-06（日付だけ）"),
]
CHARSETS = {
    "lower": ("英小文字と数字", string.ascii_lowercase + string.digits),
    "alnum": ("英大文字・小文字と数字", string.ascii_letters + string.digits),
    "digits": ("数字だけ", string.digits),
}
ORDERS = {
    "list": "一覧の順",
    "name": "名前の順",
    "mtime": "更新日時の順",
    "taken": "撮影日時の順（なければ更新日時）",
}


@dataclass
class Rule:
    mode: str = "number"
    keep_ext: bool = True
    order: str = "list"
    # 連番
    base: str = ""
    start: int = 1
    digits: int = 3
    sep: str = "_"
    number_first: bool = False
    # 置き換え
    find: str = ""
    repl: str = ""
    case_sensitive: bool = True
    # 付け足し
    prefix: str = ""
    suffix: str = ""
    # 撮影日時
    date_fmt: str = DATE_FORMATS[0][0]
    fallback_mtime: bool = True
    # ランダム
    length: int = 12
    charset: str = "lower"


@dataclass
class PlanItem:
    path: str
    old: str
    new: str
    problem: str = ""  # これがあるものは変更しない
    note: str = ""  # 補足（「更新日時を使用」など）

    @property
    def changes(self):
        return not self.problem and self.new != self.old


@dataclass
class Result:
    group: GroupOp
    moved: dict = field(default_factory=dict)  # 古いパス → 新しいパス
    failed: list = field(default_factory=list)  # (パス, 理由)


def _mtime(path):
    try:
        return datetime.fromtimestamp(os.lstat(path).st_mtime)
    except OSError:
        return None


def _natural_key(name):
    """「写真2」が「写真10」より先に来るように、数字は数として比べる。"""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t.casefold()) for t in re.split(r"(\d+)", name)]


def ordered(paths, order, taken=mediainfo.taken_at):
    if order == "name":
        return sorted(paths, key=lambda p: _natural_key(os.path.basename(p)))
    if order == "mtime":
        return sorted(paths, key=lambda p: (_mtime(p) or datetime.min, os.path.basename(p)))
    if order == "taken":
        return sorted(paths, key=lambda p: (taken(p) or _mtime(p) or datetime.min, os.path.basename(p)))
    return list(paths)


def make_plan(paths, rule, rng=None, taken=mediainfo.taken_at):
    """変更前後の一覧（PlanItem の並び）を作る。ファイルはまだ変えない。"""
    rng = rng or secrets.SystemRandom()
    items = []
    used_random = set()
    for i, path in enumerate(ordered(paths, rule.order, taken)):
        name = os.path.basename(path.rstrip("/"))
        is_dir = os.path.isdir(path) and not os.path.islink(path)
        stem, ext = split_name(name) if (rule.keep_ext and not is_dir) else (name, "")
        note = ""
        problem = ""

        if rule.mode == "number":
            num = f"{rule.start + i:0{max(1, rule.digits)}d}"
            if not rule.base:
                new_stem = num
            elif rule.number_first:
                new_stem = f"{num}{rule.sep}{rule.base}"
            else:
                new_stem = f"{rule.base}{rule.sep}{num}"
        elif rule.mode == "replace":
            if rule.find:
                flags = 0 if rule.case_sensitive else re.IGNORECASE
                new_stem = re.sub(re.escape(rule.find), lambda _m: rule.repl, stem, flags=flags)
            else:
                new_stem = stem
        elif rule.mode == "affix":
            new_stem = f"{rule.prefix}{stem}{rule.suffix}"
        elif rule.mode == "date":
            when = taken(path)
            if when is None and rule.fallback_mtime:
                when = _mtime(path)
                note = "撮影日時がないので更新日時を使用"
            if when is None:
                new_stem = stem
                problem = "撮影日時が記録されていません"
            else:
                new_stem = when.strftime(rule.date_fmt)
        elif rule.mode == "random":
            chars = CHARSETS.get(rule.charset, CHARSETS["lower"])[1]
            length = max(4, min(64, rule.length))
            while True:
                new_stem = "".join(rng.choice(chars) for _ in range(length))
                if new_stem not in used_random:
                    used_random.add(new_stem)
                    break
        else:
            raise ValueError(f"知らないやり方です: {rule.mode}")

        new = f"{new_stem}.{ext}" if ext else new_stem
        if not problem:
            problem = check_name(new)
        items.append(PlanItem(path, name, new, problem, note))

    _find_conflicts(items, auto_number=(rule.mode == "date"))
    return items


def _find_conflicts(items, auto_number):
    """同じ名前になるもの・すでにある別のファイルとぶつかるものを見つける。

    auto_number=True（撮影日時）のときは、同じ秒に撮った写真などに「_2」「_3」を付けて避ける。
    名前が変わらないもの・問題があって変えないものは、今の名前のまま残るので、それとも比べる。
    問題が見つかるたびに「変わらないもの」が増えるので、増えなくなるまで確かめ直す。
    """
    while True:
        moving = {it.path for it in items if it.changes}
        names = {}  # フォルダー → 使われる名前（大文字小文字を区別しない）
        for it in items:
            if not it.changes:
                names.setdefault(os.path.dirname(it.path), set()).add(it.old.casefold())
        new_problem = False
        for it in items:
            if not it.changes:
                continue
            folder = os.path.dirname(it.path)
            used = names.setdefault(folder, set())

            def clash(candidate):
                if candidate.casefold() in used:
                    return "ほかのファイルと同じ名前になります"
                target = os.path.join(folder, candidate)
                if os.path.lexists(target) and target not in moving:
                    try:
                        a, b = os.lstat(target), os.lstat(it.path)
                        if (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino):
                            return ""  # 大文字小文字だけの変更（同じファイル）
                    except OSError:
                        pass
                    return "同じ名前のファイルがすでにあります"
                return ""

            reason = clash(it.new)
            if reason and auto_number:
                stem, ext = split_name(it.new)
                for n in range(2, 10000):
                    candidate = f"{stem}_{n}" + (f".{ext}" if ext else "")
                    if not clash(candidate):
                        it.new = candidate
                        reason = ""
                        break
            if reason:
                it.problem = reason
                new_problem = True
                continue
            used.add(it.new.casefold())
        if not new_problem:
            return


def execute(plan, label="まとめてリネーム"):
    """変更前後の一覧どおりに名前を変える。問題のあるもの・変わらないものは飛ばす。"""
    todo = [it for it in plan if it.changes]
    result = Result(GroupOp(label, []))
    if not todo:
        return result
    sources = {it.path for it in todo}
    targets = {it.path: os.path.join(os.path.dirname(it.path), it.new) for it in todo}
    # 新しい名前が、これから変える別のファイルの今の名前と同じなら、2段階で変える
    two_step = any(t in sources and t != p for p, t in targets.items())
    ops = []
    if not two_step:
        for it in todo:
            try:
                new_path, op = rename(it.path, it.new)
            except (OSError, ValueError) as e:
                result.failed.append((it.path, _reason(e)))
                continue
            if op is not None:
                ops.append(op)
                result.moved[it.path] = new_path
        result.group = GroupOp(label, ops)
        return result

    token = secrets.token_hex(3)
    parked = []  # (元のパス, 仮のパス, 新しい名前)
    for i, it in enumerate(todo):
        temp_name = f".kiwami-rename-{token}-{i}"
        try:
            temp_path, op = rename(it.path, temp_name)
        except (OSError, ValueError) as e:
            result.failed.append((it.path, _reason(e)))
            continue
        ops.append(op)
        parked.append((it.path, temp_path, it.new))
    for original, temp_path, new in parked:
        try:
            new_path, op = rename(temp_path, new)
        except (OSError, ValueError) as e:
            result.failed.append((original, _reason(e)))
            # 本当の名前にできなかったものは、元の名前に戻しておく
            try:
                rename(temp_path, os.path.basename(original))
                ops = [o for o in ops if getattr(o, "new_path", None) != temp_path]
            except (OSError, ValueError):
                result.failed.append((original, f"仮の名前「{os.path.basename(temp_path)}」のまま残っています"))
            continue
        ops.append(op)
        result.moved[original] = new_path
    result.group = GroupOp(label, ops)
    return result


def _reason(e):
    if isinstance(e, FileExistsError):
        return "同じ名前のファイルがすでにあります"
    if isinstance(e, PermissionError):
        return "権限がありません"
    if isinstance(e, OSError) and e.strerror:
        return e.strerror
    return str(e)


def seeded(seed):
    """テスト用：決まった並びのランダム。"""
    return random.Random(seed)
