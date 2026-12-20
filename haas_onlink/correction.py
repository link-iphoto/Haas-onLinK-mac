"""Spoken corrections ("XじゃなくてY"): parsing, target search, edit buffer, local log.

Pure logic only (no Win32). See docs/correction-plan.md section 5.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

log = logging.getLogger("haas_onlink.correction")

# Longest first; the first one (in this order) that occurs in the utterance splits it.
SEPARATORS = tuple(
    sorted(
        ("じゃなくて", "じゃなく", "ではなくて", "ではなく", "やなくて", "やなく", "やのうて"),
        key=len,
        reverse=True,
    )
)
_STRIP_CHARS = "、。,.!?！？「」 　\t\r\n"
FUZZY_MIN_SCORE = 0.6
CONTEXT_CHARS = 10
MAX_WRONG_EXAMPLES = 10


def parse_correction(text: str) -> tuple[str, str] | None:
    """Split "XじゃなくてY" into (X, Y). None if no separator or either side is empty."""
    if not text:
        return None
    for sep in SEPARATORS:
        i = text.find(sep)
        if i < 0:
            continue
        wrong = text[:i].strip(_STRIP_CHARS)
        right = text[i + len(sep):].strip(_STRIP_CHARS)
        if wrong and right:
            return wrong, right
        return None
    return None


def _norm_char(ch: str) -> str:
    n = unicodedata.normalize("NFKC", ch)
    if len(n) != 1:
        n = ch  # keep indices aligned with the original text
    if "ァ" <= n <= "ヶ":  # katakana -> hiragana
        n = chr(ord(n) - 0x60)
    return n


def normalize(text: str) -> str:
    """NFKC + katakana->hiragana, one output char per input char (indices stay valid)."""
    return "".join(_norm_char(c) for c in text)


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    kind: str  # "exact" / "fuzzy"
    score: float


def find_target(text: str, wrong: str, search_from: int = 0) -> Match | None:
    """Best place in text[search_from:] for `wrong`. Indices refer to the original text."""
    nt, nw = normalize(text), normalize(wrong)
    if not nw:
        return None
    search_from = max(0, search_from)
    i = nt.rfind(nw, search_from)
    if i >= 0:
        return Match(i, i + len(nw), "exact", 1.0)
    best: Match | None = None
    lengths = sorted({max(1, len(nw) + d) for d in (-1, 0, 1)})
    for length in lengths:
        for start in range(search_from, len(nt) - length + 1):
            score = difflib.SequenceMatcher(None, nw, nt[start:start + length]).ratio()
            if score >= FUZZY_MIN_SCORE and (
                best is None or score > best.score or (score == best.score and start >= best.start)
            ):
                best = Match(start, start + length, "fuzzy", score)
    return best


class EditBuffer:
    """display = base + raw[mark:]; a correction folds the raw text so far into base.

    `prefix_len` is the length of the carried-over part at the start of base (the previous
    result); everything after it is what the current recording adds (`body`).
    """

    def __init__(self, prefix: str = ""):
        self.prefix = prefix
        self.base = prefix
        self.mark = 0
        self._head = ""
        self._plen = len(prefix)
        self._warned = False

    @property
    def prefix_len(self) -> int:
        return self._plen

    def _tail(self, raw: str) -> str:
        if not self.mark:
            return raw
        if raw.startswith(self._head):
            return raw[self.mark:]
        if not self._warned:
            self._warned = True
            log.debug("raw text changed before the correction mark")
        end = self._realign(raw)
        if end is not None:
            return raw[end:]
        cp = 0
        n = min(len(raw), len(self._head))
        while cp < n and raw[cp] == self._head[cp]:
            cp += 1
        return raw[min(self.mark, cp):]

    def _realign(self, raw: str) -> int | None:
        """End index in raw of the longest suffix of head (2-8 chars) that still occurs near
        the mark (within 10 chars, closest wins); None if there is none."""
        head = self._head
        for length in range(min(8, len(head)), 1, -1):
            suffix = head[-length:]
            best = None
            i = raw.find(suffix)
            while i >= 0:
                end = i + length
                if abs(end - self.mark) <= 10 and (
                    best is None or abs(end - self.mark) < abs(best - self.mark)
                ):
                    best = end
                i = raw.find(suffix, i + 1)
            if best is not None:
                return best
        return None

    def display(self, raw: str) -> str:
        return self.base + self._tail(raw)

    def body(self, raw: str) -> str:
        """The part of the display text added by this recording (after the carried prefix)."""
        return self.display(raw)[self._plen:]

    def apply(self, raw: str, start: int, end: int, right: str) -> str:
        """Replace display[start:end] with `right`; returns the new display text."""
        disp = self.display(raw)
        self.base = disp[:start] + right + disp[end:]
        if end <= self._plen:
            self._plen += len(right) - (end - start)
        elif start < self._plen:
            self._plen = start + len(right)
        self.mark = len(raw)
        self._head = raw
        self._warned = False
        return self.base

    def snapshot(self) -> tuple:
        return (self.base, self.mark, self._head, self._plen)

    def restore(self, snap: tuple) -> None:
        self.base, self.mark, self._head, self._plen = snap


def _surface(entry: str) -> str:
    return re.split("[=＝]", entry, maxsplit=1)[0].strip()


class CorrectionLog:
    """Appends corrections to data/corrections.jsonl and tracks vocabulary candidates."""

    def __init__(self, data_dir, enabled: bool = True, vocabulary=()):
        self.dir = Path(data_dir)
        self.enabled = enabled
        self.surfaces = {s for s in (_surface(v) for v in vocabulary) if s}

    @property
    def log_path(self) -> Path:
        return self.dir / "corrections.jsonl"

    @property
    def candidates_path(self) -> Path:
        return self.dir / "vocabulary_candidates.json"

    def record(
        self,
        *,
        mode: str,
        utterance: str,
        wrong: str = "",
        right: str = "",
        matched: str = "",
        match: str | None = None,
        score: float | None = None,
        before: str = "",
        after: str = "",
        in_previous: bool = False,
        applied: bool = False,
        error: str | None = None,
    ) -> None:
        if not self.enabled or not (utterance or "").strip():
            return
        try:
            ts = datetime.now().astimezone().isoformat(timespec="seconds")
            rec = {
                "ts": ts,
                "mode": mode,
                "utterance": utterance,
                "wrong": wrong,
                "right": right,
                "matched": matched,
                "match": match,
                "score": None if score is None else round(float(score), 3),
                "before": before,
                "after": after,
                "in_previous": in_previous,
                "applied": applied,
            }
            if error:
                rec["error"] = error
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if applied and right and right not in self.surfaces:
                self._add_candidate(right, wrong, ts)
        except Exception:
            log.exception("could not write correction log")

    def _add_candidate(self, right: str, wrong: str, ts: str) -> None:
        data: dict = {}
        try:
            with open(self.candidates_path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                data = loaded
        except FileNotFoundError:
            pass
        except Exception:
            log.warning("vocabulary_candidates.json unreadable; starting over")
        ent = data.get(right)
        if not isinstance(ent, dict):
            ent = {"count": 0, "wrong": [], "last": ts}
        ent["count"] = int(ent.get("count", 0)) + 1
        wl = ent.get("wrong") if isinstance(ent.get("wrong"), list) else []
        if wrong and wrong not in wl and len(wl) < MAX_WRONG_EXAMPLES:
            wl.append(wrong)
        ent["wrong"] = wl
        ent["last"] = ts
        data[right] = ent
        tmp = self.candidates_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.candidates_path)
