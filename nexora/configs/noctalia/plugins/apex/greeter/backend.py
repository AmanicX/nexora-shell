#!/usr/bin/env python3
"""Read-only SilentSDDM preset browser and isolated test-mode preview."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
from urllib.parse import unquote

THEME = Path("/usr/share/sddm/themes/silent")
VIDEO = {"rei", "ken", "silvia"}
DEFAULT = {"default", "default-left", "default-right"}
PRESET = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PALETTES = Path.home() / ".local/state/noctalia/community-palettes"
SELECTOR = "/usr/local/libexec/nexora-greeter-select"
SYNC = "/usr/local/bin/nexora-wallpaper-sync"
SETTINGS = Path.home() / ".local/state/noctalia/settings.toml"


def selector_ready():
    """The privileged selector must be installed by root, never run from the plugin."""
    try:
        info = os.stat(SELECTOR, follow_symlinks=False)
        return (stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022 and bool(info.st_mode & 0o111))
    except OSError:
        return False


def presets():
    if not (THEME / "metadata.desktop").is_file():
        raise ValueError("SilentSDDM is not installed")
    return sorted(
        path.stem for path in (THEME / "configs").glob("*.conf")
        if PRESET.fullmatch(path.stem) and path.stem not in ("eva", "nexora") and not path.is_symlink()
    )


def rows():
    result = []
    for name in presets():
        wallpaper = (
            "Animated greeter; still frame on desktop and GRUB"
            if name in VIDEO else "Uses your synced desktop wallpaper"
        )
        matching = "" if name in VIDEO or name in DEFAULT else " · Optional Noctalia color match"
        result.append({
            "name": name,
            "title": name.replace("-", " ").title(),
            "subtitle": wallpaper + matching,
        })
    return result


def current_wallpaper():
    """Match the watcher: prefer Noctalia's effective wallpaper, then saved state."""
    try:
        result = subprocess.run(
            ["noctalia", "msg", "wallpaper-get"],
            capture_output=True, text=True, timeout=2,
        )
        if result.returncode == 0 and os.path.isfile(result.stdout.strip()):
            return result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        settings = tomllib.loads(SETTINGS.read_text(encoding="utf-8"))
        wallpaper = settings.get("wallpaper", {})
        if isinstance(wallpaper, dict):
            for key in ("last", "default"):
                entry = wallpaper.get(key)
                if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                    path = os.path.expanduser(entry["path"])
                    if os.path.isfile(path):
                        return path
    except (OSError, tomllib.TOMLDecodeError):
        pass
    raise ValueError("Current Noctalia wallpaper not found; preview was not started")


def preview_wallpaper(directory, name):
    """Write only inside the isolated preview; never touch the installed theme."""
    from PIL import Image, ImageOps

    source = (THEME / "configs" / f"{name}.conf").read_text(encoding="utf-8")
    source, backgrounds = re.subn(
        r'(?m)^background\s*=.*$', 'background = "nexora-wallpaper.jpg"', source,
    )
    source, colors = re.subn(
        r"(?m)^use-background-color\s*=.*$", "use-background-color = false", source,
    )
    if backgrounds != 2 or colors != 2:
        raise ValueError("Preset does not contain both lock and login backgrounds")
    (directory / "configs").mkdir()
    (directory / "configs" / f"{name}.conf").write_text(source, encoding="utf-8")
    background_dir = directory / "backgrounds"
    background_dir.mkdir()
    for asset in (THEME / "backgrounds").iterdir():
        if asset.name not in ("eva-wallpaper.jpg", "nexora-wallpaper.jpg"):
            (background_dir / asset.name).symlink_to(asset)
    with Image.open(current_wallpaper()) as image:
        if image.width * image.height > 36_000_000:
            raise ValueError("Wallpaper exceeds the 36 megapixel input limit")
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((3840, 2160))
    image.save(background_dir / "nexora-wallpaper.jpg", "JPEG")


def preview(name):
    if name not in presets():
        raise ValueError("Unknown SilentSDDM preset")
    metadata = (THEME / "metadata.desktop").read_text(encoding="utf-8")
    updated, count = re.subn(
        r"^ConfigFile=.*$", f"ConfigFile=configs/{name}.conf", metadata,
        count=1, flags=re.MULTILINE,
    )
    if count != 1:
        raise ValueError("SilentSDDM metadata has no ConfigFile")
    directory = Path(tempfile.mkdtemp(prefix="nexora-greeter-preview-"))
    for item in THEME.iterdir():
        if item.name != "metadata.desktop" and (
            name in VIDEO or item.name not in ("configs", "backgrounds")
        ):
            (directory / item.name).symlink_to(item)
    (directory / "metadata.desktop").write_text(updated, encoding="utf-8")
    if name not in VIDEO:
        preview_wallpaper(directory, name)
    subprocess.Popen(
        ["sddm-greeter-qt6", "--test-mode", "--theme", str(directory)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def color(value):
    if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
    raise ValueError("Invalid palette color")


def closest_palette(name):
    """Choose among *installed* Noctalia community palettes, never invent a name."""
    if name in DEFAULT or name in VIDEO or name not in presets():
        return None
    content = (THEME / "configs" / f"{name}.conf").read_text(encoding="utf-8")
    background = re.search(r'^background-color\s*=\s*"(#[0-9a-fA-F]{6})"', content, re.M)
    foreground = re.search(r'^color\s*=\s*"(#[0-9a-fA-F]{6})"', content, re.M)
    if not background or not foreground or not PALETTES.is_dir():
        return None
    target = (color(background[1]), color(foreground[1]))
    choices = []
    for file in PALETTES.glob("*.json"):
        if file.is_symlink():
            continue
        try:
            palette = json.loads(file.read_text(encoding="utf-8"))
            colors = palette["light" if name.endswith("latte") else "dark"]
            candidate = (color(colors["surface"]), color(colors["on_surface"]))
            distance = sum((a - b) ** 2 for left, right in zip(target, candidate)
                           for a, b in zip(left, right))
            choices.append((distance, unquote(file.stem)))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return min(choices)[1] if choices else None


def apply(name, match=False):
    if name not in presets():
        raise ValueError("Unknown SilentSDDM preset")
    if not selector_ready():
        raise ValueError("Greeter selector is not installed; see README for setup")
    palette = closest_palette(name) if match else None
    if match and not palette:
        raise ValueError("No installed Noctalia palette is available for this preset")
    still = THEME / "backgrounds" / f"{name}.png"
    if name in VIDEO and not still.is_file():
        raise ValueError("Animated preset still frame missing")
    # The privileged program accepts a fixed allowlisted name, never a user path.
    subprocess.run(["pkexec", SELECTOR, name], check=True, timeout=120)
    failures = []
    if name in VIDEO:
        try:
            subprocess.run(["noctalia", "msg", "wallpaper-set", str(still)],
                           check=True, timeout=15)
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            failures.append("desktop wallpaper")
    try:
        subprocess.run([SYNC], check=True, timeout=90)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        failures.append("wallpaper/GRUB sync")
    if palette:
        try:
            subprocess.run(["noctalia", "msg", "color-scheme-set", "community", palette],
                           check=True, timeout=15)
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            failures.append("Noctalia colors")
    return failures


def main():
    if sys.argv[1:] == ["list"]:
        print(json.dumps(rows()))
    elif len(sys.argv) == 3 and sys.argv[1] == "preview":
        preview(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "palette":
        if sys.argv[2] not in presets():
            raise ValueError("Unknown SilentSDDM preset")
        print(json.dumps({"palette": closest_palette(sys.argv[2])}))
    else:
        raise ValueError("Usage: backend.py list | preview <preset>")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
