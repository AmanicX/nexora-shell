"""Use the desktop FileChooser portal (Luciole on Nexora/Niri) for file selection."""

import uuid

from gi.repository import Gio, GLib


def choose_file(title, patterns, selected):
    """Report (local_path, error), or (None, None) when the user cancels."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as exc:
        selected(None, f"File chooser portal unavailable: {exc.message}")
        return
    options = {
        "handle_token": GLib.Variant("s", "nexora_" + uuid.uuid4().hex),
        "filters": GLib.Variant(
            "a(sa(us))", [("Supported files", [(0, pattern) for pattern in patterns])]
        ),
    }

    def opened(connection, result):
        try:
            request_path = connection.call_finish(result).unpack()[0]
        except GLib.Error as exc:
            selected(None, f"Could not open Luciole file chooser: {exc.message}")
            return

        def response(connection, _sender, _path, _interface, _signal, parameters):
            connection.signal_unsubscribe(subscription)
            code, values = parameters.unpack()
            if code != 0:
                selected(None, None if code == 1 else "File selection failed")
                return
            uris = values.get("uris", [])
            if isinstance(uris, GLib.Variant):
                uris = uris.unpack()
            path = Gio.File.new_for_uri(uris[0]).get_path() if uris else None
            selected(path, None if path else "Choose a local file")

        subscription = connection.signal_subscribe(
            "org.freedesktop.portal.Desktop",
            "org.freedesktop.portal.Request", "Response", request_path,
            None, Gio.DBusSignalFlags.NONE, response,
        )

    bus.call(
        "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
        "org.freedesktop.portal.FileChooser", "OpenFile",
        GLib.Variant("(ssa{sv})", ("", title, options)),
        GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, 30000, None, opened,
    )
