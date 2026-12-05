#!/usr/bin/env python3
"""Package search and guarded operations for the isolated Noctalia launcher."""

import json
import fcntl
from html.parser import HTMLParser
from io import BytesIO
import ipaddress
import os
from pathlib import Path
import re
import signal
import shutil
import socket
import subprocess
import sys
import uuid
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

from PIL import Image, UnidentifiedImageError

TUI = {
    "btop": "Resource monitor",
    "fastfetch": "System information",
    "fzf": "Fuzzy finder",
    "htop": "Process monitor",
    "lazygit": "Git interface",
    "mc": "Midnight Commander file manager",
    "micro": "Terminal text editor",
    "neovim": "Text editor",
    "ranger": "File manager",
    "yazi": "File manager",
}
# Starter rows for an empty official-repository search. Any typed query
# searches the full repository, not just this short browse list.
POPULAR = (
    "vlc", "firefox", "chromium", "gimp", "inkscape", "krita",
    "libreoffice-fresh", "obs-studio", "mpv", "audacity",
    "blender", "kdenlive", "telegram-desktop", "thunderbird",
    "filezilla", "keepassxc", "qbittorrent", "steam", "discord",
)
NAME = re.compile(r"^[a-zA-Z0-9@._+:-]{1,120}$")
WEBAPP_ID = re.compile(r"^apex-webapp-([a-f0-9]{16})[.]desktop$")
LEGACY_WEBAPP = re.compile(r'Exec=helium-browser --app="([^"]+)"')
WEBAPP_BROWSER = re.compile(r'Exec=[^ ]+/nexora-webapp-browser "([^"]+)"')
OLD_WEBAPP_BROWSER = re.compile(r'Exec=[^ ]+/eva-webapp-browser "([^"]+)"')
WEBKIT_WEBAPP = re.compile(r'Exec=[^ ]+/eva-webapp --id=[a-f0-9]{16} --url="([^"]+)"')
ACTIVE_CHILD = None


def aur_helper():
    """Prefer paru when both helpers are available; yay is equally supported."""
    for helper in ("paru", "yay"):
        if shutil.which(helper):
            return helper
    raise RuntimeError("Install paru or yay to search and install AUR packages")


class Cancelled(Exception):
    pass


def on_cancel(_signal, _frame):
    if ACTIVE_CHILD is not None and ACTIVE_CHILD.poll() is None:
        ACTIVE_CHILD.terminate()
    raise Cancelled("Cancellation requested")


def webapp_dir():
    """Create desktop entries in XDG's application directory, not Noctalia state."""
    root = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    return Path(root) / "applications"


def webapps():
    entries = []
    for path in webapp_dir().glob("apex-webapp-*.desktop"):
        if not WEBAPP_ID.fullmatch(path.name) or path.is_symlink():
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if "X-Apex-Managed=true" not in content.splitlines():
            continue
        name = next(
            (line[5:] for line in content.splitlines() if line.startswith("Name=")),
            "",
        )
        if name:
            entries.append({"name": name, "subtitle": path.name})
    return sorted(entries, key=lambda row: row["name"].casefold())


def webapp_exec(url):
    launcher = Path.home() / ".local/bin/nexora-webapp-browser"
    return f'Exec={launcher} "{url.replace("%", "%%")}"'


def migrate_webapps():
    """Update only managed shortcuts, retaining the original for recovery."""
    for path in webapp_dir().glob("apex-webapp-*.desktop"):
        if not WEBAPP_ID.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            continue
        content = path.read_text(encoding="utf-8")
        if "X-Apex-Managed=true" not in content.splitlines():
            continue
        original = next((line for line in content.splitlines() if line.startswith("Exec=")), "")
        match = (LEGACY_WEBAPP.fullmatch(original) or WEBKIT_WEBAPP.fullmatch(original)
                 or OLD_WEBAPP_BROWSER.fullmatch(original))
        if not match:
            continue
        url = check_url(match.group(1).replace("%%", "%"))
        backup = path.with_suffix(".desktop.browser-backup")
        if not backup.exists():
            with backup.open("x", encoding="utf-8") as saved:
                saved.write(content)
        temp = path.with_suffix(".desktop.tmp")
        temp.write_text(content.replace(original, webapp_exec(url), 1), encoding="utf-8")
        temp.replace(path)


def check_url(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https" or not parsed.hostname
        or parsed.username or parsed.password
        or re.search(r"""[\s"'\\\x00-\x1f]""", url)
    ):
        raise ValueError("Web apps require an HTTPS URL without credentials")
    return url


class IconLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "link":
            values = dict(attrs)
            if "icon" in values.get("rel", "").lower().split():
                self.links.append(values.get("href", ""))


def public_https(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    try:
        addresses = socket.getaddrinfo(parsed.hostname, None)
        return bool(addresses) and all(
            ipaddress.ip_address(address[4][0]).is_global for address in addresses
        )
    except (OSError, ValueError):
        return False


class PublicHttpsRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        if not public_https(new_url):
            raise ValueError("Favicon redirected to an unsafe URL")
        return super().redirect_request(request, fp, code, message, headers, new_url)


def png_icon(content):
    if len(content) > 5 * 1024 * 1024:
        return None
    try:
        image = Image.open(BytesIO(content))
        image.thumbnail((128, 128))
        output = BytesIO()
        image.convert("RGBA").save(output, format="PNG")
        return output.getvalue()
    except (OSError, ValueError, UnidentifiedImageError):
        return None


def fetch_favicon(url):
    """Read a public site's icon without following links into private networks."""
    if not public_https(url):
        return None
    opener = build_opener(PublicHttpsRedirects())
    headers = {"User-Agent": "Noctalia-WebApp/1.0"}
    candidates = []
    origins = [f"https://{urlsplit(url).netloc}"]
    try:
        with opener.open(Request(url, headers=headers), timeout=5) as response:
            final_url = response.url
            links = IconLinks()
            links.feed(response.read(128 * 1024).decode("utf-8", errors="replace"))
            candidates.extend(urljoin(final_url, href) for href in links.links[:8])
            for key in ("continue", "redirect_uri", "next"):
                for target in parse_qs(urlsplit(final_url).query).get(key, [])[:2]:
                    if public_https(target):
                        origins.append(f"https://{urlsplit(target).netloc}")
            origins.append(f"https://{urlsplit(final_url).netloc}")
    except (OSError, ValueError):
        pass
    for origin in dict.fromkeys(origins):
        candidates.extend((origin + "/favicon.ico", origin + "/apple-touch-icon.png"))
    for candidate in candidates:
        if not public_https(candidate):
            continue
        try:
            with opener.open(Request(candidate, headers=headers), timeout=5) as response:
                content = response.read(512 * 1024 + 1)
            result = png_icon(content)
            if result:
                return result
        except (OSError, ValueError, UnidentifiedImageError):
            continue
    return None


def refresh_managed_icon(entry_id):
    """Upgrade a plugin-created shortcut that still has the generic icon."""
    match = WEBAPP_ID.fullmatch(entry_id)
    if not match:
        raise ValueError("Not a managed web app")
    path = webapp_dir() / entry_id
    if path.is_symlink() or not path.is_file():
        raise ValueError("Web app no longer exists")
    content = path.read_text(encoding="utf-8")
    if "X-Apex-Managed=true" not in content.splitlines():
        raise ValueError("Not a managed web app")
    if "Icon=web-browser" not in content.splitlines():
        return False
    exec_line = next((line for line in content.splitlines() if line.startswith("Exec=")), "")
    exec_match = (WEBAPP_BROWSER.fullmatch(exec_line) or OLD_WEBAPP_BROWSER.fullmatch(exec_line)
                  or LEGACY_WEBAPP.fullmatch(exec_line))
    if not exec_match:
        return False
    icon_data = fetch_favicon(check_url(exec_match.group(1).replace("%%", "%")))
    if not icon_data:
        return False
    icons = path.parent.parent / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    icon = icons / f"apex-webapp-{match.group(1)}.png"
    with icon.open("xb") as output:
        output.write(icon_data)
    temp = path.with_suffix(".desktop.tmp")
    temp.write_text(
        content.replace("Icon=web-browser", f"Icon={icon}", 1),
        encoding="utf-8",
    )
    temp.replace(path)
    return True


def apply(mode, category, name, extra, custom_icon=""):
    if category == "web":
        directory = webapp_dir()
        if mode == "remove":
            match = WEBAPP_ID.fullmatch(extra)
            if not match:
                raise ValueError("Not a managed web app")
            path = directory / extra
            if path.is_symlink() or not path.is_file():
                raise ValueError("Web app no longer exists")
            if "X-Apex-Managed=true" not in path.read_text(encoding="utf-8").splitlines():
                raise ValueError("Refusing to remove an unmanaged desktop entry")
            path.unlink()
            icon = directory.parent / "icons" / f"apex-webapp-{match.group(1)}.png"
            if icon.is_file() and not icon.is_symlink():
                icon.unlink()
            return
        if not name or "\n" in name or "\r" in name or len(name) > 80:
            raise ValueError("Invalid web app name")
        url = check_url(extra)
        directory.mkdir(parents=True, exist_ok=True)
        app_id = uuid.uuid4().hex[:16]
        path = directory / f"apex-webapp-{app_id}.desktop"
        icon_name = "web-browser"
        if custom_icon:
            icon_path = Path(custom_icon).expanduser()
            if not icon_path.is_file() or icon_path.stat().st_size > 5 * 1024 * 1024:
                raise ValueError("Custom icon must be an image file smaller than 5 MiB")
            icon_data = png_icon(icon_path.read_bytes())
            if icon_data is None:
                raise ValueError("Could not decode custom icon")
        else:
            icon_data = fetch_favicon(url)
        if icon_data:
            icons = directory.parent / "icons"
            icons.mkdir(parents=True, exist_ok=True)
            icon = icons / f"apex-webapp-{app_id}.png"
            with icon.open("xb") as output:
                output.write(icon_data)
            icon_name = str(icon)
        # Desktop Entry Exec uses its own quoting rules, not shell quoting.
        # Double each percent so URL escapes are not parsed as field codes.
        with path.open("x", encoding="utf-8") as entry:
            entry.write(
                "[Desktop Entry]\nType=Application\n"
                f"Name={name}\n{webapp_exec(url)}\n"
                f"Icon={icon_name}\nTerminal=false\nCategories=Network;WebBrowser;\n"
                "X-Apex-Managed=true\n"
            )
        return
    if not NAME.fullmatch(name) or name.startswith("-"):
        raise ValueError("Invalid package name")
    current = installed()
    if mode == "remove":
        if name not in current:
            raise ValueError("Package is not installed")
        # -Rns also removes now-unused dependencies and saved package configs.
        # pacman refuses removal if another installed package still needs it.
        argv = ["pkexec", "pacman", "-Rns", "--noconfirm", "--", name]
    elif category == "aur":
        if name in current:
            raise ValueError("Package is already installed")
        # Keep a terminal for sudo's password prompt; do not pause for AUR
        # menus or PKGBUILD review. The UI warns about this security tradeoff.
        global ACTIVE_CHILD
        helper = aur_helper()
        flags = (
            ["--skipreview", "--noupgrademenu"] if helper == "paru"
            else [
                "--answerclean", "None", "--answerdiff", "None",
                "--answeredit", "None", "--answerupgrade", "None",
                "--cleanmenu=false", "--diffmenu=false", "--editmenu=false",
            ]
        )
        ACTIVE_CHILD = subprocess.Popen([
            helper, "-S", "--aur", "--needed", "--noconfirm",
            "--sudoloop", *flags, "--", name,
        ])
        result = ACTIVE_CHILD.wait()
        ACTIVE_CHILD = None
        if result:
            raise RuntimeError(f"{helper} install failed or was cancelled")
        return
    else:
        if name in current:
            raise ValueError("Package is already installed")
        argv = ["pkexec", "pacman", "-S", "--needed", "--noconfirm", "--", name]
    # A registered graphical polkit agent shows the password dialog.
    # The plugin confirmation panel already asks before the operation.
    ACTIVE_CHILD = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stdout, stderr = ACTIVE_CHILD.communicate()
    result = ACTIVE_CHILD
    ACTIVE_CHILD = None
    if result.returncode:
        raise RuntimeError((stderr or stdout).strip()[-1200:] or "Package operation failed or was cancelled")


def write_status(path, status, message=""):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps({"status": status, "message": message, "pid": os.getpid()}), encoding="utf-8")
    temp.replace(target)


