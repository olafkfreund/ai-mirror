# The screencast

`../assets/demo-desktop.mp4` is an agent driving a real desktop through
ai-mirror: typing (Unicode included) in a text editor, clicking a calculator to
`7+6=13`, then filling and submitting a web form in Chrome — targeted through
the accessibility tree, typed with real keystrokes — and walking browser
history with the mouse side buttons.

Re-record it after a change:

    ./rz status                 # drives ai-mirror on the desktop host over ssh
    scp testapp.html <host>:/tmp/
    scp record.sh <host>:/tmp/rec.sh
    ssh <host> 'setsid /tmp/rec.sh >/dev/null 2>&1 </dev/null &'
    ./demo.sh
    ssh <host> 'touch /tmp/STOPREC'
    ssh <host> 'cd /tmp/frames && ffmpeg -framerate 10 -pattern_type glob -i "*.jpg" \
        -c:v libx264 -pix_fmt yuv420p -crf 23 -movflags +faststart -y /tmp/demo.mp4'

`record.sh` captures frames with `grim -t jpeg` (22 ms a frame at 0.75 scale on
razer) rather than `wl-screenrec`, which recorded a frozen buffer there — every
frame of an 80 s take was identical while `screenshot` proved windows were on
screen.

`rz` exports the Hyprland session environment before calling `ai-mirror`, which
a non-login ssh shell does not have; without it every call fails with
`HYPRLAND_INSTANCE_SIGNATURE not set` (and `doctor` still passes — #32).

`demo.sh` opens the editor on an explicit fresh file: the unnamed draft buffer
is restored on every launch, so a second take appends under the first.

`demo.sh` takes `RZ_BIN` (the driver to use, default `./rz`) and `GEN` (the
control generation from `status`), so the same script can drive an installed
ai-mirror or a working copy:

    RZ_BIN=./rzdev GEN=19 ./demo.sh

`rzdev` is the same idea as `rz` but runs a working copy from `/tmp/aim` inside
the installed package's environment, so `a11y_*` still has its AT-SPI
bindings. Both resolve the host's store paths at call time and take
`AI_MIRROR_HOST` (default `razer`). Deploy the copy first:

    rsync -a src/ai_mirror/ <host>:/tmp/aim/ai_mirror/
    RZ_BIN=./rzdev GEN=<generation> ./demo.sh

The calculator is floated to a fixed 500x700 before it is clicked: it is GTK4
and exposes no buttons to accessibility, and its keypad is a centred column of
fixed width, so coordinates measured against one window size miss against
another.

## Re-record the background showcase

`background.sh` drives `background.html` in a scratch Chrome profile without
touching the cursor or the focused window, prints `verified`, the cursor and the
focused window after each step, and exits non-zero if any of them moved. Run it
in a terminal on an empty workspace; the human presses A on the dialog.

    REC=/tmp/raw.mp4 MON=<a monitor showing an empty workspace> demo/background.sh
    ffmpeg -i /tmp/raw.mp4 -vf scale=1280:-2 -crf 26 -preset slow -movflags +faststart assets/demo-background.mp4
    ffmpeg -i /tmp/raw.mp4 -vf "fps=10,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse" assets/demo-background.gif

Limits: mp4 at most 10 MB, GIF at most 5 MB (cut to three steps if over).
The poster is `ffmpeg -ss 11 -i /tmp/raw.mp4 -frames:v 1 -q:v 3 assets/demo-background-poster.jpg`.

# The pictures

`../assets/new-*.png` come from the disposable guest of `compositor-check`, not from anybody's desktop. The names
and the text in them are invented. Take them again after a change to a dialog or the frame:

    mkdir -p /tmp/pictures
    env -u DISPLAY -u WAYLAND_DISPLAY -u WAYLAND_SOCKET -u HYPRLAND_INSTANCE_SIGNATURE \
        -u DBUS_SESSION_BUS_ADDRESS -u DBUS_SYSTEM_BUS_ADDRESS -u AT_SPI_BUS_ADDRESS \
        nix run .#compositor-check -- --pictures /tmp/pictures

`/tmp/pictures/SOURCE` then lists the commit, the size in pixels and the bytes of each picture. Look at every picture
before you copy it to `assets/`. `new-password.png` and `new-marks.png` are a part of the image the agent gets, at
twice its size; the others show what the person sees. The form switches to the "Agent" cursor by itself, because the guest has no desktop
settings through which ai-mirror could do it.

There is no picture of the live preview: the guest's Hyprland 0.56 does not draw a window on a hidden workspace.
