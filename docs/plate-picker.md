# Choosing where on the plate to print

`tools/place/place.py` opens a page in the browser with the build plate seen from above. Drag the model to a free area and slice it
there, so the tape wears evenly. It runs on the Mac, listens on this computer only, and never contacts the printer.

## Start

    tools/place/place.py

It needs Python 3.9 or later and the slicer, set up on the Mac as in `docs/mac.md`. If the slicer is missing there or can't start, the
Linux machine slices over `ssh` instead; it must be on and set up as in `docs/slicing.md`, and `ssh` must log in without asking for a
password. The page says which computer sliced, and why if it was the Linux machine. Stop the program with Ctrl-C.

| Option | Meaning | Default |
|---|---|---|
| `--dir` | Where the sliced files and the list of them are kept | `~/makerbot-prints` |
| `--host` | ssh name of the machine that slices if this computer can't; empty for none | `$MAKERBOT_SLICER_HOST`, otherwise none |
| `--port` | Port of the page | 8252 |
| `--no-browser` | Only print the address | opens the browser |

## Use

1. Choose an STL file. It is sliced once at the centre of the plate to find its real outline, raft and supports included. The lines are
   the first layer, which is what touches the tape. The solid shape is the model seen from above.
   The settings are those of `slice.py` (`docs/slicing.md`), and changing one makes a new outline. **Supports** opens two more: the support
   angle (surfaces that lean out more than this from vertical get support, 10 to 80 degrees, normally 68; lower means more support) and
   support under bridges, spans held up at both ends. **Slower fill** prints the fill and the inner outlines at 30 mm/s instead of
   90. It may help against slits in top surfaces, but that is not proven yet (`docs/surface-settings.md`).
2. Drag it to a free area, use the arrow keys (1 mm, or 10 mm with Shift), or type X and Y. Dragging stops at the edge of the plate. A
   typed position that puts any printed line off the plate is refused.
3. **Slice here** writes the `.makerbot` file to the directory above. An existing file is never overwritten: the new one gets a number.
4. After printing a file, tick **Printed** in the list. Its first layer then stays on the plate in orange, also after a restart.
   Slicing alone does not mark an area.
5. After replacing the tape, use **Tape replaced: clear printed areas**. This unticks every file.

Point at a file in the list to see where it prints. **Remove from list** keeps the `.makerbot` file, but hides its area.

If neither computer can slice, the page says why and **Try again** repeats the attempt. The page also shows the matching
`slice.py` command to copy and run by hand next to the STL: on this computer, or on the Linux machine if there is no slicer here. Without the outline, type X and Y; `slice.py` still
refuses a position off the plate. A file made this way is not added to the list.

X and Y are the centre of the model, in mm from the centre of the plate, the same as `-x` and `-y` of `slice.py`. Positive X is
right and positive Y is the back, seen from the front of the printer. The first print landed where the file put it
(`docs/print-tests.md`).

**Keep the front edge free.** After the first print there was filament along the front of the plate, roughly 5 to 15 mm from the front edge,
estimated from the photo: a clear line from the left side to about 25 mm right of the centre, then faint traces almost to the right edge.
That the traces belong to the same line is inferred. The sliced file does not contain it: it is the printer starting extrusion, which is
normal. The page does not show it or keep prints away from it, and the tape wears there whatever position you choose.

## How it works

- `tools/slice/slice_host.py`, shared with the MCP server, picks the computer that slices (`docs/mac.md`). For the Linux machine it sends the
  STL to `slice.py` through one `ssh` command, using a temporary directory there that is deleted afterwards.
- Requests from other web sites are refused. The STL's name is never sent to the Linux machine, and the settings are sent as checked
  numbers.
- `place.json` in the directory above holds the list: position, settings, printed or not, and the first-layer lines of each file, read
  from the sliced file itself. If it is damaged, the program stops instead of overwriting it.
- `tools/place/test_place.py` runs the tests. Some of them run the page in headless Chrome and are skipped without it. With `PLACE_LIVE=1` it also slices an L-shaped model and checks that
  every first-layer line lies within 0.05 mm of where the view showed it, with and without a raft.
