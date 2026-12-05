#!/usr/bin/env python3
"""Explicit test-and-confirm workflow for Windows app launcher creation."""

import sys
import threading
import uuid

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

import backend
import portal_chooser


class Window:
    def __init__(self, app, accent, removal=None):
        self.app = app
        self.exe = None
        self.wine = backend.detect_wine()
        self.prefix = None
        self.busy = False
        self.tested = False
        self.confirmed = False
        self.window = Gtk.ApplicationWindow(application=app, title="Add Windows app")
        app.hold()
        self.window.connect("destroy", lambda *_: app.release())
        self.window.set_default_size(520, 330)
        self.window.set_resizable(False)
        self.window.add_css_class("nexora-winexe")
        css = Gtk.CssProvider()
        if len(accent) == 7 and accent.startswith("#"):
            try:
                int(accent[1:], 16)
                css.load_from_data(
                    f"window.nexora-winexe {{ background-color: #0B0E13; color: #FFFFFF;"
                    f" border: 2px solid {accent}; }}"
                    "window.nexora-winexe headerbar { background-color: #0B0E13; color: #FFFFFF; }"
                )
                Gtk.StyleContext.add_provider_for_display(
                    self.window.get_display(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )
            except ValueError:
                pass
        header = Gtk.HeaderBar()
        header.set_title_widget(Gtk.Label(label="Windows app · Wine"))
        self.window.set_titlebar(header)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for edge in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{edge}")(20)
        self.window.set_child(box)

        if removal:
            identifier, name = removal
            self.status = Gtk.Label(
                label=f"Remove the launcher for {name}?\n"
                      "The original .exe and Wine prefix (including saved data) will be kept.",
                xalign=0, wrap=True,
            )
            box.append(self.status)
            self.remove_button = Gtk.Button(label="Remove launcher")
            self.remove_button.add_css_class("destructive-action")
            self.remove_button.connect("clicked", self.remove_launcher, identifier)
            box.append(self.remove_button)
            self.window.present()
            return

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.path_label = Gtk.Label(label="No executable selected", xalign=0, ellipsize=3)
        self.path_label.set_hexpand(True)
        row.append(self.path_label)
        self.choose = Gtk.Button(label="Choose .exe…")
        self.choose.connect("clicked", self.choose_file)
        row.append(self.choose)
        box.append(row)

        self.status = Gtk.Label(label="", xalign=0, wrap=True)
        box.append(self.status)
        self.setup = Gtk.Button(label="Install Wine (requires authentication)")
        self.setup.connect("clicked", self.install)
        box.append(self.setup)

        self.test = Gtk.Button(label="Test-run with Wine")
        self.test.connect("clicked", self.start_test)
        box.append(self.test)
        self.success = Gtk.CheckButton(label="I tested the app and it worked fully")
        self.success.connect("toggled", self.confirm_success)
        box.append(self.success)
        self.name = Gtk.Entry(placeholder_text="App name")
        self.name.connect("changed", lambda *_: self.update())
        box.append(self.name)
        self.icon = Gtk.Entry(placeholder_text="Optional PNG icon (auto-detect when available)")
        self.icon.connect("changed", lambda *_: self.update())
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.icon.set_hexpand(True)
        row.append(self.icon)
        browse_icon = Gtk.Button(label="Browse…")
        browse_icon.connect("clicked", self.choose_icon)
        row.append(browse_icon)
        box.append(row)
        self.save = Gtk.Button(label="Create app launcher")
        self.save.add_css_class("suggested-action")
        self.save.connect("clicked", self.create)
        box.append(self.save)
        self.update()
        self.window.present()

    def update(self):
        self.setup.set_visible(not self.wine and backend.is_arch())
        self.choose.set_sensitive(not self.busy)
        self.setup.set_sensitive(not self.busy)
        self.test.set_sensitive(bool(self.exe and self.wine and not self.busy))
        self.success.set_sensitive(self.tested and not self.busy)
        editable = self.confirmed and not self.busy
        self.name.set_sensitive(editable)
        self.icon.set_sensitive(editable)
        self.save.set_sensitive(editable and bool(self.name.get_text().strip()))
        if not self.wine and not self.busy:
            self.status.set_label(
                "Wine not found. Approve installation below to continue."
                if backend.is_arch() else "Wine not found. Install Wine for this system, then reopen /winexe."
            )
        elif self.wine and not self.exe and not self.busy:
            self.status.set_label(f"Using Wine: {self.wine}")

    def work(self, action, done):
        self.busy = True
        self.update()

        def run():
            try:
                result, error = action(), None
            except Exception as exc:
                result, error = None, str(exc)
            GLib.idle_add(done, result, error)

        threading.Thread(target=run, daemon=True).start()

    def choose_file(self, *_):
        def selected(path, error):
            if error:
                self.status.set_label(error)
            if not path:
                return
            try:
                exe = backend.check_exe(path)
            except (OSError, ValueError, TypeError) as exc:
                self.status.set_label(str(exc))
                return
            self.exe = exe
            self.prefix = backend.app_home() / "prefixes" / uuid.uuid4().hex
            self.tested = False
            self.confirmed = False
            self.success.set_active(False)
            self.name.set_text(backend.suggested_name(exe))
            self.path_label.set_label(str(exe))
            self.update()

        portal_chooser.choose_file("Choose Windows executable", ["*.exe", "*.EXE"], selected)

    def choose_icon(self, *_):
        def selected(path, error):
            if error:
                self.status.set_label(error)
            elif path:
                self.icon.set_text(path)

        portal_chooser.choose_file("Choose PNG icon", ["*.png", "*.PNG"], selected)

    def install(self, *_):
        dialog = Gtk.AlertDialog(
            message="Install system Wine?",
            detail="This runs pkexec pacman -S --needed wine. Your password may be requested. No package is installed without your approval.",
            buttons=["Cancel", "Install"],
            cancel_button=0, default_button=0,
        )
        dialog.choose(self.window, None, self.install_choice)

    def install_choice(self, dialog, result):
        try:
            accepted = dialog.choose_finish(result) == 1
        except GLib.Error:
            return
        if not accepted:
            return
        self.status.set_label("Installing Wine…")

        def done(wine, error):
            self.busy = False
            self.wine = wine
            self.update()
            self.status.set_label(error or f"Wine ready: {wine}")

        self.work(backend.install_wine, done)

    def start_test(self, *_):
        self.tested = False
        self.confirmed = False
        self.success.set_active(False)
        self.status.set_label("Preparing a separate Wine prefix; first run may take a while…")
        wine, prefix, exe = self.wine, self.prefix, self.exe

        def action():
            backend.prepare_prefix(wine, prefix)
            return backend.start_exe(wine, prefix, exe)

        def done(process, error):
            self.busy = False
            if not error:
                self.tested = True
                self.status.set_label(
                    "Test started. Try the app. Check the box only if it works fully; "
                    "closing the app after testing is OK."
                )
                GLib.timeout_add(1500, self.check_process, process)
            else:
                self.status.set_label(f"Test failed: {error}")
            self.update()

        self.work(action, done)

    def check_process(self, process):
        result = process.poll()
        if result is not None and not self.confirmed:
            self.status.set_label(
                f"Test process exited (code {result}). Confirm only if the app worked fully."
            )
        return False

    def confirm_success(self, button):
        self.confirmed = self.tested and button.get_active()
        if self.confirmed:
            self.status.set_label(
                "Name and icon are editable. Keep the .exe and its nearby files in place."
            )
        self.update()

    def create(self, *_):
        if not (self.tested and self.confirmed and self.exe and self.wine):
            return
        self.status.set_label("Creating desktop entry…")
        exe, wine, prefix = self.exe, self.wine, self.prefix
        name, icon = self.name.get_text(), self.icon.get_text().strip()

        def done(entry, error):
            self.busy = False
            self.update()
            if error:
                self.status.set_label(f"Could not create launcher: {error}")
            else:
                self.window.close()

        self.work(lambda: backend.save(exe, wine, prefix, name, icon), done)

    def remove_launcher(self, _button, identifier):
        self.remove_button.set_sensitive(False)
        self.status.set_label("Removing launcher…")

        def work():
            try:
                backend.remove(identifier)
                error = None
            except (OSError, ValueError) as exc:
                error = str(exc)
            GLib.idle_add(done, error)

        def done(error):
            if error:
                self.status.set_label(f"Could not remove launcher: {error}")
                self.remove_button.set_sensitive(True)
            else:
                self.window.close()

        threading.Thread(target=work, daemon=True).start()


def main():
    removal = None
    if len(sys.argv) == 5 and sys.argv[2] == "remove":
        removal = (sys.argv[3], sys.argv[4])
    elif len(sys.argv) != 2:
        raise SystemExit("Usage: window.py accent [remove id name]")
    app = Gtk.Application(application_id="dev.apex.NoctaliaWinexe", flags=Gio.ApplicationFlags.NON_UNIQUE)
    windows = []
    app.connect("activate", lambda instance: windows.append(
        Window(instance, sys.argv[1], removal)
    ))
    app.run([])


if __name__ == "__main__":
    main()
