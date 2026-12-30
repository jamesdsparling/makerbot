# MCP server for slicing

`mcp/server.py` lets an agent slice a model for the Replicator (5th Generation) and check it before the maintainer prints it. It wraps
`tools/slice/slice.py` ([slicing.md](slicing.md)) and only writes `.makerbot` files. It has no code that contacts the printer.

## Setup

The server runs on the Mac, started by Claude Code, and slices there. If the slicer on the Mac is missing or can't start, it sends the
model to the Linux machine over ssh and brings the file back; the temporary copy there is deleted. `sliced_on` in the answer says which
computer was used, and why if it was the Linux machine. Reports and checks always run on the Mac.

Needed: the slicer set up on the Mac as in [mac.md](mac.md). For the second choice, the slicer on the Linux machine as in `slicing.md` and an
ssh key that logs in without a password.

    # Python with the libraries (mcp, numpy, shapely), at fixed versions
    nix-build ~/dev/makerbot/mcp/python.nix -o ~/.local/share/makerbot-mcp
    # add the server to Claude Code, for this project only
    cd ~/dev/makerbot
    claude mcp add makerbot -- \
        ~/.local/share/makerbot-mcp/bin/python3 ~/dev/makerbot/mcp/server.py

Restart Claude Code; `/mcp` should list `makerbot` with three tools. To remove it: `claude mcp remove makerbot`, and delete the link
`~/.local/share/makerbot-mcp`. The libraries then stay in the Nix store until garbage collection. `nix-collect-garbage` removes them
now, but also everything else in the store that is unused.

| Variable | Meaning |
|---|---|
| `MAKERBOT_SLICER_HOST` | ssh name of the second choice. Not set or empty: none |
| `MAKERBOT_SLICER_DIR` | Directory made by `setup-mac.sh` or `setup.sh`, if it is not the default. Each machine reads its own |

## Tools

| Tool | What it does |
|---|---|
| `slice_model` | Slices an STL with a position (`x`, `y`), `layer_height`, `infill`, `supports`, `support_angle`, `support_bridges`, `raft` and `slow_fill`. Returns the report, where it was sliced, and the findings |
| `report` | Reads a `.makerbot` file: print time, filament, size, position, layers, temperature and settings |
| `check_model` | Checks an STL without slicing it, as if printed without supports |

- Paths must be absolute. An existing output file is replaced only with `overwrite`.
- The defaults and limits are those of `slice.py`. A print that does not fit on the plate is refused and no file is written.
- `support_angle` (10 to 80 degrees from vertical, default 68; lower means more support) and `support_bridges` (also support spans held up
  at both ends) are refused without `supports`.
- `slow_fill` prints the fill and the inner outlines at 30 mm/s instead of 90. It may help against slits in top surfaces, not proven yet
  ([surface-settings.md](surface-settings.md)). `fill_speed_mm_s` in the report shows which speed a file has.
- `report` refuses a file that is not for `replicator_5` with `mk12` at 215 °C, or that leaves the build volume.

## Checks

The model is cut into layers and each layer is compared with the one below. Each finding has a position on the plate (`x_mm`, `y_mm`,
and the area it covers) and its height above the bottom of the model. The raft adds 1.38 mm to that on the printer.

| Check | Reported when |
|---|---|
| `could_not_check` | The mesh is broken at some heights, so **problems there may be missing from the list**, or the model is empty between its bottom and top |
| `outside_build_volume` | The model, plus 5.24 mm on each side for a raft, does not fit in 252 x 199 x 148 mm |
| `small_first_layer_contact` | A part of the first layer is under 25 mm², or the model is more than 10 times as high as the square root of its contact area |
| `steep_overhang` | A surface leans out more than 50° from vertical, or is a flat underside, and more than 1 mm² of it is unsupported |
| `unsupported_island` | A separate part starts in the air. Ones under 0.5 mm² that join the model within 0.6 mm are left out |
| `thin_wall` | A wall or pin is narrower than the 0.4 mm nozzle over at least 0.6 mm of height |

Gaps up to 0.05 mm in an outline are closed. `could_not_check` includes the first layer above the broken ones, because there is nothing
to compare it with.

With `supports`, `slice_model` reads the support lines from the sliced file, without the raft's. A spot counts as supported when a
support line is within 2.5 mm sideways, and between 1 mm below and 0.3 mm above it. Only the other overhangs and islands are reported.

**By default the slicer leaves some steep overhangs without support.** Its support angle is 68°: in test slices with supports on, surfaces
leaning 50° to 67° from vertical got no support, and surfaces at 68° and more did. It also leaves out support under bridges. So findings
can remain with supports on. `support_angle` 50 supports the leaning surfaces too, and `support_bridges` the bridges.

The slicer prints a wall narrower than the nozzle as one line (tested from 0.05 to 0.3 mm), so the wall is there, but thicker than
designed and weak.

The limits are rules of thumb. None has been tested on the printer yet.

## What the checks can't detect

- Whether a print sticks, warps, strings or shows poor surface quality.
- How well a bridge prints. A flat underside held at both ends is reported like one held at one end; short ones often print well.
- Gaps and engraved details that are too narrow, and parts too close together to come apart.
- Flat parts of about half a layer or thinner, even if their mesh is broken, and details between two layers.
- Weak spots other than thin walls, such as thin necks or layers that split under load.
- Whether support lines touch the part they should hold, are strong enough, or can be removed.
- Problems at the heights listed as `could_not_check`. Repair the model and check again.
- Bodies whose surface faces inwards, where they overlap another body. The overlap is read as a cavity, and this is not always reported as `could_not_check`.
- Holes in flat, level surfaces of the mesh. They don't break an outline, so they are not mentioned.
- Anything about the printer itself: levelling, filament, extruder condition, clips or tape on the plate.

No findings means none of the checks found a problem, not that the print will succeed.

## Tests

    ~/.local/share/makerbot-mcp/bin/python3 mcp/test_mcp.py

They start the server and use it through an MCP client. Without a slicer the slicing tests are skipped.