def cancel(status_path):
    path = Path(status_path)
    if not path.name.startswith("operation-") or path.suffix != ".json":
        raise ValueError("Invalid operation status path")
    if not path.exists():
        path.with_suffix(".cancel").touch()
        return
    status = json.loads(path.read_text(encoding="utf-8"))
    if status.get("status") != "running":
        return
    pid = status.get("pid")
    if not isinstance(pid, int) or pid <= 0:
        raise ValueError("Invalid operation PID")
    command_line = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    if b"backend.py" not in b" ".join(command_line) or os.fsencode(status_path) not in command_line:
        raise ValueError("Operation process no longer matches")
    os.kill(pid, signal.SIGTERM)


def command(*argv):
    return subprocess.run(
        argv, check=False, capture_output=True, text=True, timeout=18
    )


def installed():
    result = command("pacman", "-Qq")
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Could not list installed packages")
    return set(result.stdout.splitlines())


def installed_apps():
    """Installed packages shipping desktop app launchers, official or AUR."""
    result = command("pacman", "-Ql")
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Could not list installed applications")
    apps = set()
    for line in result.stdout.splitlines():
        package, sep, path = line.partition(" ")
        if sep and path.startswith("/usr/share/applications/") and path.endswith(".desktop"):
            apps.add(package)
    return apps


