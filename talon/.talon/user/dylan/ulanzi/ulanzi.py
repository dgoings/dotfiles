"""Ulanzi AU05 keypad support.

Ulanzi Studio uses a single preset in which every control sends a fixed
"hyper" shortcut (ctrl+alt+shift+cmd + a letter). Talon decides what each
shortcut does based on the frontmost app: ulanzi.talon holds the global
controls and defaults, and apps/*.talon override them per app.
"""

import subprocess
import time

from talon import Module, actions, app, cron, ui

mod = Module()

# Apps where the voice key drives Claude Code's `/voice tap` (Space toggles it).
CLAUDE_CODE_TERMINALS = {"com.superlogical.rex", "com.mitchellh.ghostty"}

# Superwhisper's record toggle shortcut (set in Superwhisper's settings).
# Only sent while Superwhisper is running: otherwise the focused app gets it,
# and a terminal reads it as ctrl+Z (suspending Claude Code).
SUPERWHISPER_HOTKEY = "ctrl-alt-shift-z"
SUPERWHISPER_PROCESS = "superwhisper"

# The keypad is still holding ctrl/alt/shift/cmd when Talon sees the shortcut.
# Wait for it to let go so those modifiers don't get added to what we send
# (e.g. Up turning into cmd+Up, or scrolling turning into ctrl+scroll zoom).
RELEASE_DELAY = "80ms"

# T3 Code has its own dictation (its composer.dictation shortcut; tap to start,
# tap to stop). It puts the text in the message box without sending it.
T3_BUNDLE = "com.t3tools.t3code"
T3_DICTATION_KEY = "cmd-shift-d"
# T3 shows one of these buttons by the message box, which says whether it is
# recording (the Finish label can end with the shortcut, e.g. " (⇧⌘D)").
T3_IDLE_BUTTON = "Start voice input"
T3_RECORDING_BUTTON = "Finish voice input"
T3_MAX_NODES = 3000

# Devin Desktop has its own dictation too ("Record voice prompt"). The voice
# key presses its buttons by the message box: one to start, and one to stop
# and leave the text in the box (labels from Devin 3.18.2).
DEVIN_BUNDLE = "com.exafunction.windsurf"
DEVIN_RECORD_BUTTON = "Record voice prompt"
# The stop button is "Stop and edit" in a session, where a second button
# stops and sends. On the home and Ask Devin pages it is the only button and
# is called "Send voice message", though it too only fills in the box.
DEVIN_STOP_BUTTONS = ("Stop and edit", "Send voice message")
# Sent instead when neither button can be found. It only works in a session's
# message box, not on the Ask Devin page.
DEVIN_DICTATION_KEY = "cmd-shift-m"

# Claude Desktop and Claude Duet each have two mic modes. Dictate types what
# you say into the message box; the voice key toggles it. Voice mode is a
# spoken conversation that stays on; the knob press toggles it (see
# ulanzi_claude_knob_press). Both go through the app's own shortcuts.
CLAUDE_DESKTOP_BUNDLE = "com.anthropic.claudefordesktop"
CLAUDE_DUET_BUNDLE = "com.anthropic.aibo.macOS"
CLAUDE_APPS = {
    # Dictate is its "Dictation shortcut" setting; voice mode is Ctrl+Cmd+I.
    CLAUDE_DESKTOP_BUNDLE: {"dictate": "cmd-d", "voice": "ctrl-cmd-i"},
    # Its "Dictate" and "Talk with Claude" menu items.
    CLAUDE_DUET_BUNDLE: {"dictate": "cmd-d", "voice": "ctrl-cmd-t"},
}
# Button labels that say which state the app is in, when Talon can read its
# buttons. Claude Desktop stopped exposing them (seen 2026-12-12) and Duet's
# labels while recording are a guess, so anything unreadable falls back to
# remembering what the keys last did.
CLAUDE_DICTATING_BUTTONS = ("Stop dictation", "Finishing dictation")
CLAUDE_DICTATE_BUTTONS = ("Dictate", "Press and hold to record", "Start dictation")
CLAUDE_VOICE_START_BUTTONS = ("Use voice mode", "Talk with Claude")
CLAUDE_VOICE_END_BUTTONS = ("End conversation",)
CLAUDE_MAX_NODES = 6000
# While voice mode is on, check this often whether it ended some other way
# (the app's own button) so Talon can wake back up.
CLAUDE_VOICE_POLL = "2s"
# Voice mode takes a moment to connect before its End button shows up. If it
# never does in this long, assume it didn't start.
CLAUDE_VOICE_START_GRACE = 15.0
# After the voice key dictates into a Claude app, the knob press sends the
# message instead of starting voice mode, for this long.
CLAUDE_DRAFT_SECONDS = 120.0

