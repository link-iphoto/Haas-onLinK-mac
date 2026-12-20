"""Misrecognition dictionary: fixed wrong -> right replacements (spec 6)."""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

log = logging.getLogger("haas_onlink.misdict")

MAX_WRONG_LEN = 30


def apply_dictionary(text: str, entries, hold_partial: bool = False) -> tuple[str, int]:
    """Replace each `wrong` with `right`: longest wrong first, left to right, no overlaps.

    `entries` is an iterable of (wrong, right); store snapshots are already sorted longest
    first (sorting again is a cheap no-op for them, and keeps unsorted input correct).
    With `hold_partial` (live streaming), a trailing part of `text` that is a proper prefix of
    some `wrong` is left out of the result, so half-recognized words are not typed before the
    replacement is known. Returns (new_text, replacement_count).
    """
    pairs = sorted(((w, r) for w, r in entries if w), key=lambda p: -len(p[0]))
    if not pairs or not text:
        return text, 0
    out: list[str] = []
    count = 0
    i, n = 0, len(text)
    while i < n:
        if hold_partial:
            rest = text[i:]
            if any(len(w) > len(rest) and w.startswith(rest) for w, _ in pairs):
                break
        for w, r in pairs:
            if text.startswith(w, i):
                out.append(r)
                i += len(w)
                count += 1
                break
        else:
            out.append(text[i])
            i += 1
    return "".join(out), count


class MisrecognitionStore:
    def __init__(self, path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._entries: list[tuple[str, str, str]] = []  # (wrong, right, added)
        self._backup_pending = False
        self.load_error = ""
        self.load()

    def load(self) -> None:
        with self._lock:
            self._entries = []
            self.load_error = ""
            if not self._path.exists():
                return
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                items = data["entries"]
                loaded = []
                for e in items:
                    w, r = e["wrong"], e["right"]
                    if not isinstance(w, str) or not isinstance(r, str) or not w:
                        raise ValueError("bad entry")
                    loaded.append((w, r, str(e.get("added", ""))))
                self._entries = loaded
            except Exception as e:  # corrupt: treat as empty, back up before the next save
                log.exception("misrecognition dictionary unreadable: %s", self._path)
                self.load_error = f"辞書ファイルを読み込めませんでした({e})"
                self._backup_pending = True

    def entries(self) -> list[tuple[str, str]]:
        with self._lock:
            return [(w, r) for w, r, _ in self._entries]

    def snapshot(self) -> tuple:
        with self._lock:
            return tuple(sorted(((w, r) for w, r, _ in self._entries), key=lambda p: -len(p[0])))

    @staticmethod
    def validate(wrong: str, right: str) -> tuple[str, str]:
        wrong, right = wrong.strip(), right.strip()
        if not wrong or not right:
            raise ValueError("「誤り」と「正しい」の両方を入力してください")
        if wrong == right:
            raise ValueError("「誤り」と「正しい」が同じです")
        if len(wrong) > MAX_WRONG_LEN:
            raise ValueError(f"「誤り」は{MAX_WRONG_LEN}文字以内にしてください")
        return wrong, right

    def add(self, wrong: str, right: str) -> None:
        wrong, right = self.validate(wrong, right)
        with self._lock:
            old = list(self._entries)
            now = datetime.now().isoformat(timespec="seconds")
            self._entries = [e for e in old if e[0] != wrong] + [(wrong, right, now)]
            self._save_or_revert(old)

    def remove(self, wrong: str) -> None:
        with self._lock:
            old = list(self._entries)
            self._entries = [e for e in old if e[0] != wrong]
            if len(self._entries) != len(old):
                self._save_or_revert(old)

    def _save_or_revert(self, old) -> None:
        try:
            self._save()
        except Exception as e:
            self._entries = old
            log.exception("could not save misrecognition dictionary")
            raise ValueError(f"保存できませんでした({e})") from e

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if self._backup_pending and self._path.exists():
            stamp = datetime.now().strftime("%Y%m%d%H%M%S")
            os.replace(self._path, self._path.with_name(f"{self._path.name}.bak-{stamp}"))
            self._backup_pending = False
        data = {"entries": [{"wrong": w, "right": r, "added": a} for w, r, a in self._entries]}
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)
