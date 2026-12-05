#!/usr/bin/env python3
"""Wine runtime discovery, isolated app prefixes, and persistent desktop launchers."""

import json
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

from PIL import Image, UnidentifiedImageError


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def app_home(legacy=False):
    return data_home() / ("eva-winexe" if legacy else "nexora-winexe")


def managed_entries(query=""):
    """Only list registrations made by this provider, never arbitrary shortcuts."""
    rows = []
    for legacy in (False, True):
        prefix = "eva" if legacy else "nexora"
        for config in app_home(legacy).glob("*.json"):
            identifier = config.stem
            if not re.fullmatch(r"[a-f0-9]{32}", identifier) or config.is_symlink():
                continue
            entry = data_home() / "applications" / f"{prefix}-winexe-{identifier}.desktop"
            if not entry.is_file() or entry.is_symlink():
                continue
            try:
                content = entry.read_text(encoding="utf-8")
                if f"X-{prefix.title()}-Winexe=true" not in content.splitlines():
                    continue
                name = next((line[5:] for line in content.splitlines() if line.startswith("Name=")), "")
                if name and query.casefold() in name.casefold():
                    rows.append({"id": ("legacy:" if legacy else "") + identifier, "name": name})
            except OSError:
                continue
    return sorted(rows, key=lambda row: row["name"].casefold())


def remove(identifier):
    """Remove only our launcher and metadata; retain the EXE and Wine saves."""
    legacy = identifier.startswith("legacy:")
    raw_id = identifier.removeprefix("legacy:")
    if not re.fullmatch(r"[a-f0-9]{32}", raw_id):
        raise ValueError("Invalid app ID")
    prefix = "eva" if legacy else "nexora"
    config = app_home(legacy) / f"{raw_id}.json"
    entry = data_home() / "applications" / f"{prefix}-winexe-{raw_id}.desktop"
    if config.is_symlink() or not config.is_file() or entry.is_symlink() or not entry.is_file():
        raise ValueError("Managed app is missing")
    if f"X-{prefix.title()}-Winexe=true" not in entry.read_text(encoding="utf-8").splitlines():
        raise ValueError("Refusing to remove an unmanaged launcher")
    entry.unlink()
    config.unlink()
    icon = app_home(legacy) / f"{raw_id}.png"
    if icon.is_file() and not icon.is_symlink():
        icon.unlink()


def check_exe(path):
    file = Path(path).expanduser().resolve(strict=True)
    if not file.is_file() or file.suffix.lower() != ".exe":
        raise ValueError("Choose an existing .exe file")
    return file


