# Rango's scrolling words, for every app that isn't a browser with Rango on
# (there Rango's own, more specific commands win): they scroll whatever is in
# the middle of the front window, e.g. a long reply in T3 Code, Devin or Claude.
upper: user.scroll_window("up")
upper <number_small>: user.scroll_window("up", number_small)
upper all: user.scroll_window("up", 200)
tiny up: user.scroll_window("up", 0.2)

downer: user.scroll_window("down")
downer <number_small>: user.scroll_window("down", number_small)
downer all: user.scroll_window("down", 200)
tiny down: user.scroll_window("down", 0.2)
