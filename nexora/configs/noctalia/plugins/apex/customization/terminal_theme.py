#!/usr/bin/env python3
"""Browse packaged Oh My Posh themes; preview safely before changing Zsh."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

THEMES = Path("/usr/share/oh-my-posh/themes")
CONFIG = Path.home() / ".config/ohmyposh/current.omp.json"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def theme(name):
    if not NAME.fullmatch(name):
        raise ValueError("Invalid theme name")
    for suffix in (".omp.json", ".omp.yaml"):
        path = THEMES / f"{name}{suffix}"
        if path.is_file() and not path.is_symlink():
            return path
    raise ValueError("Theme is not installed")


def rows():
    current = CONFIG.resolve() if CONFIG.is_symlink() else None
    paths = sorted(
        (*THEMES.glob("*.omp.json"), *THEMES.glob("*.omp.yaml")),
        key=lambda p: p.name.casefold(),
    )
    return [
        {
            "name": path.name.rsplit(".omp.", 1)[0],
            "title": path.name.rsplit(".omp.", 1)[0].replace("-", " ").replace("_", " "),
            "subtitle": "Current theme" if path == current else "Installed Oh My Posh theme",
        }
        for path in paths
        if NAME.fullmatch(path.name.rsplit(".omp.", 1)[0]) and not path.is_symlink()
    ]


def preview(name):
    path = theme(name)
    print(f"\n  {name} — Oh My Posh preview\n  This does not change your prompt.\n")
    result = subprocess.run(
        ["oh-my-posh", "print", "preview", "--config", str(path),
         "--shell", "bash", "--escape=false"],
        capture_output=True, text=True, timeout=25,
        cwd=Path.home(),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Could not render theme")
    print(result.stdout)
    print("\nPreview is representative; the interactive Zsh prompt may differ slightly.")
    try:
        input("Press Enter to close this preview…")
    except EOFError:
        pass


def apply(name):
    path = theme(name)
    zshrc = Path.home() / ".zshrc"
    if not zshrc.is_file() or "ohmyposh/current.omp.json" not in zshrc.read_text(encoding="utf-8"):
        raise ValueError("Your Zsh config does not use Nexora's theme selector. See the README.")
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    if CONFIG.exists() and not CONFIG.is_symlink():
        raise ValueError("Refusing to replace a custom Oh My Posh config file")
    if CONFIG.is_symlink() and CONFIG.readlink().parent != THEMES:
        raise ValueError("Refusing to replace an unrelated theme link")
    temp = CONFIG.with_name(f".current-{uuid.uuid4().hex}.omp.json")
    try:
        temp.symlink_to(path)
        os.replace(temp, CONFIG)
    finally:
        temp.unlink(missing_ok=True)


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "list":
        print(json.dumps(rows()))
    elif len(sys.argv) == 3 and sys.argv[1] == "preview":
        preview(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "apply":
        apply(sys.argv[2])
    else:
        raise SystemExit("Usage: terminal_theme.py list|preview|apply [theme]")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(str(error))
