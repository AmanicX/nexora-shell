#!/usr/bin/env python3
"""Movable GTK confirmation and progress window for launcher operations."""

import json
from pathlib import Path
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

BACKEND = str(Path(__file__).with_name("backend.py"))


class Installer:
    def __init__(self, application, selection, data_dir, changes_enabled, accent, surface, foreground):
        self.application = application
        self.selection = selection
        self.data_dir = Path(data_dir)
        self.changes_enabled = changes_enabled
        self.status_path = None
        self.running = False
        self.cancelling = False
        self.action = "Remove" if selection["mode"] == "remove" else "Install"

        self.window = Gtk.ApplicationWindow(application=application)
        application.hold()
        self.window.connect("destroy", lambda *_: application.release())
        self.window.set_title(f"{self.action} {selection['name'] or 'web app'}")
        self.window.set_default_size(460, 235)
        self.window.set_resizable(False)
        self.window.add_css_class("apex-installer")
        header = Gtk.HeaderBar()
        header.set_title_widget(Gtk.Label(label=f"{self.action} · {selection['category']}"))
        self.window.set_titlebar(header)
        self.window.connect("close-request", self.on_close)

        css = Gtk.CssProvider()
        r, g, b = (int(surface[i:i + 2], 16) for i in (1, 3, 5))
        css.load_from_data(
            f"window.apex-installer, window.apex-installer.background {{"
            f" background-color: rgb({r},{g},{b});"
            f" color: {foreground}; border: 2px solid {accent}; }}"
            f"window.apex-installer headerbar {{"
            f" background-color: rgb({r},{g},{b}); color: {foreground}; }}"
            f"window.apex-installer > box {{ background-color: rgb({r},{g},{b}); }}"
            ".apex-installer .heading { font-size: 20px; font-weight: bold; }"
        )
        Gtk.StyleContext.add_provider_for_display(
            self.window.get_display(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(22)
        box.set_margin_bottom(22)
        box.set_margin_start(24)
        box.set_margin_end(24)
        self.window.set_child(box)

        title = Gtk.Label(label=selection["name"] or "New web app", xalign=0)
        title.add_css_class("heading")
        box.append(title)
        subtitle = Gtk.Label(label=selection["subtitle"] or "Helium web app", xalign=0)
        subtitle.add_css_class("dim-label")
        box.append(subtitle)

        self.name = None
        self.url = None
        self.custom_icon = None
        if selection["category"] == "web" and selection["mode"] == "install":
            self.name = Gtk.Entry(placeholder_text="Web app name")
            self.url = Gtk.Entry(placeholder_text="https://example.com")
            self.custom_icon = Gtk.Entry(placeholder_text="Custom icon file (optional)")
            icon_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            icon_row.append(self.custom_icon)
            self.custom_icon.set_hexpand(True)
            browse = Gtk.Button(label="Browse…")
            browse.connect("clicked", self.browse_icon)
            icon_row.append(browse)
            box.append(self.name)
            box.append(self.url)
            box.append(icon_row)
            self.name.connect("activate", lambda *_: self.url.grab_focus())
            self.url.connect("activate", self.confirm)
        if selection["mode"] == "remove" and selection["category"] != "web":
            warning = Gtk.Label(
                label="Removes unused dependencies and saved package config files (-Rns).",
                xalign=0, wrap=True,
            )
            warning.add_css_class("dim-label")
            box.append(warning)
        if selection["category"] == "aur" and selection["mode"] == "install":
            warning = Gtk.Label(
                label="AUR build scripts are untrusted. PKGBUILD review and confirmation prompts will be skipped.",
                xalign=0, wrap=True,
            )
            box.append(warning)

        self.status = Gtk.Label(
            label="" if changes_enabled else "Safe preview: changes are disabled.",
            xalign=0, wrap=True,
        )
        box.append(self.status)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        box.append(buttons)
        self.cancel_button = Gtk.Button(label="Cancel")
        self.cancel_button.connect("clicked", self.cancel)
        buttons.append(self.cancel_button)
        self.confirm_button = Gtk.Button(label=self.action)
        self.confirm_button.add_css_class("suggested-action")
        self.confirm_button.set_sensitive(changes_enabled)
        self.confirm_button.connect("clicked", self.confirm)
        buttons.append(self.confirm_button)
        shortcuts = Gtk.ShortcutController()
        shortcuts.add_shortcut(
            Gtk.Shortcut.new(
                Gtk.KeyvalTrigger.new(0xFF0D, 0),  # Return
                Gtk.CallbackAction.new(lambda *_: self.confirm() or True),
            )
        )
        self.window.add_controller(shortcuts)
        self.window.present()

    def notify(self, message):
        subprocess.Popen(["notify-send", "-a", "Noctalia package manager", message])

    def browse_icon(self, *_args):
        chooser = Gtk.FileChooserNative.new(
            "Choose web app icon", self.window, Gtk.FileChooserAction.OPEN,
            "Use icon", "Cancel",
        )
        icon_filter = Gtk.FileFilter()
        icon_filter.set_name("Images")
        for mime in ("image/png", "image/jpeg", "image/webp", "image/x-icon"):
            icon_filter.add_mime_type(mime)
        chooser.add_filter(icon_filter)

        def selected(dialog, response):
            if response == Gtk.ResponseType.ACCEPT:
                file = dialog.get_file()
                if file and file.get_path():
                    self.custom_icon.set_text(file.get_path())

        chooser.connect("response", selected)
        chooser.show()

    def confirm(self, *_args):
        if self.running or not self.changes_enabled:
            return
        name = self.name.get_text() if self.name else self.selection["name"]
        extra = (
            self.url.get_text() if self.url else self.selection["subtitle"]
        ) if self.selection["category"] == "web" else ""
        if self.name and (not name.strip() or not extra.startswith("https://")):
            self.status.set_label("Enter a name and HTTPS URL.")
            return
        self.status_path = self.data_dir / f"operation-{time.time_ns()}.json"
        args = [
            sys.executable, BACKEND, "apply", self.selection["mode"],
            self.selection["category"], name, extra, str(self.status_path),
        ]
        if self.custom_icon:
            args.append(self.custom_icon.get_text().strip())
        self.running = True
        self.status.set_label(
            "Installing in terminal. Enter your password if prompted." if self.selection["category"] == "aur"
            else "Creating web app…" if self.selection["category"] == "web"
            else "Working… Authenticate in the password popup."
        )
        self.confirm_button.set_sensitive(False)
        if self.selection["category"] == "aur" and self.selection["mode"] == "install":
            subprocess.Popen(["kitty", "-e", *args], start_new_session=True)
        else:
            self.start_backend(args)
        GLib.timeout_add(400, self.poll)

    def start_backend(self, args):
        if self.running and not self.cancelling:
            subprocess.Popen(args, start_new_session=True)
        return False

    def poll(self):
        if not self.status_path or not self.status_path.exists():
            return True
        try:
            result = json.loads(self.status_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True
        if result.get("status") == "running":
            return True
        state = result.get("status")
        if state == "done":
            self.notify(f"{self.action} complete: {self.selection['name'] or 'web app'}")
        elif state == "cancelled":
            self.notify("Cancellation requested. Check package state before retrying.")
        else:
            self.notify("Operation failed: " + str(result.get("message", "Unknown error"))[:180])
        self.running = False
        self.window.close()
        return False

    def cancel(self, *_args):
        if not self.running:
            self.window.close()
            return
        if self.cancelling:
            return
        self.cancelling = True
        self.cancel_button.set_sensitive(False)
        self.status.set_label("Cancellation requested…")
        subprocess.Popen([sys.executable, BACKEND, "cancel", str(self.status_path)])

    def on_close(self, *_args):
        if self.running:
            self.cancel()
        return False


def main():
    if len(sys.argv) != 7:
        raise SystemExit("Usage: installer_window.py selection-json data-dir allow-changes accent surface foreground")
    selection = json.loads(sys.argv[1])
    if selection.get("mode") not in {"install", "remove"} or selection.get("category") not in {
        "repo", "packages", "aur", "tui", "web"
    }:
        raise SystemExit("Invalid selection")
    application = Gtk.Application(
        application_id="dev.apex.NoctaliaInstaller", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    holder = []
    application.connect(
        "activate",
        lambda app: holder.append(Installer(
            app, selection, sys.argv[2], sys.argv[3] == "true",
            sys.argv[4], sys.argv[5], sys.argv[6],
        ))
    )
    application.run([])


if __name__ == "__main__":
    main()
