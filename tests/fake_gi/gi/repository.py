"""Scripted AT-SPI and GLib stand-ins for bin/fvcorrect.py subprocess tests.

The script and outcome paths come from FAKE_ATSPI_SCRIPT and FAKE_OUTCOME_PATH.
No real accessibility bus, desktop or Voxtype is involved.
"""

import json
import os
import select
import time

_state = {
    "callback": None,
    "quit": False,
    "timers": [],
    "watchers": [],
    "registered": set(),
    "realized": set(),
}

IO_IN = 1
IO_HUP = 8
IO_ERR = 16
PRIORITY_DEFAULT = 0


class _Source:
    def __init__(self, pid, path, full_text):
        self._pid = pid
        self.path = path
        self.full_text = full_text
        self._id = abs(hash((pid, path))) % 100000

    def get_process_id(self):
        return self._pid

    def get_id(self):
        return self._id


class _Event:
    def __init__(self, event_type, source, detail1=0, detail2=0, any_data=""):
        self.type = event_type
        # The real Atspi.Event carries the accessible in sender; source is only
        # a fallback here for events built before that difference was clear.
        self.sender = source
        self.source = source
        self.detail1 = detail1
        self.detail2 = detail2
        self.any_data = any_data


class _EventListener:
    def register(self, event_type):
        _state["registered"].add(event_type)
        return True


class _LazyAccessible:
    """GTK4-like accessible that realizes a child only when it is fetched.

    Calls to get_child_count do not realize children; get_child_at_index is the
    query a screen reader makes and the only one that gives the child an AT-SPI
    context that can emit text-changed signals.
    """

    def __init__(self, path, children=None):
        self.path = path
        self._children = list(children or [])

    def get_child_count(self):
        return len(self._children)

    def get_child_at_index(self, index):
        if index < 0 or index >= len(self._children):
            return None
        child = self._children[index]
        _state["realized"].add(child.path)
        return child


class _LazyDesktop(_LazyAccessible):
    pass


def _lazy_app(app_path="/org/a11y/atspi/accessible/app",
              frame_path="/org/a11y/atspi/accessible/frame",
              text_path="/org/a11y/atspi/accessible/5"):
    text = _LazyAccessible(text_path)
    frame = _LazyAccessible(frame_path, [text])
    return _LazyAccessible(app_path, [frame])


def _lazy_mode():
    return os.environ.get("FAKE_ATSPI_LAZY", "0") == "1"


def _wake_mode():
    return os.environ.get("FAKE_ATSPI_WAKE", "0") == "1"


class _WakeFrame(_LazyAccessible):
    """Chromium-like frame: its text tree exists only after GetAttributes."""

    def __init__(self, path, children=None):
        super().__init__(path, children)
        self._awake = False

    def get_attributes(self):
        self._awake = True
        _state["woken"] = True
        return {}

    def get_child_count(self):
        return len(self._children) if self._awake else 0

    def get_child_at_index(self, index):
        if not self._awake or index < 0 or index >= len(self._children):
            return None
        child = self._children[index]
        _state["realized"].add(child.path)
        return child


class _Text:
    @staticmethod
    def get_text(source, start, end):
        _state["text_reads"] = _state.get("text_reads", 0) + 1
        fail_until = int(os.environ.get("FAKE_ATSPI_FIRST_READ_FAILS", "0") or 0)
        if _state["text_reads"] <= fail_until:
            # Mirrors GTK announcing a change before its accessible object is
            # registered on the bus; bin/fvcorrect.py retries the read.
            raise RuntimeError("the source accessible is not registered yet")
        return source.full_text


class Atspi:
    Text = _Text
    EventListener = _EventListener

    @staticmethod
    def init():
        return 0

    @staticmethod
    def event_quit():
        _state["quit"] = True

    @staticmethod
    def get_desktop(index=0):
        children = []
        if _wake_mode():
            text = _LazyAccessible("/org/a11y/atspi/accessible/5")
            frame = _WakeFrame("/org/a11y/atspi/accessible/frame", [text])
            app = _LazyAccessible("/org/a11y/atspi/accessible/app", [frame])
            children.append(app)
        elif _lazy_mode() and os.environ.get("FAKE_ATSPI_LAZY_INITIAL", "1") != "0":
            children.append(_lazy_app(
                os.environ.get("FAKE_ATSPI_LAZY_APP_PATH", "/org/a11y/atspi/accessible/app"),
                os.environ.get("FAKE_ATSPI_LAZY_FRAME_PATH", "/org/a11y/atspi/accessible/frame"),
                os.environ.get("FAKE_ATSPI_LAZY_TEXT_PATH", "/org/a11y/atspi/accessible/5"),
            ))
        return _LazyDesktop("/org/a11y/atspi/accessible/root", children)