def detect_wine():
    """Prefer a working user-local runner; system Wine is also supported."""
    candidates = sorted((Path.home() / ".local/opt").glob("wine-*/usr/bin/wine"), reverse=True)
    system = shutil.which("wine")
    if system:
        candidates.append(Path(system))
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            result = subprocess.run(
                [str(candidate), "--version"], capture_output=True, text=True, timeout=8
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.strip().startswith("wine-"):
            return str(candidate.resolve())
    return None


def wine_env(wine, prefix):
    wine = Path(wine).resolve(strict=True)
    if not wine.is_file():
        raise ValueError("Wine runner is missing")
    env = os.environ.copy()
    env["WINEPREFIX"] = str(prefix)
    env["WINEDEBUG"] = "-all"
    # User-local extracted Arch packages need these paths; /usr/bin/wine does not.
    if wine.parent.parent != Path("/usr"):
        root = wine.parent.parent
        dlls = root / "lib/wine"
        server = wine.parent / "wineserver"
        if not dlls.is_dir() or not server.is_file():
            raise ValueError("Incomplete user-local Wine installation")
        env["WINEDLLPATH"] = str(dlls)
        env["WINELOADER"] = str(wine)
        env["WINESERVER"] = str(server)
    return env


def is_arch():
    return Path("/etc/arch-release").exists() and shutil.which("pacman") is not None


def install_wine():
    """Called only after the user explicitly approves installation in the popup."""
    if not is_arch() or not shutil.which("pkexec"):
        raise RuntimeError("Automatic Wine installation requires Arch Linux and pkexec")
    result = subprocess.run(
        ["pkexec", "pacman", "-S", "--needed", "--", "wine"],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip()[-600:] or "Wine installation declined")
    wine = detect_wine()
    if not wine:
        raise RuntimeError("Wine was installed but could not be started")
    return wine


def prepare_prefix(wine, prefix):
    prefix = Path(prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    wineboot = Path(wine).parent / "wineboot"
    if not wineboot.is_file():
        raise RuntimeError("Wine installation has no wineboot")
    result = subprocess.run(
        [str(wineboot), "--init"], env=wine_env(wine, prefix),
        capture_output=True, text=True, timeout=180,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip()[-600:] or "Wine prefix setup failed")


def start_exe(wine, prefix, exe):
    exe = check_exe(exe)
    process = subprocess.Popen(
        [str(wine), str(exe)],
        cwd=str(exe.parent), env=wine_env(wine, prefix),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return process


def suggested_name(exe):
    return re.sub(r"[_-]+", " ", Path(exe).stem).strip() or "Windows app"


def extract_icon(exe):
    """Optional resource extraction; fail closed to a generic icon."""
    wrestool = shutil.which("wrestool")
    if not wrestool:
        return None
    try:
        groups = subprocess.run(
            [wrestool, "-x", "-t", "14", str(exe)],
            capture_output=True, timeout=10,
        )
        if groups.returncode or not groups.stdout or len(groups.stdout) > 5 * 1024 * 1024:
            return None
        image = Image.open(BytesIO(groups.stdout))
        image.thumbnail((128, 128))
        output = BytesIO()
        image.convert("RGBA").save(output, format="PNG")
        return output.getvalue()
    except (OSError, ValueError, UnidentifiedImageError, subprocess.TimeoutExpired):
        pass
    return None


def desktop_quote(value):
    # Desktop Entry Exec strings are not shell commands. Escape field codes,
    # quoted-string metacharacters and backslashes per the spec.
    value = str(value).replace("%", "%%")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$") + '"'


def save(exe, wine, prefix, name, custom_icon=""):
    exe = check_exe(exe)
    if not name.strip() or len(name) > 80 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError("Enter a name (maximum 80 characters, one line)")
    wine_env(wine, prefix)  # validate before creating files
    root = app_home()
    apps = data_home() / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    identifier = uuid.uuid4().hex
    icon = "application-x-executable"
    icon_bytes = None
    if custom_icon:
        image = Path(custom_icon).expanduser()
        if not image.is_file() or image.stat().st_size > 5 * 1024 * 1024:
            raise ValueError("Choose an image smaller than 5 MiB")
        # GTK/desktop icon loaders support PNG; constrain custom inputs to PNG.
        icon_bytes = image.read_bytes()
        if not icon_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Choose a PNG icon")
    else:
        icon_bytes = extract_icon(exe)
    config = root / f"{identifier}.json"
    entry = apps / f"nexora-winexe-{identifier}.desktop"
    helper = root / "backend.py"
    try:
        if icon_bytes:
            icon_path = root / f"{identifier}.png"
            icon_path.write_bytes(icon_bytes)
            icon = str(icon_path)
        # Keep the helper independent of Noctalia's installation path.
        if not helper.exists():
            shutil.copyfile(__file__, helper)
        config.write_text(json.dumps({
            "exe": str(exe), "wine": str(Path(wine).resolve()),
            "prefix": str(Path(prefix).resolve()),
        }), encoding="utf-8")
        config.chmod(0o600)
        entry.write_text(
            "[Desktop Entry]\nType=Application\n"
            f"Name={name.strip()}\n"
            f"Exec={desktop_quote(sys.executable)} {desktop_quote(helper)} --launch {identifier}\n"
            f"Icon={icon}\nTerminal=false\nCategories=Utility;\n"
            "X-Nexora-Winexe=true\n",
            encoding="utf-8",
        )
    except Exception:
        config.unlink(missing_ok=True)
        entry.unlink(missing_ok=True)
        if icon_bytes:
            (root / f"{identifier}.png").unlink(missing_ok=True)
        raise
    return entry


def launch(identifier):
    if not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("Invalid app ID")
    config = json.loads((app_home() / f"{identifier}.json").read_text(encoding="utf-8"))
    start_exe(config["wine"], config["prefix"], config["exe"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--list":
        print(json.dumps(managed_entries(sys.argv[2])))
    elif len(sys.argv) == 3 and sys.argv[1] == "--launch":
        try:
            launch(sys.argv[2])
        except (OSError, ValueError, RuntimeError) as error:
            if shutil.which("notify-send"):
                subprocess.run(["notify-send", "-a", "Windows app", str(error)], check=False)
            print(error, file=sys.stderr)
            sys.exit(1)
