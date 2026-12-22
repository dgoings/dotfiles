"""Scroll the middle of the front window by voice (see scrolling.talon).

A scroll goes to whatever is under the mouse pointer, so this puts the pointer
in the middle of the front window for a moment, scrolls, and puts it back.
"""

from talon import Module, actions, cron, ctrl, ui

mod = Module()

# How much of the window's height one "upper" or "downer" moves, about the
# same as one of Rango's.
STEP = 0.6
# Give the app time to take the scroll before the pointer leaves.
RESTORE_DELAY = "60ms"


@mod.action_class
class Actions:
    def scroll_window(direction: str, amount: float = 1):
        """Scroll the middle of the front window "up" or "down" by `amount` steps"""
        rect = ui.active_window().rect
        pixels = amount * STEP * rect.height
        if direction == "up":
            pixels = -pixels
        x, y = ctrl.mouse_pos()
        actions.mouse_move(rect.center.x, rect.center.y)
        actions.mouse_scroll(pixels)
        cron.after(RESTORE_DELAY, lambda: actions.mouse_move(x, y))
