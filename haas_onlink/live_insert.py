"""Pure diff logic for live text insertion (typed -> new) with backspace limits."""

from __future__ import annotations

import logging
from typing import Callable, Protocol

log = logging.getLogger("haas_onlink.live_insert")


def sanitize(text: str) -> str:
    """Drop control characters (newlines etc.) so what we type equals what we track."""
    return "".join(ch for ch in text if ch >= " " and ch != "\x7f" and not ("\x80" <= ch <= "\x9f"))


def compute_diff(
    typed: str, new: str, max_backspace: int = 10, rewrite_allowed: bool = True
) -> tuple[int, str]:
    """Return (backspaces, to_type), counted in Python code points.

    If a rewrite is needed but not allowed / over the limit, only append
    new[len(typed):] (typed text is left as is).
    """
    p = 0
    n = min(len(typed), len(new))
    while p < n and typed[p] == new[p]:
        p += 1
    if len(typed) > p:
        need = len(typed) - p
        if rewrite_allowed and need <= max_backspace:
            return need, new[p:]
        return 0, new[len(typed):]
    return 0, new[p:]


class Sender(Protocol):
    def __call__(self, backspaces: int, text: str) -> None: ...


class LiveInserter:
    """Tracks what has been typed and sends diffs; holds output while modifiers are down."""

    def __init__(
        self,
        send: Callable[[int, str], None],
        modifiers: Callable[[], object],
        max_backspace: int = 10,
        typed: str = "",
    ):
        self._send = send
        self._modifiers = modifiers
        self.max_backspace = max_backspace
        self.typed = typed  # seed (carry-over): counted as already in the field, nothing is sent
        self.rewrite_allowed = True
        self._override: int | None = None  # one-shot extended backspace allowance
        self._target = ""
        self.rewrites_skipped = 0

    def disable_rewrite(self) -> None:
        self.rewrite_allowed = False

    @property
    def override_pending(self) -> bool:
        return self._override is not None

    def clear_override(self) -> None:
        self._override = None

    def would_block(self, new_text: str, max_backspace: int | None = None) -> bool:
        """True if new_text needs a rewrite (Backspace) that is disabled or over the limit."""
        t = sanitize(new_text)
        ov = max_backspace if max_backspace is not None else self._override
        limit = self.max_backspace if ov is None else max(self.max_backspace, ov)
        p = 0
        n = min(len(self.typed), len(t))
        while p < n and self.typed[p] == t[p]:
            p += 1
        need = len(self.typed) - p
        return need > 0 and (not self.rewrite_allowed or need > limit)

    @property
    def pending(self) -> bool:
        return self._diff() != (0, "")

    def _diff(self) -> tuple[int, str]:
        return compute_diff(
            self.typed,
            self._target,
            self.max_backspace if self._override is None else max(self.max_backspace, self._override),
            self.rewrite_allowed,
        )

    def update(self, new_text: str, max_backspace: int | None = None) -> bool:
        """Set the latest full text and try to apply. True if nothing is left pending.

        max_backspace: one-shot extended Backspace allowance (used for corrections); it stays
        valid until the target is fully applied, then the normal limit applies again.
        """
        self._target = sanitize(new_text)
        if max_backspace is not None:
            self._override = max_backspace
        return self.sync()

    def sync(self) -> bool:
        bs, text = self._diff()
        if bs == 0 and not text:
            self._override = None
            return True
        if self._modifiers():
            return False  # hold until modifiers are released
        # note a skipped rewrite (append-only) for the log
        p = 0
        n = min(len(self.typed), len(self._target))
        while p < n and self.typed[p] == self._target[p]:
            p += 1
        if len(self.typed) > p and bs == 0:
            self.rewrites_skipped += 1
            log.info("rewrite skipped (append only), need=%d", len(self.typed) - p)
        try:
            res = self._send(bs, text)
        except OSError as e:
            # Partial send: record only what actually went out and stop rewriting.
            prog = getattr(e, "progress", None)
            if prog:
                self._apply(prog[0], text, prog[1])
            self.rewrite_allowed = False
            raise
        bs_done, ch_done = (bs, len(text)) if res is None else res
        self._apply(bs_done, text, ch_done)
        if not self.pending:
            self._override = None
            return True
        return False

    def _apply(self, bs_done: int, text: str, ch_done: int) -> None:
        keep = len(self.typed) - bs_done
        self.typed = self.typed[:keep] + (text[:ch_done] if bs_done >= 0 else "")
