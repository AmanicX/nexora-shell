#!/usr/bin/env python3
"""Explicit, cancellable greeter selection and optional color matching."""

import importlib.util
from pathlib import Path
import sys
from threading import Thread

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

spec = importlib.util.spec_from_file_location("nexora_greeter", Path(__file__).with_name("backend.py"))
backend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backend)


class Selection:
    def __init__(self, app, name):
        if name not in backend.presets():
            raise ValueError("Unknown SilentSDDM preset")
        self.app = app
        self.name = name
        self.window = Gtk.ApplicationWindow(application=app, title=f"Select {name}")
        self.window.set_default_size(460, 210)
        self.window.set_resizable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for method in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{method}")(20)
        self.window.set_child(box)
        box.append(Gtk.Label(label=f"Apply {name.replace('-', ' ').title()} to the login screen?",
                             xalign=0, wrap=True))
        behavior = ("The greeter keeps its moving background. Its still frame becomes "
                    "your desktop and GRUB wallpaper." if name in backend.VIDEO else
                    "Your desktop wallpaper syncs to the greeter and GRUB.")
        box.append(Gtk.Label(label=behavior, xalign=0, wrap=True))
        palette = backend.closest_palette(name)
        self.match = None
        if name not in backend.VIDEO and name not in backend.DEFAULT:
            self.match = Gtk.CheckButton(label="Also match Noctalia colors" +
                                         (f" (closest available: {palette})" if palette else
                                          " (no palette installed)"))
            self.match.set_sensitive(bool(palette))
            box.append(self.match)
        self.status = Gtk.Label(label="No changes until you press Apply.", xalign=0, wrap=True)
        box.append(self.status)
        if not backend.selector_ready():
            self.status.set_label("Greeter selector is not installed. See README for setup.")
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_halign(Gtk.Align.END)
        box.append(actions)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.window.close())
        actions.append(cancel)
        self.confirm = Gtk.Button(label="Apply")
        self.confirm.add_css_class("suggested-action")
        self.confirm.set_sensitive(backend.selector_ready())
        self.confirm.connect("clicked", self.apply)
        actions.append(self.confirm)
        self.window.present()

    def apply(self, *_args):
        self.confirm.set_sensitive(False)
        self.status.set_label("Authenticating and applying…")
        match = self.match is not None and self.match.get_active()
        Thread(target=self.work, args=(match,), daemon=True).start()

    def work(self, match):
        try:
            failures = backend.apply(self.name, match)
            if not failures:
                GLib.idle_add(self.window.close)
                return
            message = "Greeter applied. Could not update: " + ", ".join(failures)
        except Exception as error:
            message = f"Selection failed: {error}"
        GLib.idle_add(self.status.set_label, message)
        GLib.idle_add(self.confirm.set_sensitive, True)


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in backend.presets():
        raise SystemExit("Usage: select_window.py <preset>")
    app = Gtk.Application(application_id="dev.nexora.greeter.selection")
    app.connect("activate", lambda application: Selection(application, sys.argv[1]))
    app.run([])


if __name__ == "__main__":
    main()
