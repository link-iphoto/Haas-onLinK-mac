"""Recording state machine: Idle / Recording / Finalizing / Error (dependencies injected)."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from enum import Enum
from types import SimpleNamespace
from typing import Callable, Protocol

import numpy as np

from .correction import EditBuffer, find_target, parse_correction
from .focus import CHANGED, NO_TARGET, PASSWORD, PASSWORD_CHECK_FAILED, SECURE_INPUT
from .ime import ImeSession, NullIme
from .misdict import apply_dictionary
from .longpress import (
    CANCEL, MODE_HANDSFREE, MODE_PTT, OTHER_DOWN, RCTRL_DOWN, RSHIFT_DOWN, RSHIFT_UP,
    START_HANDSFREE, START_PTT, STOP, TAP_DISCARD, GestureDetector, KeyEvent,
)

log = logging.getLogger("haas_onlink.controller")


class State(str, Enum):
    IDLE = "idle"
    RECORDING = "recording"
    FINALIZING = "finalizing"
    ERROR = "error"


class Notifier(Protocol):
    def set_state(self, state: str, message: str) -> None: ...
    def set_text(self, text: str) -> None: ...
    def set_last_result(self, text: str) -> None: ...


_REASON_MSG = {
    PASSWORD: "パスワード欄のため入力しません",
    CHANGED: "入力先が変わったため停止しました",
    NO_TARGET: "入力先が見つかりません",
    PASSWORD_CHECK_FAILED: "パスワード欄でないか確認できないため停止しました",
    SECURE_INPUT: "Secure Input が有効なため入力しません(パスワード欄など)",
}
DISCARD = "__discard__"
CANCEL_MSG = "__cancel__"
PARSE_FAIL_MSG = "⚠ 訂正の形が分かりません(「XじゃなくてY」)"
REWRITE_OFF_MSG = "⚠ 入力欄を直接操作したため訂正できません"
BLOCKED_MSG = "入力を送れませんでした。メニューバーの「最後の結果をコピー」を使ってください"


def _concat(chunks: list) -> np.ndarray:
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)


@dataclass
class _Carry:
    tail: str
    t: float
    key: tuple
    caret: tuple


class Controller:
    def __init__(
        self,
        *,
        recorder,
        engine,
        inserter_factory: Callable[[], object],
        guard,
        notifier: Notifier,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        tap_ms: int = 250,
        double_tap_ms: int = 350,
        max_record_seconds: float = 300,
        log_text: bool = False,
        engine_ready: bool = True,
        modifier_wait_seconds: float = 3.0,
        rctrl_down_fn: Callable[[], bool] | None = None,
        ime=None,
        while_waiting: Callable[[], None] | None = None,
        rshift_down_fn: Callable[[], bool] | None = None,
        correction_window_seconds: float = 30,
        correction_max_backspace: int = 40,
        correction_log=None,
        misdict=None,
        key_label: str = "右Command",
        live_preview: bool = True,
    ):
        self._key_label = key_label
        # False: push-to-talk only records while held and recognizes once on release
        self._live_preview = live_preview
        self._misdict = misdict
        self._mis_entries: tuple = ()
        self._recent: deque = deque(maxlen=10)
        self._rshift_down_fn = rshift_down_fn
        self._rshift_held = False  # correction armed (a fresh press while recording)
        self._rshift_phys = False  # physical state, tracked in every controller state
        self._rshift_lost_ticks = 0
        self._snap = None  # EditBuffer state from before the pending (unsent) corrections
        self._pairs: list[tuple[str, str]] = []  # applied (wrong, right), in order
        self._deferred: list[dict] = []  # their log records, written once they are committed
        self._corr_window = correction_window_seconds
        self._corr_max_bs = correction_max_backspace
        self._corr_log = correction_log
        self._carry: _Carry | None = None
        self._prefix = ""
        self._edit: EditBuffer | None = None
        self._corr_count = 0
        self._ime = ime if ime is not None else NullIme()
        self._ime_session: ImeSession | None = None
        # Called repeatedly while this (main) thread waits for the recording thread; the Mac app
        # runs queued main-thread work (input-source switching) there so the two never deadlock.
        self._while_waiting = while_waiting
        self._rctrl_down_fn = rctrl_down_fn
        self._lost_up_ticks = 0
        self._session = None
        self._inserter = None
        self._recorder = recorder
        self._engine = engine
        self._inserter_factory = inserter_factory
        self._guard = guard
        self._notifier = notifier
        self._clock = clock
        self._sleep = sleep
        self._max_seconds = max_record_seconds
        self._log_text = log_text
        self._engine_ready = engine_ready
        self._mod_wait = modifier_wait_seconds
        self._detector = GestureDetector(tap_ms, double_tap_ms)
        self._key_down_t: float | None = None
        self._mode = MODE_HANDSFREE
        self._lock = threading.Lock()
        self._state = State.IDLE
        self._stop = threading.Event()
        self._user_typed = threading.Event()
        self._reason = ""
        self._thread: threading.Thread | None = None
        self.last_result = ""
        self.history: list[State] = [State.IDLE]

    @property
    def recent_results(self) -> list[str]:
        """Recent final results, newest first (memory only)."""
        return list(reversed(self._recent))

    # ---- public API -------------------------------------------------
    @property
    def state(self) -> State:
        return self._state

    def set_engine_ready(self, ready: bool) -> None:
        self._engine_ready = ready

    def handle_event(self, ev: KeyEvent) -> None:
        if ev.kind == RCTRL_DOWN and not ev.injected:
            self._key_down_t = ev.t
        if ev.kind == RSHIFT_DOWN and not ev.injected:
            was_down = self._rshift_phys
            self._rshift_phys = True
            if self._state == State.RECORDING and not was_down and not self._rshift_held:
                self._rshift_held = True  # only a fresh press arms it (not auto-repeat)
                self._rshift_lost_ticks = 0
        if ev.kind == RSHIFT_UP and not ev.injected:
            self._rshift_phys = False
            self._rshift_held = False
        if ev.kind == OTHER_DOWN and not ev.injected and not ev.is_modifier:
            if self._state in (State.RECORDING, State.FINALIZING):
                self._user_typed.set()
            elif self._state == State.IDLE:
                self._carry = None  # the user typed: the previous result is no longer at the caret
        for act in self._detector.feed(ev):
            self._dispatch(act)

    @property
    def live_preview(self) -> bool:
        return self._live_preview

    def set_live_preview(self, on: bool) -> None:
        """Applies from the next recording."""
        self._live_preview = bool(on)

    def set_hold_key(self, key_label: str, down_fn: Callable[[], bool] | None) -> None:
        """New hold key: its label and 'is it physically down'. Call only while idle and released."""
        self._key_label = key_label
        self._rctrl_down_fn = down_fn

    @property
    def idle_and_released(self) -> bool:
        return self._state == State.IDLE and not self._detector.held

    def tick(self, now: float | None = None) -> None:
        # Lost key-up resync: the tap thinks the hold key is held but the OS says it is up.
        # Require several consecutive ticks so a just-queued real key-up is not pre-empted.
        if self._rctrl_down_fn is not None and self._detector.held:
            if not self._rctrl_down_fn():
                self._lost_up_ticks += 1
                if self._lost_up_ticks >= 3:
                    log.debug("lost right-Ctrl key-up; resetting detector")
                    for act in self._detector.lost_up(self._clock() if now is None else now):
                        self._dispatch(act)
                    self._lost_up_ticks = 0
            else:
                self._lost_up_ticks = 0
        else:
            self._lost_up_ticks = 0
        # Same for right Shift (correction cue): 3 consecutive "up" readings = released.
        if self._rshift_down_fn is not None and (self._rshift_phys or self._rshift_held):
            if not self._rshift_down_fn():
                self._rshift_lost_ticks += 1
                if self._rshift_lost_ticks >= 3:
                    log.debug("lost right-Shift key-up; treating as released")
                    self._rshift_held = False
                    self._rshift_phys = False
                    self._rshift_lost_ticks = 0
            else:
                self._rshift_lost_ticks = 0
        else:
            self._rshift_lost_ticks = 0

    def start_recording(self, mode: str = MODE_HANDSFREE) -> bool:
        """Start only from Idle, and only from a gesture event (never automatically)."""
        with self._lock:
            if self._state == State.FINALIZING:
                self._notifier.set_state("warn", "確定処理中です。しばらくお待ちください")
                return False
            if self._state != State.IDLE:
                return False
            if not self._engine_ready:
                self._notifier.set_state("warn", "モデルを読み込み中です。しばらくお待ちください")
                return False
            ok, why = self._guard.begin()
            if not ok:
                msg = _REASON_MSG.get(why, "入力先を確認できません")
                log.info("start refused: %s", why)
                self._notifier.set_state("warn", f"⚠ {msg}(録音しません)")
                return False
            self._prefix = self._take_carry()
            self._mis_entries = self._misdict.snapshot() if self._misdict is not None else ()
            self._rshift_held = False
            self._stop.clear()
            self._user_typed.clear()
            self._reason = ""
            self._session = None
            self._inserter = None
            self._ime_session = None
            self._set_state(State.RECORDING)
            self._mode = mode
            self._detector.set_recording(mode)
            thread = threading.Thread(target=self._run, name="recording", daemon=True)
            self._thread = thread
        try:
            thread.start()
        except Exception as e:
            log.exception("could not start recording thread")
            self._detector.set_recording(None)
            self._set_state(State.IDLE)
            try:
                self._notifier.set_state("error", f"⚠ 録音を開始できませんでした: {e}")
            except Exception:
                log.exception("notifier failed")
            return False
        return True

    def request_stop(self, reason: str = "user") -> None:
        if self._state == State.RECORDING and not self._stop.is_set():
            self._reason = reason
            self._stop.set()

    def shutdown(self, timeout: float = 5.0) -> None:
        self.request_stop("abort")
        t = self._thread
        if t is not None:
            self._join(t, timeout)

    def _join(self, t: threading.Thread, timeout: float) -> None:
        if self._while_waiting is None:
            t.join(timeout)
            return
        end = time.monotonic() + timeout
        while t.is_alive() and time.monotonic() < end:
            try:
                self._while_waiting()
            except Exception:
                log.exception("while_waiting failed")
            t.join(0.005)

    def wait_idle(self, timeout: float = 5.0) -> bool:
        t = self._thread
        if t is not None:
            t.join(timeout)
            return not t.is_alive()
        return True

    # ---- internals --------------------------------------------------
    def _discard(self, reason: str, timeout: float = 2.0) -> None:
        """Drop the current recording without flush/insert; returns once the worker is done."""
        self.request_stop(reason)
        t = self._thread
        if t is not None and t is not threading.current_thread():
            self._join(t, timeout)

    def _dispatch(self, act: str) -> None:
        if act == START_PTT:
            self.start_recording(MODE_PTT)
        elif act == START_HANDSFREE:
            if self._state == State.RECORDING:
                self._discard("discard")
            self.start_recording(MODE_HANDSFREE)
        elif act == STOP:
            self.request_stop("user")
        elif act == TAP_DISCARD:
            self._discard("discard")
        elif act == CANCEL:
            self._discard("cancel")

    def _set_state(self, st: State) -> None:
        self._state = st
        self.history.append(st)
        log.info("state -> %s", st.value)

    def _run(self) -> None:
        t_start = self._clock()
        error: Exception | None = None
        message = ""
        try:
            try:
                message = self._record_and_finalize(t_start)
            except Exception as e:  # noqa: BLE001 - must never die silently
                error = e
                log.exception("recording failed")
                self._carry = None
                self._save_partial_result()
            try:
                self._recorder.stop()
            except Exception:
                log.exception("recorder.stop failed")
            try:
                if self._ime_session is not None:
                    self._ime_session.restore(self._sleep)
            except Exception:
                log.exception("IME restore failed")
            try:
                if error is not None:
                    self._set_state(State.ERROR)
                    self._notifier.set_state("error", f"⚠ エラー: {error}")
                elif message == DISCARD:
                    self._notifier.set_state("hidden", "")
                elif message == CANCEL_MSG:
                    self._notifier.set_state("cancel", "キャンセルしました")
                elif message:
                    kind = "warn" if message.startswith("⚠") else "idle"
                    self._notifier.set_state(kind, message)
            except Exception:
                log.exception("notifier failed")
        finally:
            self._detector.set_recording(None, keep_tap=self._reason == "discard")
            self._set_state(State.IDLE)

    def _mis(self, text: str, live: bool = False) -> str:
        """Apply the dictionary. `live` (streaming) holds back a trailing partial match."""
        if not self._mis_entries:
            return text
        return apply_dictionary(text, self._mis_entries, hold_partial=live)[0]

    def _set_last(self, text: str, inserted: bool = False) -> None:
        self.last_result = text
        if inserted and text:
            self._recent.append(text)
        self._notifier.set_last_result(text)

    def _save_partial_result(self) -> None:
        try:
            text = self._mis(getattr(self._session, "text", "") or "")
            if self._edit is not None:
                text = self._edit.display(text)
            typed = getattr(self._inserter, "typed", "") or ""
            rest = text[len(typed):] if text.startswith(typed) else text
            if rest:
                self._set_last(rest)
        except Exception:
            log.exception("could not save partial result")

    # ---- carry-over of the previous result (spec 5.5) ----------------
    def _take_carry(self) -> str:
        """Called right after guard.begin() succeeded. Returns the text to carry (or "")."""
        c = self._carry
        if c is None:
            return ""
        try:
            if self._corr_window <= 0 or self._clock() - c.t > self._corr_window:
                raise ValueError("expired")
            key_fn = getattr(self._guard, "target_key", None)
            caret_fn = getattr(self._guard, "current_caret", None)
            if key_fn is None or caret_fn is None:
                raise ValueError("guard cannot identify the target")
            caret = caret_fn()
            if key_fn() != c.key or caret is None or tuple(caret) != c.caret:
                raise ValueError("target or caret changed")
        except Exception as e:
            log.debug("carry-over rejected: %s", e)
            self._carry = None
            return ""
        return c.tail  # kept until this recording ends (a discard leaves it for the next one)

    def _save_carry(self, typed: str) -> None:
        self._carry = None
        if self._corr_window <= 0 or not typed:
            return
        key_fn = getattr(self._guard, "target_key", None)
        caret_fn = getattr(self._guard, "current_caret", None)
        if key_fn is None or caret_fn is None:
            return
        try:
            self._sleep(0.05)  # let the target app move its caret after our input
            caret = caret_fn()
            if caret is None or self._user_typed.is_set():
                return
            self._carry = _Carry(
                typed[-self._corr_max_bs:], self._clock(), key_fn(), tuple(caret)
            )
            if self._user_typed.is_set():  # a key arrived while we were saving
                self._carry = None
        except Exception:
            log.exception("could not save carry-over")

    # ---- spoken correction (spec 5) ----------------------------------
    def _apply_correction(self, utterance, edit, inserter, raw, mode) -> tuple[bool, str]:
        """Parse, locate and apply one correction to the edit buffer.

        Returns (applied, panel_message). Empty utterances are ignored (False, "").
        """
        utt = (utterance or "").strip()
        if not utt:
            return False, ""

        def rec(**kw):
            if self._corr_log is not None:
                self._corr_log.record(mode=mode, utterance=utt, **kw)

        parsed = parse_correction(utt)
        if parsed is None:
            rec(error="parse")
            return False, PARSE_FAIL_MSG
        wrong, right = parsed
        disp = edit.display(raw)
        sent = len(inserter.typed)
        m = find_target(disp, wrong, max(0, sent - self._corr_max_bs))
        if m is None:
            rec(wrong=wrong, right=right, error="not_found")
            return False, f"⚠ 「{wrong}」が見つかりません"
        matched = disp[m.start:m.end]
        in_prev = m.start < edit.prefix_len
        info = dict(wrong=wrong, right=right, matched=matched, match=m.kind, score=m.score,
                    in_previous=in_prev)
        touches_field = mode == MODE_HANDSFREE or m.start < sent
        if touches_field and (
            not inserter.rewrite_allowed
            or self._user_typed.is_set()
            or getattr(self._guard, "caret_moved", False)
        ):
            rec(error="rewrite_disabled", **info)
            return False, REWRITE_OFF_MSG
        if self._snap is None:
            self._snap = edit.snapshot()
        new_disp = edit.apply(raw, m.start, m.end, right)
        self._corr_count += 1
        self._pairs.append((wrong, right))
        k = m.start + len(right)
        self._deferred.append(dict(
            mode=mode, utterance=utt, before=new_disp[max(0, m.start - 10):m.start],
            after=new_disp[k:k + 10], applied=True, **info))
        log.info("correction applied (%s, score %.2f)", m.kind, m.score)
        return True, f"✎ {wrong}→{right}"

    def _commit_corrections(self) -> None:
        """The pending corrections reached the field (or the final result): log them."""
        if self._corr_log is not None:
            for kw in self._deferred:
                self._corr_log.record(**kw)
        self._deferred = []
        self._snap = None

    def _undo_corrections(self, edit, inserter) -> None:
        """The rewrite can no longer be sent: restore the text from before the corrections."""
        if self._snap is not None:
            edit.restore(self._snap)
        inserter.clear_override()
        self._corr_count = max(0, self._corr_count - len(self._deferred))
        self._pairs = []
        if self._corr_log is not None:
            for kw in self._deferred:
                self._corr_log.record(**{**kw, "applied": False, "error": "rewrite_disabled"})
        log.info("corrections undone: rewrite not possible")
        self._deferred = []
        self._snap = None

    def _rewrite_blocked_now(self, inserter) -> bool:
        return (
            not inserter.rewrite_allowed
            or self._user_typed.is_set()
            or bool(getattr(self._guard, "caret_moved", False))
        )

    def _rebuild_edit(self, edit, final_raw, inserter):
        """PTT: re-apply the corrections to the flushed text (it may differ from what was shown).

        Returns a fresh buffer if every (wrong, right) pair is found again, else `edit`.
        """
        fresh = EditBuffer(self._prefix)
        snap = fresh.snapshot()
        sent = len(inserter.typed)
        for wrong, right in self._pairs:
            m = find_target(
                fresh.display(final_raw), wrong, max(0, sent - self._corr_max_bs)
            )
            if m is None:
                log.debug("correction rebuild failed for %r; keeping the incremental buffer", wrong)
                return edit
            fresh.apply(final_raw, m.start, m.end, right)
        self._edit = fresh
        if self._snap is not None:
            self._snap = snap
        return fresh

    def _say(self, msg: str) -> None:
        if msg:
            try:
                self._notifier.set_state("recording", msg)
            except Exception:
                log.exception("notifier failed")

    def _transcribe_or_stream(self, audio: np.ndarray) -> str:
        """One-shot recognition; if it fails (e.g. not enough memory for the offline recognizer),
        recognize the same audio with a streaming session so nothing is lost."""
        try:
            return self._engine.transcribe(audio)
        except Exception:
            log.exception("one-shot recognition failed; falling back to streaming")
        s = self._engine.new_session()
        for i in range(0, len(audio), 1600):
            s.push(audio[i:i + 1600])
            s.process()
        return s.flush()

    def _record_and_finalize(self, t_start: float) -> str:
        self._recorder.start()
        if self._key_down_t is not None:
            log.info("mic ready in %.0f ms", (self._clock() - self._key_down_t) * 1000)
        if not self._stop.is_set():
            self._notifier.set_state(
                "recording",
                "● 録音中(離すと入力)" if self._mode == MODE_PTT else f"● ハンズフリー録音中({self._key_label}で停止)",
            )
        mode = self._mode
        # Push-to-talk without live preview: only record now, recognize once on release.
        offline = mode == MODE_PTT and not self._live_preview
        session = self._session = None if offline else self._engine.new_session()
        main_audio: list = []  # offline only
        segments: list = []  # offline only: one audio list per right-Shift press
        segment = None  # offline only: the list being filled while right Shift is held

        def collect(chunk) -> None:
            if segment is not None:
                segment.append(chunk)
                main_audio.append(np.zeros_like(chunk))  # silence keeps word boundaries
            else:
                main_audio.append(chunk)

        inserter = self._inserter = self._inserter_factory()
        seed = self._prefix
        edit = self._edit = EditBuffer(seed)
        if seed:
            inserter.typed = seed  # already in the field; nothing is sent
        self._corr_count = 0
        self._snap = None
        self._deferred = []
        self._pairs = []
        old_carry = self._carry
        corr = None  # correction session (only while right Shift is held)
        ext_pending = False
        rebase = getattr(self._guard, "rebase_caret", None)
        ime = self._ime_session = ImeSession(
            self._ime, lambda: getattr(self._guard, "target_hwnd", 0)
        )
        ime.begin()
        last_text = ""
        while not self._stop.is_set():
            if self._clock() - t_start >= self._max_seconds:
                self.request_stop("max")
                break
            chunk = self._recorder.read(0.05)
            want = self._rshift_held
            if offline:
                if want and segment is None:
                    segment = []
                    segments.append(segment)
                    self._notifier.set_text("✎ 訂正の言葉を聞いています")
                elif not want and segment is not None:
                    segment = None
                    self._notifier.set_text("")
                    self._say("✎ 訂正は離した時に反映します")
                if chunk is not None and len(chunk):
                    collect(chunk)
                if self._user_typed.is_set() and inserter.rewrite_allowed:
                    inserter.disable_rewrite()
                ok, why = self._guard.check()
                if not ok:
                    self.request_stop(why)
                    break
                continue
            if want and corr is None:
                corr = self._engine.new_session()
            elif not want and corr is not None:
                utter = corr.flush()
                corr = None
                applied, msg = self._apply_correction(utter, edit, inserter, self._mis(session.text, True), mode)
                ext_pending = ext_pending or applied
                self._say(msg)
            if chunk is not None and len(chunk):
                if corr is not None:
                    corr.push(chunk)
                    corr.process()
                    session.push(np.zeros_like(chunk))  # same length of silence keeps timing
                else:
                    session.push(chunk)
                session.process()
            if self._user_typed.is_set() and inserter.rewrite_allowed:
                inserter.disable_rewrite()
            text = edit.display(self._mis(session.text, True))
            shown = ("✎ " + corr.text) if corr is not None else text
            if shown != last_text:
                last_text = shown
                self._notifier.set_text(shown)
            ok, why = self._guard.check()
            if not ok:
                self.request_stop(why)
                break
            if mode == MODE_PTT:
                continue  # push-to-talk: panel only, insert once at the end
            if corr is not None:
                # Right Shift is swallowed by the hook, so the inserter's physical modifier check
                # no longer holds output during a correction: hold here. The extended diff is
                # sent on the first iteration after release (corr is None again, ext_pending set).
                continue
            if getattr(self._guard, "caret_moved", False) and inserter.rewrite_allowed:
                log.info("caret moved unexpectedly; rewrite disabled")
                inserter.disable_rewrite()
            if self._snap is not None and inserter.would_block(
                text, self._corr_max_bs if ext_pending else None
            ):
                # The rewrite can no longer be sent: undo instead of appending a misaligned tail.
                self._undo_corrections(edit, inserter)
                ext_pending = False
                text = edit.display(self._mis(session.text, True))
                self._say(REWRITE_OFF_MSG)
            before = inserter.typed
            if text != before:
                ime.ensure_closed()
            try:
                inserter.update(text, self._corr_max_bs if ext_pending else None)
                ext_pending = False
            except OSError:
                log.exception("SendInput failed")
                self.request_stop("blocked")
                break
            if self._snap is not None and not inserter.override_pending:
                self._commit_corrections()
            if rebase is not None and inserter.typed != before:
                rebase()

        # ---- finalize ----
        reason = self._reason or "user"
        if reason in ("discard", "cancel"):
            # Drop audio and result (and any correction session): no flush, no insert,
            # no last_result. The carry-over of the previous result is kept.
            self._recorder.stop()
            log.info("recording dropped: reason=%s", reason)
            self._deferred, self._snap = [], None
            if self._user_typed.is_set():
                self._carry = None  # the field changed under the carried text
            return DISCARD if reason == "discard" else CANCEL_MSG
        self._carry = None
        self._set_state(State.FINALIZING)
        self._detector.set_recording(None)  # a long press now gets a "finalizing" warning
        self._notifier.set_state("finalizing", "確定処理中")
        self._recorder.stop()
        while True:
            chunk = self._recorder.read(0)
            if chunk is None:
                break
            if len(chunk):
                if offline:
                    collect(chunk)
                    continue
                if corr is not None:
                    corr.push(chunk)
                    corr.process()
                    session.push(np.zeros_like(chunk))
                else:
                    session.push(chunk)
                session.process()
        if offline:
            final_raw = "" if reason == "abort" else self._transcribe_or_stream(_concat(main_audio))
            # kept for _save_partial_result() if recognizing a correction fails below
            self._session = SimpleNamespace(text=final_raw)
        else:
            final_raw = session.flush()
        if self._mis_entries:
            final_raw, n_mis = apply_dictionary(final_raw, self._mis_entries)
            if n_mis:
                log.info("misrecognition dictionary: %d replacement(s)%s", n_mis,
                         f" text={final_raw!r}" if self._log_text else "")
        stop_warn = ""
        if corr is not None and reason != "abort":
            utter = corr.flush()
            applied, msg = self._apply_correction(utter, edit, inserter, final_raw, mode)
            ext_pending = ext_pending or applied
            stop_warn = msg if msg.startswith("⚠") else ""
        corr = None
        if offline and reason != "abort":
            # Corrections are applied to the whole final text, so if the wrong word occurs again
            # after the point of the correction, the last occurrence is chosen (a known limit).
            for seg in segments:
                try:
                    utter = self._engine.transcribe(_concat(seg))
                except Exception:
                    log.exception("recognizing a correction failed; keeping the text without it")
                    stop_warn = "⚠ 訂正の言葉を認識できませんでした"
                    continue
                applied, msg = self._apply_correction(utter, edit, inserter, final_raw, mode)
                ext_pending = ext_pending or applied
                if msg.startswith("⚠"):
                    stop_warn = msg
        if mode == MODE_PTT and not offline and self._pairs:
            edit = self._rebuild_edit(edit, final_raw, inserter)
        final = edit.display(final_raw)
        k = self._corr_count
        self._notifier.set_text(final)
        duration = self._clock() - t_start
        log.info(
            "recording finished: reason=%s duration=%.1fs chars=%d corrections=%d%s",
            reason, duration, len(final), k, f" text={final!r}" if self._log_text else "",
        )
        if reason == "abort":
            return ""

        if reason in ("user", "max"):
            ok, why = self._guard.check(force=True)
            if not ok:
                reason = why
        if reason in ("user", "max"):
            if self._user_typed.is_set() or getattr(self._guard, "caret_moved", False):
                inserter.disable_rewrite()
            if self._snap is not None and inserter.would_block(
                final, self._corr_max_bs if (ext_pending or k) else None
            ):
                self._undo_corrections(edit, inserter)  # the user typed after the correction
                ext_pending = False
                final = edit.display(final_raw)
                k = self._corr_count
                self._notifier.set_text(final)
                stop_warn = REWRITE_OFF_MSG
            try:
                if final != inserter.typed:
                    ime.ensure_closed()
                inserter.update(final, self._corr_max_bs if (ext_pending or k) else None)
                deadline = self._clock() + self._mod_wait
                while not inserter.sync() and self._clock() < deadline:
                    self._sleep(0.02)
                if inserter.pending:
                    reason = "modifier"
            except OSError:
                log.exception("SendInput failed")
                reason = "blocked"
            self._commit_corrections()
            if reason in ("user", "max"):
                body = edit.body(final_raw)
                self._set_last(body, inserted=True)
                if not body and not k:
                    if not self._user_typed.is_set():
                        self._carry = old_carry  # nothing was sent: the carry stays usable
                    return "認識結果なし"
                note = ""
                if inserter.typed != final:
                    note = "(一部は修正できませんでした)"
                elif reason == "max":
                    note = "(最大録音時間で停止)"
                if (
                    inserter.typed == final
                    and not self._user_typed.is_set()
                    and inserter.rewrite_allowed
                    and not getattr(self._guard, "caret_moved", False)
                ):
                    self._save_carry(inserter.typed)
                if stop_warn:
                    note += f"({stop_warn.lstrip('⚠ ')})"
                n = max(0, len(inserter.typed) - edit.prefix_len)
                if n == 0 and k:
                    return "✓ 訂正しました" + note
                return f"✓ {n}文字を挿入" + (f"(訂正{k}件)" if k else "") + note

        self._commit_corrections()
        # Not (fully) inserted: keep the remainder for the user.
        typed = inserter.typed
        remainder = final[len(typed):] if final.startswith(typed) else final
        self._set_last(remainder)
        if reason == "blocked":
            return f"⚠ {BLOCKED_MSG}"
        why_msg = _REASON_MSG.get(reason, "修飾キーが押されたままのため入力できませんでした")
        return f"⚠ {why_msg}。残り{len(remainder)}文字はメニューバーの「最後の結果をコピー」から"