# Each dictation tool has its own on/off state, and the voice key always
# toggles the tool for the frontmost app: in Rex/Ghostty that's Claude Code's
# /voice, in T3 Code, Devin and the Claude apps their own dictation, even if
# Superwhisper is running or mid-recording. A Claude app's tool name is its
# bundle ID, with its key in CLAUDE_APPS.
DICTATION_KEYS = {
    "claude": "space",
    "t3": T3_DICTATION_KEY,
    "devin": DEVIN_DICTATION_KEY,
    "superwhisper": SUPERWHISPER_HOTKEY,
}
_dictating = set()  # tools currently recording
_talon_was_awake = False  # Talon's state before the first tool started


def _after_release(fn):
    cron.after(RELEASE_DELAY, fn)


def _superwhisper_running() -> bool:
    # Superwhisper is a menu-bar-only app, which Talon's ui.apps() doesn't
    # list, so check for the process instead.
    result = subprocess.run(["pgrep", "-x", SUPERWHISPER_PROCESS], capture_output=True)
    return result.returncode == 0


def _t3_recording():
    """True if T3 Code is recording, False if it's idle, None if it won't say
    (no message box on screen, or it's still turning speech into text)."""
    try:
        queue = [ui.active_window().element]
        for _ in range(T3_MAX_NODES):
            if not queue:
                break
            el = queue.pop(0)
            try:
                if el.get("AXRole") == "AXButton":
                    label = el.get("AXDescription") or el.get("AXTitle") or ""
                    if label.startswith(T3_RECORDING_BUTTON):
                        return True
                    if label == T3_IDLE_BUTTON:
                        return False
                queue.extend(el.children)
            except Exception:
                continue
    except Exception as e:
        print(f"ulanzi: couldn't read T3's voice button: {e!r}")
    return None


def _button_label(el) -> str:
    return el.get("AXDescription") or el.get("AXTitle") or ""


def _claude_buttons(root=None) -> dict:
    """A Claude app's (or Devin's) buttons by label (first one wins), read from `root`
    or the front window. Empty if it can't be read."""
    found = {}
    try:
        queue = [root if root is not None else ui.active_window().element]
        for _ in range(CLAUDE_MAX_NODES):
            if not queue:
                break
            el = queue.pop(0)
            try:
                if el.get("AXRole") == "AXButton":
                    found.setdefault(_button_label(el), el)
                queue.extend(el.children)
            except Exception:
                continue
    except Exception as e:
        print(f"ulanzi: couldn't read the Claude app's buttons: {e!r}")
    return found


def _has_label(buttons: dict, labels) -> bool:
    return any(label.startswith(prefix) for label in buttons for prefix in labels)


def _claude_dictating():
    """True if the front Claude app is dictating, False if it's idle, None
    if it won't say."""
    buttons = _claude_buttons()
    if _has_label(buttons, CLAUDE_DICTATING_BUTTONS):
        return True
    if _has_label(buttons, CLAUDE_DICTATE_BUTTONS):
        return False
    return None


def _devin_press_voice_button():
    """Press Devin's record or stop button. True if that started a recording,
    False if it stopped one, None if neither button could be pressed."""
    try:
        # Devin only describes its window's contents once asked to; the first
        # read after it starts can still come back empty.
        ui.active_app().element.AXManualAccessibility = True
    except Exception:
        pass
    buttons = _claude_buttons()
    for label in (*DEVIN_STOP_BUTTONS, DEVIN_RECORD_BUTTON):
        el = buttons.get(label)
        if el is None:
            continue
        try:
            el.perform("AXPress")
            return label == DEVIN_RECORD_BUTTON
        except Exception as e:
            print(f"ulanzi: couldn't press Devin's {label!r} button: {e!r}")
    print(f"ulanzi: no Devin voice button among {sorted(b for b in buttons if b)}")
    return None


def _claude_voice_state(root=None):
    """True if the window is in voice mode, False if it's not, None if it
    won't say."""
    buttons = _claude_buttons(root)
    if _has_label(buttons, CLAUDE_VOICE_END_BUTTONS):
        return True
    if _has_label(buttons, CLAUDE_VOICE_START_BUTTONS):
        return False
    return None


