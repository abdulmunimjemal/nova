# Nova for macOS

Nova's window, floating mascot, menu bar box and meeting windows as a native app. It only shows and sends: the Python
engine still hears, thinks and acts. Off by default.

## Build

    macapp/build.sh            # makes macapp/build/Nova.app; nothing is installed
    macapp/build.sh --test     # unit tests first

Needs macOS 27 and its SDK. The Command Line Tools are enough. No packages are downloaded.

## Turn it on or off

    .venv/bin/python -m novakit.ui.native on      # or: on /path/to/Nova.app
    .venv/bin/python -m novakit.ui.native off
    .venv/bin/python -m novakit.ui.native status

Then restart Nova. `NOVA_NATIVE_UI=0` (off) or `1` (on) wins over the saved choice. If the app does not answer
within 20 seconds, Nova starts the old menu bar by itself.

## How it fits

- Nova starts the app in place of the mascot and writes states and sound levels to its standard input, the same
  lines as before (`novakit/ui/overlay/nova_overlay.py`). When Nova ends, the input closes and the app quits.
- Everything else is the local API and its event stream (`novakit/ui/README.md`), on 127.0.0.1 with the window token,
  read from the data folder each time and never stored or logged.
- `menubar.sock` takes the same commands as before. `quit` and the listening mode go to `control.sock`.
- First-run setup is still the engine's own page, in a plain window.

## Folders

    Core/       the model, the API, sockets, the engine pipe
    Look/       the colours, type, glass, icons and controls that everything is made of
    Panel/      the floating mascot
    MenuBar/    the menu bar item and its box
    Meeting/    the brief before a meeting and the windows over a call: the offer, the pill and the panel
    Window/     the main window, one file per page
    Dev/        the mascot's states, the box and the meeting windows over different backgrounds

## The look

It is the look of the old window (`novakit/ui/web/`), made native. When something changes, keep to this:

- The floating mascot looks and moves like `novakit/ui/overlay/nova.html`, drawn with Core Animation layers in
  `Panel/Mascot*.swift`. No code of ours runs while it moves: a change works out the whole movement once, and steady
  motion repeats on the render server. Where it was dragged is in `overlay.json`, as before.
- The avatar a user may choose instead is drawn from `novakit/ui/avatar/parts.json`, the one file of its art, which the web
  page reads too (`Panel/Avatar*.swift`). Colours arrive worked out by the engine; `build.sh` copies the file into the app.
- `{"talk": {"in": s, "every": s, "levels": [...]}}` on the pipe is the loudness of the voice about to be heard; the
  mouth follows it while the state is speaking.
- The colours in `Look/Palette.swift` are those at the top of `style.css`. Titles are rounded. One accent colour.
- Glass (`novaGlass`) is only for what floats over content: the toolbar, the talk pill, the box, the mascot's Stop button
  and the meeting windows. Content stands on calm surfaces, and glass never lies on glass. The purple lies on the glass
  and not in its tint, because macOS greys a tint out in windows that are not active, and most of these never are.
- It has to look right with Reduce Transparency, Increase Contrast and Reduce Motion, in light and dark.

## Look at it without Nova

    NOVA_MASCOT_SHOTS=/tmp/mascot macapp/build.sh --test                  # pictures of the mascot, no window
    .venv/bin/python -m novakit.ui.avatar_shots /tmp/looks.json            # then add NOVA_AVATAR_LOOKS=/tmp/looks.json

    NOVA_DATA_DIR=/tmp/nv .venv/bin/python -m novakit.ui.server --fake
    NOVA_DATA_DIR=/tmp/nv macapp/build/Nova.app/Contents/MacOS/Nova --shot --open --section tasks --appearance dark
    macapp/build/Nova.app/Contents/MacOS/Nova --shot --gallery            # the mascot's states; --cards: the box

`--shot` opens behind the other windows, never takes the keyboard, and prints the window id for
`screencapture -l ID`. Also: `--detail ITEM`, `--size 1200x720`.

Meetings have a server of their own that plays a made-up call:

    .venv/bin/python scripts/meeting_demo.py --yes --speed 3 --data /tmp/nvm
    NOVA_DATA_DIR=/tmp/nvm macapp/build/Nova.app/Contents/MacOS/Nova --shot --meeting
    macapp/build/Nova.app/Contents/MacOS/Nova --shot --gallery --scene call   # every scene: Dev/MeetingGallery.swift

    .venv/bin/python scripts/meeting_demo.py --brief --data /tmp/nvb          # the brief's card first

    .venv/bin/python scripts/meeting_demo.py --speed 4 --data /tmp/nvt        # a fresh one, waiting for its yes
    NOVA_MEETING_DIR=/tmp/nvt macapp/build.sh --test                          # plays it from the offer to the notes

## Meetings

- Everything comes as `meeting.*` events; after a gap the model reads `meetings/live` again (Core/MeetingModel.swift).
  A card's event always carries its whole text, with a run number, so late and repeated events do no harm.
- The windows are larger than their glass and let the mouse through outside it (Panel/GlassReach.swift). They take the
  keyboard only when the user clicks into a text field, and the call app stays the active one.
- `menubar.sock` also takes `{"cmd": "meeting_panel"}`, with `"show": true` or `false` instead of switching, and
  `{"cmd": "open", "section": "meetings", "detail": "12#8"}` for line 8 of meeting 12.
- The panel opens beside the mascot when there is room, until the user drags it somewhere. The place on each display and
  the text size are in `meeting_panel.json` in the data folder.

## Good to know

- `@State` is written `@ViewState` here (Core/Toolchain.swift): from this SDK on, `@State`, `@Entry` and `#Preview`
  need a compiler plugin that only Xcode has.
- The mascot, the box and the meeting windows are never the active window, so system styles that grey out in inactive
  windows need care there.
