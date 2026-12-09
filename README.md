# Vinyl

A minimal music visualizer for Linux, for Spotify and YouTube Music: the
current track's cover, in black and white, on a slowly spinning record that
floats over your desktop. Windows and macOS versions are
[in testing](#windows-and-macos-experimental).

![Vinyl as a picture disc and as black vinyl with the cover as its label](docs/preview.png)

- **The cover becomes the record**: a picture disc, or black vinyl with the
  cover as its label. Black and white by default, or any two-color duotone.
- **It breathes with the beat**: the record swells a little on the hits you
  hear on top of the mix (drums, piano and guitar attacks, vocals), not on the
  bass line underneath. While someone sings, it swells with their voice (picked
  out from the centre of the stereo mix) and beats push it further on top. For songs carried by a melody
  that glides from note to note (a legato synth line), switch that song to
  pulse on every note. It stays perfectly round.
- **A tonearm** rests on the record while music plays and moves inward as the
  track goes. It lifts when you pause.
- **A faint ring of ticks** around the rim follows the spectrum.
- **Lyrics, line by line** (optional): a pane of frosted glass under the
  record shows the song's lyrics as they're sung, the current line bright and
  the panel gliding on to the next, like the lyrics view in Spotify.
- **It's an overlay, not a window**: no title bar, nothing in your taskbar,
  and clicks pass through everywhere except the record.
- **It can open and close with your music app** on its own.

It needs no account setup or API keys. It reads the track and cover from the
music app over MPRIS, and listens only to that app's own audio stream, so
notifications and other apps don't move it. With Spotify and YouTube Music both
open, it follows whichever one is playing.

## Requirements (Linux)

- Linux with the **Spotify desktop app** or **YouTube Music** as the
  [Pear Desktop](https://github.com/pear-devs/pear-desktop) app (formerly
  th-ch's YouTube Music). Web players in a browser aren't followed.
- **PipeWire** (with pipewire-pulse) or **PulseAudio**
- **Python 3.9+**, **GTK 3** with PyGObject, and **playerctl**
- For the overlay: a Wayland compositor with layer-shell support, such as
  **Hyprland, Sway, KDE Plasma, niri, river or Wayfire**, plus
  **gtk-layer-shell**. Elsewhere (GNOME, X11) Vinyl runs as a small borderless
  window instead.

You don't need to work these out yourself. `./install.sh` checks everything
and prints the exact command for anything missing. For reference:

| Distro | Packages |
| --- | --- |
| Arch, Manjaro, EndeavourOS, CachyOS | `sudo pacman -S --needed python-gobject python-cairo gtk3 gtk-layer-shell playerctl libpulse` |
| Debian, Ubuntu, Mint, Pop!_OS | `sudo apt install python3-venv python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1 playerctl gir1.2-playerctl-2.0 pulseaudio-utils` |
| Fedora | `sudo dnf install python3-gobject python3-cairo gtk3 gtk-layer-shell playerctl pulseaudio-utils` |

`libpulse` and `pulseaudio-utils` only provide the `parec` and `pactl` command
line tools. They work alongside PipeWire and don't replace it.

## Install on Linux

```sh
git clone https://github.com/IcedLimes/vinyl-visualizer.git
cd vinyl-visualizer
./install.sh
```

The installer sets up a Python environment inside the folder, adds the
`vinyl-visualizer` command to `~/.local/bin` and puts **Vinyl** in your app
menu. Nothing is installed system-wide. Keep the folder where it is; if you
move it, run `./install.sh` again.

To update: `git pull && ./install.sh`.

## Windows and macOS (experimental)

Download the installer for Windows 10/11 or the disk image for macOS 13+ from
the [Releases page](https://github.com/IcedLimes/vinyl-visualizer/releases).
The release notes explain how to get past the warnings Windows and macOS show
for unsigned apps, and which permissions macOS asks for. These builds are new
and haven't been tried on real machines yet, so please
[report](https://github.com/IcedLimes/vinyl-visualizer/issues) anything that
doesn't work.

They work like the Linux version: the same record, menu and settings, with
these differences:

- Vinyl lives in the **tray** (Windows) or the **menu bar** (macOS) and shows
  the record while Spotify is open. Turn on **Start at login** in its menu so
  it's always ready.
- **Windows** reads the track from the system media controls and hears
  everything you hear, not just Spotify. **macOS** reads the track from
  Spotify over AppleScript and hears only Spotify, through ScreenCaptureKit.
- The delay over Bluetooth isn't measured, so set **Sync offset** by ear.
- Settings are saved in `%APPDATA%\vinyl-visualizer` (Windows) or
  `~/Library/Application Support/vinyl-visualizer` (macOS).

To run it from source instead: `pip install -r requirements-desktop.txt`, then
`python vinyl_desktop.py`.

## Use

Start Spotify or YouTube Music, then run `vinyl-visualizer` or open **Vinyl** from your app
menu. Running it again hides it, and again shows it, which works well on a
keyboard shortcut.

| On the record | Does |
| --- | --- |
| Click the middle | Play / pause |
| Drag | Move it (it remembers where) |
| Scroll | Resize |
| Hover a lyric | It pops out |
| Click a lyric | Play from that line |
| Scroll on the lyrics | Show more lines (up) or fewer (down) |
| Right-click | Play controls, what this song pulses on, quick toggles, Settings…, Hide, Quit |

Vinyl never takes keyboard input, so your keys always go to the window
you're using.

## YouTube Music

Vinyl follows the Pear Desktop app as it is. Out of the box the app shares
only a small 150 px cover, which looks soft on a large record. For a sharp one,
turn on its **Shortcuts (& MPRIS)** plugin (Plugins menu) and restart it:
Vinyl then fetches the cover at 1200 px.

## Open and close with your music app

`vinyl-visualizer --with-spotify` waits quietly in the background. It opens
Vinyl when Spotify or YouTube Music starts and closes it once they've both
quit. (The option keeps its old name so existing start-up lines keep working.)
To have it start
with your session:

| Desktop | Setup |
| --- | --- |
| KDE Plasma, GNOME, Xfce, Cinnamon (anything with XDG autostart) | `./install.sh --autostart` |
| Hyprland (`hyprland.conf`) | `exec-once = vinyl-visualizer --with-spotify` |
| Hyprland (Lua config) | `hl.exec_cmd("vinyl-visualizer --with-spotify")` inside your `hl.on("hyprland.start", ...)` block |
| Sway (`~/.config/sway/config`) | `exec vinyl-visualizer --with-spotify` |
| niri (`config.kdl`) | `spawn-at-startup "vinyl-visualizer" "--with-spotify"` |
| river (`init`) | `riverctl spawn "vinyl-visualizer --with-spotify"` |

It takes effect at your next login. To start it now, run the same command
once. If you quit Vinyl from its menu, it stays closed until a music app next
starts.

## Settings

Right-click the record and choose **Settings…**, or run
`vinyl-visualizer --settings`. Changes apply straight away and are saved to
`~/.config/vinyl-visualizer/settings.json`.

| Setting | Default | |
| --- | --- | --- |
| Size | 380 px | Record diameter. You can also scroll on the record. |
| Spin speed | 8 rpm | Real records turn at 33⅓ or 45. |
| Spectrum ring | 40% | 0 turns it off. |
| Beat pulse | 50% | How much the record swells on the beat. 0 turns it off. |
| Beat bounce | 35% | A soft bounce on every beat, kept in time with the song's tempo, under the beat pulse. It only shows while the song has a steady tempo, and fades out for music without one. 0 turns it off. |
| Pulse follows | Hits | What songs pulse on unless you've chosen otherwise for that song (right-click → *This song pulses on…*): **hits** (drums, chords, accents) or **every note** of the lead line. Per-song choices are remembered. |
| Vocals first | On | While someone is singing, the record swells with their voice and stays up through held notes, and beats still push it further on top. It finds the voice in the centre of the stereo mix, so it works best on songs with a centred lead vocal, and stays off for mono recordings. |
| Sync offset | 0 ms | Fine-tunes when the ring and pulse land relative to what you hear. Vinyl already waits out your output's latency (Bluetooth headphones delay the sound by 100–300 ms); positive values show them later, negative earlier. |
| Record | Picture disc | Or black vinyl with the cover as its label. |
| Track info | Always | Title and artist under the record: always, on hover or off. |
| Sits | Above windows | Or on the desktop, under your windows. |
| Tonearm | On | |
| Lyrics | Off | Timed lyrics under the record, from [LRCLib](https://lrclib.net). Only lyrics for that exact song (title, artist and length) are shown, so some songs have none. Turning this on sends the title, artist and album of each song you play to LRCLib. |
| Lyrics background | On | The frosted glass behind the lyrics. Off, they float on their own, and turn dark (with a light edge) over light windows and light over dark ones, so they stand out from whatever is behind. Telling which takes `grim`, which glances at the strips down the panel's sides every couple of seconds. |
| Lyrics opacity | 100% | Lower makes the lyrics see-through. |
| Lyrics lines | 5 | How many lines the panel shows, 2 to 15. You can also scroll on the lyrics. |
| Hide while no music app is open | On | Fades out, and lets clicks through, while neither Spotify nor YouTube Music is running. |
| Colors | Mono | The record is a duotone from **Shadows** to **Highlights** (black to white by default). **Accent** colors the ring, tonearm and text. Presets: Mono, Sepia, Slate, Crimson. |

Most settings also work from the command line. If Vinyl is already running,
they're sent to it:

```sh
vinyl-visualizer --size 500 --rpm 33.3 --pulse 0.8
vinyl-visualizer --style label --colors Sepia
vinyl-visualizer --layer bottom    # on the desktop, under windows
vinyl-visualizer --reset           # default settings and position
vinyl-visualizer --quit
```

These two take effect when Vinyl starts:

- `--audio system` reacts to everything you hear, not only the music app.
- `--player NAME` follows only that MPRIS player (`spotify`, `youtube-music`,
  or another app's). Run `playerctl -l` to see their names.

Run `vinyl-visualizer --help` for the full list.

## Lyrics

Turn on **Lyrics** in the right-click menu or Settings. The panel draws its
own glass tint; for the frosted blur of what's behind it, ask your compositor
to blur the overlay. On Hyprland that's a layer rule for the namespace
`vinyl-visualizer` with blur on and an ignore-alpha of 0.3. In a Lua config:

```lua
hl.layer_rule({ match = { namespace = "^vinyl-visualizer$" }, blur = true, ignore_alpha = 0.3, xray = false })
```

`ignore_alpha` keeps the blur to the glass, and off the record's shadow.
With xray blur on and the record on the desktop, turn xray off for it as
above: otherwise the glass shows a stale copy of the record behind itself.

While lyrics show, the panel takes the pointer like the record does: the
line under it pops out, a click plays the song from that line, and
scrolling makes the panel taller or shorter.

Lyrics aren't in the Windows and macOS versions yet.

## Troubleshooting

- **The ring and beat pulse don't move.** Vinyl needs `parec` and `pactl`
  (see Requirements). If the app's stream isn't found, it listens to your
  default output instead.
- **It opens as a normal window instead of an overlay.** Your desktop doesn't
  support layer-shell (GNOME, for example), or gtk-layer-shell isn't installed.
- **No cover or track info.** Vinyl follows the Spotify and Pear Desktop
  apps, not web players. Check that `playerctl -l` lists `spotify`, or for
  YouTube Music `YoutubeMusic` or a `chromium.instance…` player.
- **Clicking the record flashes your minimized windows (Hyprland).** If you
  minimize windows to a special workspace, Hyprland hands focus back to the
  last window you used when you click an overlay, even a minimized one, and
  that shows the whole workspace for a moment. A window rule that gives
  windows on that workspace `no_focus` stops it; in a Lua config:
  `hl.window_rule({ match = { workspace = "special:minimized" }, no_focus = true })`.
- **Anything else.** Run `vinyl-visualizer` from a terminal; any errors are
  printed there. Started in the background (with `--with-spotify` or from
  your app menu), it writes them to `~/.local/state/vinyl-visualizer/vinyl.log`.

## Uninstall

```sh
./install.sh --uninstall
```

This removes the command, the menu entry, the autostart entry and the Python
environment. Your settings stay in `~/.config/vinyl-visualizer`; delete that
folder to forget them. If you added a line to your compositor's config,
remove that too.

## How it's built

| File | |
| --- | --- |
| `vinyl.py` | The overlay: GTK 3 layer-shell window, mouse and keyboard, menu, animation |
| `disc.frag`, `disc.py` | The record, ring and tonearm, drawn by one OpenGL shader (moderngl) |
| `offscreen.py` | Draws the record with an OpenGL context of its own (EGL on the Wayland display) and hands GTK each frame as an image: GTK 3's own OpenGL no longer works with Mesa 26.3 |
| `mpris.py` | Track, position and cover from MPRIS (libplayerctl), following whichever music app is playing |
| `sources.py` | The music apps Vinyl follows and how to recognise each one's player and audio stream |
| `lyrics.py`, `lyrics_panel.py` | Timed lyrics from LRCLib, and the glass panel that shows them line by line |
| `audio.py` | The app's audio stream through `parec`, analysed every 10.7 ms into spectrum levels and the beat pulse; reads the output latency from PipeWire |
| `follow.py` | The `--with-spotify` watcher: waits on D-Bus for a music app to appear or quit |
| `settings.py`, `prefs.py` | Saved settings, color presets and the settings window |
| `hypr.py` | Hyprland IPC, for precise dragging |
| `media.py` | The track record and covers, turned black and white (shared by every platform) |
| `vinyl_desktop.py`, `desktop/` | Windows and macOS: a Qt overlay drawing the same shader off screen; Spotify through the system media controls (Windows) or AppleScript (macOS); sound through WASAPI loopback (Windows) or ScreenCaptureKit (macOS) |
| `packaging/`, `.github/workflows/desktop.yml` | Builds the Windows installer and macOS disk images on GitHub Actions (PyInstaller, Inno Setup) |