def _claude_voice_on() -> bool:
    """Whether the front Claude app is in voice mode: what its buttons say,
    or else what the keys last did."""
    state = _claude_voice_state()
    if state is not None:
        return state
    return "claude_voice" in _dictating and _voice_bundle == ui.active_app().bundle


# Voice mode keeps Talon asleep like dictation does, under the tool name
# "claude_voice" in _dictating. This polls for it ending some other way.
_voice_poll = None
_voice_bundle = None  # the app voice mode was started in
_voice_started_at = 0.0
_voice_seen = False
_claude_draft_at = None  # when the voice key last finished dictating


def _start_voice_poll(bundle: str):
    global _voice_poll, _voice_bundle, _voice_started_at, _voice_seen
    _stop_voice_poll()
    _voice_bundle = bundle
    _voice_started_at = time.monotonic()
    _voice_seen = False
    _voice_poll = cron.interval(CLAUDE_VOICE_POLL, _check_voice)


def _stop_voice_poll():
    global _voice_poll
    if _voice_poll is not None:
        cron.cancel(_voice_poll)
        _voice_poll = None


def _check_voice():
    global _voice_seen
    try:
        states = [
            _claude_voice_state(w.element)
            for a in ui.apps(bundle=_voice_bundle)
            for w in a.windows()
        ]
    except Exception as e:
        print(f"ulanzi: couldn't check Claude's voice mode: {e!r}")
        return
    if True in states:
        _voice_seen = True
        return
    if _voice_seen:
        _finish_tool("claude_voice")
    elif False in states:
        # A window shows the start button and none shows the end button.
        if time.monotonic() - _voice_started_at > CLAUDE_VOICE_START_GRACE:
            _finish_tool("claude_voice")
    # Otherwise the app won't say: stay asleep until a key ends voice mode.


def _start_tool(tool: str):
    """Mark a dictation tool as recording, putting Talon to sleep."""
    global _talon_was_awake
    if not _dictating:
        _talon_was_awake = actions.speech.enabled()
    _dictating.add(tool)
    actions.speech.disable()


def _finish_tool(tool: str):
    """Mark a dictation tool as stopped; wake Talon if nothing else records
    and it was awake before."""
    _dictating.discard(tool)
    if tool == "claude_voice":
        _stop_voice_poll()
    if not _dictating and _talon_was_awake:
        actions.speech.enable()


def _listening_takes(name: str) -> bool:
    """Listening mode (listening/listening.py) can take over a control. If
    that module is missing or broken, the control keeps its normal meaning."""
    try:
        return bool(actions.user.listening_intercept(name))
    except Exception as e:
        print(f"ulanzi: listening_intercept({name!r}) failed: {e!r}")
        return False


