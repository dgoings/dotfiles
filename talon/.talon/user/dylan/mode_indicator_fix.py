"""Keep the mode indicator dot in the main screen's corner after a display change.

Community's mode indicator moves itself only when `screen_change` fires, and
reads `ui.main_screen()` at that moment. When a laptop docks or wakes beside
an external monitor, the screens rearrange in steps, and the dot can be left
at the laptop's corner (e.g. (1482, 952)), which on a bigger external monitor
sits near its middle. It stays there until the next mode change.

So watch the screen layout ourselves: poll it (cheap; `screen_change` alone
proved unreliable) and, whenever it changes, re-place the dot a few times
while the screens settle.

`mode_indicator_set_visibility(None)` is community's public way to re-run its
placement; None keeps visibility tied to `user.mode_indicator_show`.
"""

from talon import actions, cron, ui

# Seconds after the layout changes to re-place the dot.
SETTLE_DELAYS = ("1s", "3s", "10s")

_jobs = []
_last_layout = None


def _layout():
    main = ui.main_screen()
    return (
        tuple(main.rect),
        tuple(sorted(tuple(screen.rect) for screen in ui.screens())),
    )


def _replace():
    print(f"mode_indicator_fix: re-placing dot on {ui.main_screen()}")
    actions.user.mode_indicator_set_visibility(None)


def _schedule():
    for job in _jobs:
        cron.cancel(job)
    _jobs[:] = [cron.after(delay, _replace) for delay in SETTLE_DELAYS]


def _check_layout():
    global _last_layout
    layout = _layout()
    if layout != _last_layout:
        if _last_layout is not None:
            print(f"mode_indicator_fix: screen layout changed to {layout}")
            _schedule()
        _last_layout = layout


ui.register("screen_change", lambda _: _schedule())
cron.interval("2s", _check_layout)
