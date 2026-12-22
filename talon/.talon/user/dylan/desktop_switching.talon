# "slide" as an easier-to-say alternative to community's "desk" commands for
# moving between desktops (Spaces). "desk" keeps working.
slide (next | right): user.desktop_next()
slide (last | left): user.desktop_last()
# Mission Control. ("slide show" would work too, but reads as "slideshow".)
slide up: user.desktop_show()
