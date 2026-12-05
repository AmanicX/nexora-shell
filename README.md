# Nexora Shell v0.1

Nexora Shell is a work-in-progress fork of [Noctalia](https://github.com/noctalia-dev/noctalia), based on the **v5.6.0** release. The first change renames the Home tab's shell version line to **Nexora v0.1**. The rest of the visual redesign has not shipped yet.

The upstream source and license are preserved. See [README.upstream.md](README.upstream.md), [LICENSE](LICENSE), and [BUILDING.md](BUILDING.md).

## Build locally

```sh
meson setup build-release -Dbuildtype=release -Dtests=disabled
meson compile -C build-release noctalia noctalia-pam-helper
./bin/nexora-shell --version
```

The local `bin/nexora-shell` launcher runs the forked build. Its underlying executable and its internal configuration, plugin, IPC, and state names remain `noctalia` for compatibility. **Do not run this build alongside the installed Noctalia session**: both use the same instance lock and profile. The system package has not been replaced. This source tree is separate from the [`nexora-linux`](../nexora-linux) installer; when a forked shell is ready for installation, its packaging and upgrade path should be reviewed together.

## Nexora features

The `nexora/configs/noctalia/` directory snapshots the Nexora installer sources for the four custom providers: `/packager`, `/customization`, greeter, and Windows app shortcuts. The normal shell profile (`~/.config/noctalia/config.toml` and `~/.local/share/noctalia/plugins/apex/`) already enables these providers and remains in use by the fork. This snapshot **is not automatically installed over the live plugins**: the currently working web-app launcher and its titlebar behavior are deliberately left alone. The Niri keybinds, wallpaper watcher, SDDM integration, and other desktop features still live in `nexora-linux` and are not reimplemented here.

## Upstream provenance

- Source: `noctalia-dev/noctalia`, tag `v5.6.0`
- License: MIT; original copyright and attribution in [LICENSE](LICENSE) and [CREDITS.md](CREDITS.md)
- Compatibility: keep existing Noctalia config/state and Nexora desktop plugins until a separately tested migration exists

This is a local development fork, not a published release.