@mod.action_class
class Actions:
    def ulanzi_control(name: str):
        """Run one Ulanzi control: voice, talon, back, knob_left, knob_right or knob_press"""
        if _listening_takes(name):
            return
        if name == "voice":
            actions.user.ulanzi_dictation_toggle()
        elif name == "talon":
            actions.user.ulanzi_toggle()
        elif name == "back":
            actions.user.ulanzi_back()
        elif name == "knob_left":
            actions.user.ulanzi_knob_left()
        elif name == "knob_right":
            actions.user.ulanzi_knob_right()
        elif name == "knob_press":
            actions.user.ulanzi_knob_press()

    def ulanzi_sleep():
        """Put Talon to sleep (same as the "sleep all" voice command)"""
        actions.user.switcher_hide_running()
        actions.user.history_disable()
        actions.user.homophones_hide()
        actions.user.help_hide()
        actions.user.mouse_sleep()
        actions.speech.disable()

    def ulanzi_wake():
        """Wake Talon into command mode (like "welcome back", minus the history panel)"""
        actions.user.deep_sleep_disable()
        actions.user.mouse_wake()
        actions.user.talon_mode()

    def ulanzi_toggle():
        """Toggle Talon between awake and asleep"""
        if actions.speech.enabled():
            actions.user.ulanzi_sleep()
        else:
            actions.user.ulanzi_wake()

    def ulanzi_key(keys: str):
        """Press keys once the keypad has released its modifiers"""
        _after_release(lambda: actions.key(keys))

    def ulanzi_scroll(lines: int):
        """Scroll under the mouse (positive = down) once modifiers are released"""
        _after_release(lambda: actions.mouse_scroll(lines, by_lines=True))

    # Per-app controls. These are the defaults for apps not listed in
    # ulanzi_apps.py, which overrides them per app.
    def ulanzi_back():
        """Key 3: back / cancel"""
        actions.user.ulanzi_key("escape")

    def ulanzi_knob_left():
        """Knob left: up / previous"""
        actions.user.ulanzi_scroll(-3)

    def ulanzi_knob_right():
        """Knob right: down / next"""
        actions.user.ulanzi_scroll(3)

    def ulanzi_knob_press():
        """Knob press: confirm"""
        actions.user.ulanzi_key("enter")

    def ulanzi_dictation_toggle():
        """Start/stop dictation: Claude Code /voice in terminals, T3 Code's,
        Devin's and the Claude apps' own, Superwhisper elsewhere.

        Talon sleeps while you dictate so it doesn't act on your speech, then
        returns to whatever state it was in before. In a Claude app's voice
        mode the key ends the conversation instead.
        """
        global _claude_draft_at
        bundle = ui.active_app().bundle
        if bundle in CLAUDE_CODE_TERMINALS:
            tool = "claude"
        elif bundle == T3_BUNDLE:
            tool = "t3"
        elif bundle == DEVIN_BUNDLE:
            started = _devin_press_voice_button()
            if started is True:
                _start_tool("devin")
                return
            if started is False:
                if "devin" in _dictating:
                    _finish_tool("devin")
                return
            tool = "devin"
        elif bundle in CLAUDE_APPS:
            if _claude_voice_on():
                actions.user.ulanzi_claude_voice_toggle()
                return
            tool = bundle
        else:
            tool = "superwhisper"
        sw_running = tool != "superwhisper" or _superwhisper_running()

        key = CLAUDE_APPS[tool]["dictate"] if tool in CLAUDE_APPS else DICTATION_KEYS[tool]

        # T3 and the Claude apps can start or stop recording without this key
        # (their own buttons, Escape, listening mode), so ask them rather than
        # trust our memory.
        probe = _claude_dictating if tool in CLAUDE_APPS else None
        if tool == "t3":
            probe = _t3_recording
        if probe is not None:
            recording = probe()
            if recording is True and tool not in _dictating:
                _start_tool(tool)
            elif recording is False and tool in _dictating:
                # The recording ended some other way: finish that round
                # (waking Talon if it was awake before) and start a new one.
                _finish_tool(tool)

        if tool in _dictating:
            if sw_running:
                actions.user.ulanzi_key(key)
            _finish_tool(tool)
            if tool in CLAUDE_APPS:
                _claude_draft_at = time.monotonic()
            return

        if not sw_running:
            app.notify("Ulanzi voice key", "Superwhisper isn't running")
            return
        _start_tool(tool)
        actions.user.ulanzi_key(key)

    def ulanzi_claude_voice_toggle():
        """Start or end voice mode in the front Claude app (Talon sleeps while it's on)"""
        bundle = ui.active_app().bundle
        keys = CLAUDE_APPS.get(bundle)
        if keys is None:
            return
        on = _claude_voice_on()
        actions.user.ulanzi_key(keys["voice"])
        if on:
            if "claude_voice" in _dictating:
                _finish_tool("claude_voice")
            return
        _start_tool("claude_voice")
        # Voice mode replaces dictation; the app ends it when voice starts.
        _dictating.difference_update(CLAUDE_APPS)
        _start_voice_poll(bundle)

    def ulanzi_claude_knob_press():
        """Knob press in a Claude app: end voice mode or dictation if one is
        on, send the message if there is one, otherwise start voice mode"""
        global _claude_draft_at
        if _claude_voice_on():
            actions.user.ulanzi_claude_voice_toggle()
            return
        if ui.active_app().bundle in _dictating:
            # The app won't send mid-dictation: stop it, and the next press sends.
            actions.user.ulanzi_dictation_toggle()
            return
        try:
            el = ui.focused_element()
            if el.get("AXRole") == "AXTextArea":
                has_text = bool((el.get("AXValue") or "").strip())
            else:
                has_text = True  # not typing: let Enter confirm what's focused
        except Exception:
            # The app won't say what's in the message box, so go by whether
            # the voice key dictated something a moment ago.
            has_text = (
                _claude_draft_at is not None
                and time.monotonic() - _claude_draft_at < CLAUDE_DRAFT_SECONDS
            )
        _claude_draft_at = None
        if has_text:
            actions.user.ulanzi_key("enter")
        else:
            actions.user.ulanzi_claude_voice_toggle()