class GLib:
    IO_IN = IO_IN
    IO_HUP = IO_HUP
    IO_ERR = IO_ERR
    PRIORITY_DEFAULT = PRIORITY_DEFAULT

    @staticmethod
    def timeout_add(interval, callback):
        seconds = max(1, int(interval)) / 1000.0
        _state["timers"].append({
            "interval": seconds,
            "due": time.monotonic() + seconds,
            "callback": callback,
        })
        return len(_state["timers"])

    @staticmethod
    def io_add_watch(fd, conditions, callback):
        _state["watchers"].append({"fd": fd, "callback": callback})
        return len(_state["watchers"])

    @staticmethod
    def unix_signal_add(priority, signum, callback):
        return 0


def _listener_new(callback):
    _state["callback"] = callback
    return _EventListener()


Atspi.EventListener.new = staticmethod(_listener_new)


def _run_action(action):
    kind = action.get("kind")
    if kind == "event":
        source = _Source(action.get("pid", 1), action.get("path", "/org/a11y/atspi/accessible/1"), action.get("text", ""))
        if _lazy_mode() and source.path not in _state["realized"]:
            # Mirrors GTK4: a text widget without a realized accessible context
            # emits no text-changed signal at all.
            return
        if _wake_mode() and not _state.get("woken"):
            # Mirrors Chromium: no renderer text events until a frame is woken.
            return
        if action.get("event") == "insert":
            event = _Event(
                "object:text-changed:insert",
                source,
                action.get("offset", 0),
                action.get("length", len(action.get("data", ""))),
                action.get("data", ""),
            )
        elif action.get("event") == "update":
            event = _Event("object:text-changed:update", source)
        else:
            event = _Event("object:text-changed:delete", source, action.get("offset", 0), action.get("length", 0), action.get("data", ""))
        if event.type not in _state["registered"]:
            return
        callback = _state["callback"]
        if callback is not None:
            callback(event)
    elif kind == "children_changed":
        app = _lazy_app(
            action.get("app_path", "/org/a11y/atspi/accessible/app"),
            action.get("frame_path", "/org/a11y/atspi/accessible/frame"),
            action.get("text_path", "/org/a11y/atspi/accessible/5"),
        )
        event = _Event(
            "object:children-changed:add",
            _LazyDesktop("/org/a11y/atspi/accessible/root"),
            action.get("index", 0),
            0,
            app,
        )
        if event.type not in _state["registered"]:
            return
        callback = _state["callback"]
        if callback is not None:
            callback(event)
    elif kind == "outcome":
        payload = dict(action.get("payload", {}))
        payload.setdefault("at_ms", int(time.time() * 1000))
        path = os.environ["FAKE_OUTCOME_PATH"]
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        os.replace(temporary, path)


def _event_main():
    script_path = os.environ["FAKE_ATSPI_SCRIPT"]
    with open(script_path, "r", encoding="utf-8") as handle:
        actions = json.load(handle)
    actions = sorted(actions, key=lambda item: item.get("at_ms", 0))
    start = time.monotonic()
    _state["quit"] = False

    def next_due():
        """Earliest due action or timer by scheduled time.

        A slow process can wake after several items became due at once. Running
        them in scheduled order keeps a timer at 100 ms ahead of an action at
        120 ms, so a scripted outcome is always polled before the edits after it.
        """
        now = time.monotonic()
        action = actions[0] if actions else None
        action_at = start + action.get("at_ms", 0) / 1000.0 if action is not None else None
        timer = None
        for item in _state["timers"]:
            if item["due"] <= now and (timer is None or item["due"] < timer["due"]):
                timer = item
        timer_at = timer["due"] if timer is not None else None
        action_due = action is not None and action_at <= now
        if not action_due and timer is None:
            return None, None
        if timer is not None and (not action_due or timer_at <= action_at):
            timer["due"] = timer_at + timer["interval"]
            return "timer", timer
        return "action", actions.pop(0)

    while not _state["quit"]:
        while not _state["quit"]:
            kind, item = next_due()
            if kind is None:
                break
            if kind == "action":
                _run_action(item)
                continue
            try:
                keep = item["callback"]()
            except Exception:
                keep = True
            if keep is False and item in _state["timers"]:
                _state["timers"].remove(item)
        if _state["quit"]:
            break
        fds = [watch["fd"] for watch in _state["watchers"]]
        now = time.monotonic()
        deadlines = [timer["due"] for timer in _state["timers"]]
        if actions:
            deadlines.append(start + actions[0].get("at_ms", 0) / 1000.0)
        timeout = 0.02
        if deadlines:
            timeout = min(timeout, max(0.0, min(deadlines) - now))
        if fds:
            readable, _, _ = select.select(fds, [], [], timeout)
            for fd in readable:
                for watch in list(_state["watchers"]):
                    if watch["fd"] != fd:
                        continue
                    try:
                        keep = watch["callback"](fd, IO_IN)
                    except Exception:
                        keep = False
                    if keep is False and watch in _state["watchers"]:
                        _state["watchers"].remove(watch)
        else:
            time.sleep(timeout)


Atspi.event_main = staticmethod(_event_main)
