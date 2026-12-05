#!/usr/bin/env python3
"""Preview and explicitly confirm an Oh My Posh prompt theme."""

import subprocess
import sys
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

import terminal_theme


def open_window(app, name):
    terminal_theme.theme(name)
    window = Gtk.ApplicationWindow(application=app, title=f"Terminal theme · {name}")
    window.set_default_size(420, 200)
    window.set_resizable(False)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    for side in ("top", "bottom", "start", "end"):
        getattr(box, f"set_margin_{side}")(20)
    window.set_child(box)
    box.append(Gtk.Label(label=f"Use {name} for new terminal sessions?", xalign=0, wrap=True))
    box.append(Gtk.Label(
        label="Preview first in Kitty. Nothing changes until you press Apply.",
        xalign=0, wrap=True,
    ))
    status = Gtk.Label(label="", xalign=0, wrap=True)
    box.append(status)
    actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    actions.set_halign(Gtk.Align.END)
    box.append(actions)
    preview = Gtk.Button(label="Preview")
    preview.connect("clicked", lambda *_: subprocess.Popen(
        ["kitty", "-e", sys.executable, terminal_theme.__file__, "preview", name]
    ))
    actions.append(preview)
    cancel = Gtk.Button(label="Cancel")
    cancel.connect("clicked", lambda *_: window.close())
    actions.append(cancel)
    apply = Gtk.Button(label="Apply")
    apply.add_css_class("suggested-action")

    def confirm(*_args):
        try:
            terminal_theme.apply(name)
        except (OSError, ValueError) as error:
            status.set_label(str(error))
        else:
            window.close()

    apply.connect("clicked", confirm)
    actions.append(apply)
    window.present()


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: terminal_select.py <theme>")
    terminal_theme.theme(sys.argv[1])
    app = Gtk.Application(application_id="dev.nexora.terminal.selection")
    app.connect("activate", lambda application: open_window(application, sys.argv[1]))
    app.run([])


if __name__ == "__main__":
    main()