def installed_foreign_explicit():
    """AUR/foreign packages installed explicitly, including CLI-only packages."""
    result = command("pacman", "-Qqme")
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Could not list installed AUR packages")
    return set(result.stdout.splitlines())


def search(mode, category, term):
    query = term.casefold().strip()
    if category == "web":
        # Never offer another application's or the user's .desktop file for removal.
        return [
            row for row in webapps()
            if mode == "remove" and query in row["name"].casefold()
        ]
    current = installed()
    if category == "tui":
        candidates = [(name, description) for name, description in TUI.items()]
        if mode == "install":
            candidates = [row for row in candidates if row[0] not in current]
        else:
            candidates = [row for row in candidates if row[0] in current]
        return [
            {"name": name, "subtitle": description + " · official repo"}
            for name, description in candidates
            if not query or query in (name + " " + description).casefold()
        ]
    if mode == "remove":
        # Keep desktop apps, plus explicitly installed AUR/foreign packages
        # (many AUR tools have no .desktop entry). Exclude auto dependencies.
        foreign = installed_foreign_explicit() & current
        names = sorted((installed_apps() & current) | foreign)
        return [
            {"name": name, "subtitle": "Installed AUR/foreign package" if name in foreign
             else "Installed package"}
            for name in names
            if query in name.casefold()
        ]
    if category == "repo" and not query:
        result = command("pacman", "-Slq")
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "Could not list repository packages")
        available = set(result.stdout.splitlines()) - current
        return [
            {"name": name, "subtitle": "Official repository · type to search all packages"}
            for name in POPULAR if name in available
        ]
    if len(query) < 2 or not NAME.fullmatch(term):
        return []
    argv = (aur_helper(), "-Ssq", "--aur", term) if category == "aur" else ("pacman", "-Ssq", term)
    result = command(*argv)
    if result.returncode:
        # Package managers return 1 when no search results exist.
        if result.returncode == 1 and not result.stderr.strip():
            return []
        raise RuntimeError(result.stderr.strip() or "Package search failed")
    names = sorted(
        set(result.stdout.splitlines()) - current,
        key=lambda name: (
            name.casefold() != query,
            not name.casefold().startswith(query),
            name.casefold(),
        ),
    )
    return [
        {"name": name, "subtitle": "AUR" if category == "aur" else "Official repository"}
        for name in names[:80]
        if NAME.fullmatch(name)
    ]


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "cancel":
        cancel(sys.argv[2])
        return
    if len(sys.argv) < 5 or sys.argv[1] not in {"search", "apply"}:
        raise ValueError("Usage: backend.py {search|apply} {install|remove} {repo|aur|tui|web} value ...")
    _, action, mode, category, term, *extra = sys.argv
    if mode not in {"install", "remove"} or category not in {"repo", "packages", "aur", "tui", "web"}:
        raise ValueError("Invalid search mode or category")
    if action == "search" and not extra:
        print(json.dumps(search(mode, category, term)))
    elif action == "apply" and len(extra) in {2, 3}:
        other, status_path = extra[:2]
        custom_icon = extra[2] if len(extra) == 3 else ""
        if custom_icon and (mode != "install" or category != "web"):
            raise ValueError("Custom icons are only supported for web apps")
        lock = None
        try:
            signal.signal(signal.SIGTERM, on_cancel)
            lock_path = Path(status_path).with_name("operation.lock")
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock = lock_path.open("w")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Another package operation is still running") from exc
            write_status(status_path, "running")
            if Path(status_path).with_suffix(".cancel").exists():
                raise Cancelled("Cancelled before launch")
            apply(mode, category, term, other, custom_icon)
            write_status(status_path, "done")
        except Cancelled as exc:
            if ACTIVE_CHILD is not None:
                try:
                    ACTIVE_CHILD.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    write_status(status_path, "error", "Process did not stop; check package manager before retrying")
                    return
            write_status(status_path, "cancelled", str(exc))
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            write_status(status_path, "error", str(exc))
            raise
        finally:
            if lock is not None:
                lock.close()
    else:
        raise ValueError("Invalid arguments")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
