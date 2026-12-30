# Slicing with MakerBot's command-line slicer

`tools/slice/slice.py` turns an STL into a `.makerbot` file for the Replicator (5th Generation) with the `mk12` extruder. It runs
MakerBot's own slicer (`sliceconfig` and `miracle_grue` from the Linux 3.9.1 packages) without MakerBot Desktop or conveyor.
It also runs on the Mac, with the slicer from the macOS version: see `mac.md` for that setup and the differences.
It never contacts the printer. One file from it has been printed, successfully: a 10 mm cube with a raft
(`docs/print-tests.md`).

## Setup on Linux

Needs Linux on x86_64 with Python 3.8 or later, `curl`, `ar`, `tar`, `xz`, and either bubblewrap (`bwrap`) or `nix`. Tested on NixOS
with Python 3.14. No root is needed and nothing is installed on the system.

    # from the Mac: copy the scripts
    ssh user@linux-machine mkdir -p makerbot-slicer/tool
    scp tools/slice/*.* user@linux-machine:makerbot-slicer/tool/
    # on the Linux machine
    ~/makerbot-slicer/tool/setup.sh

`setup.sh` downloads the packages listed in `packages.tsv` from MakerBot and Ubuntu, checks their SHA-256 hashes and unpacks them into
`~/makerbot-slicer/root` (about 105 MB with the downloads). The packages' install scripts are not run. Set `MAKERBOT_SLICER_DIR` to use
another directory. If that directory holds a `root` that `setup.sh` did not make, it stops. To remove everything, delete `root` and `debs`.

The binaries need Ubuntu 16.04 libraries (Boost 1.58, and OpenMesh 3.2 from MakerBot's own package server), so they run in a
bubblewrap sandbox that shows them only those libraries and a temporary work directory. The sandbox has no network. If `bwrap` is not on
`PATH`, `nix shell nixpkgs#bubblewrap` provides it for each run; the first run may download it.

## Use

    ~/makerbot-slicer/tool/slice.py cube.stl cube.makerbot
    ~/makerbot-slicer/tool/slice.py cube.stl cube.makerbot -x 60 -y -40 --layer-height 0.3 --infill 20 --supports --no-raft

| Option | Meaning | Default |
|---|---|---|
| `-x`, `-y` | Centre of the model on the plate, in mm from the plate's centre | 0, 0 |
| `--layer-height` | 0.1 to 0.3 mm | 0.2 |
| `--infill` | 0 to 100 % | 10 |
| `--supports` | Print supports | off |
| `--support-angle` | With `--supports`: support surfaces that lean out more than this, 10 to 80 degrees from vertical | 68 |
| `--support-bridges` | With `--supports`: also support spans that are held up at both ends | off |
| `--no-raft` | Print without a raft | raft |
| `--slow-fill` | Print the fill and the inner outlines at 30 mm/s instead of 90. May help against slits in top surfaces, not proven yet (`docs/surface-settings.md`) | off |

- STL units are mm. The model keeps its orientation; its own X/Y/Z offset is ignored, because the script centres it on the chosen
  position and stands it on the plate. (The slicer itself uses the STL's X/Y as they are.)
- The plate is X -126 to 126 and Y -99.5 to 99.5. Positive X is right and positive Y the back, seen from the front of the printer: the
  first print landed there (`docs/print-tests.md`). The slicer's schema (`miracle_grue --config-schema`) says of
  `fixedShellStartDirection` that 0 "points toward the back of the printer" and that the start point turns clockwise as the angle
  increases. On the test cube, 0 starts the shells at a +Y corner, 90 at a +X corner, 180 at a -Y corner and 270 at a -X corner.
- The position picker and the MCP server offer `--support-angle`, `--support-bridges` and `--slow-fill` too.
- The other settings are MakerBot's defaults for `replicator_5`, `mk12` and PLA: 215 °C, 2 shells.

On success it prints a JSON summary (print time, filament, layers, settings, `print_bounds_mm`) and exits 0. On failure it prints the reason,
writes no output file and exits 1 (2 for wrong options, 3 if the slicer is missing or can't start). Before it writes the output file it checks that:

- `meta.json` has bot type `replicator_5`, tool type `mk12` and 215 °C;
- every move stays inside the build volume (252 x 199 x 148 mm);
- all printed lines, raft and supports included and with their line width, lie on the plate. The raft reaches 5.24 mm beyond the test
  cube on each side, so a model needs about that much room.

It does not judge whether a model will print well (overhangs, thin walls, small contact area). That is issue #4.

### Which overhangs get support

`--support-angle` sets the slicer's `supportAngle`. 0 degrees is a vertical wall and 90 a flat underside, so **a lower angle gives more
support**. MakerBot's default for PLA is 68, which leaves a surface leaning 55 degrees unsupported; `--support-angle 50` supports it:

    ~/makerbot-slicer/tool/slice.py model.stl model.makerbot --supports --support-angle 50

Measured on blocks 12 mm high with one leaning side (0.2 mm layers, no raft). Every block got support when the angle was set below its
lean, and none when it was set above:

| Lean from vertical | Without supports | 68 (default) | 60 | 50 | 30 | 15 |
|---|---|---|---|---|---|---|
| 20 | 1.46 g | no support | no support | no support | no support | 1.66 g |
| 45 | 1.77 g | no support | no support | no support | 2.19 g | 2.19 g |
| 55 | 2.14 g | no support | no support | 2.68 g | 2.68 g | 2.68 g |
| 66 | 2.68 g | no support | 3.46 g | 3.46 g | 3.46 g | 3.46 g |
| 70 | 3.04 g | 4.02 g | 4.02 g | 4.02 g | 4.02 g | 4.02 g |

The slicer itself takes 0 to 90, but the ends are not useful, so the script refuses them. From 89 degrees it can leave out the support
under flat undersides (seen at 0.3 mm layers), and at 90 it can fail on models with flat undersides. Below 10 it can only add support to walls that
are almost vertical.

`--support-bridges` sets `doSupportUnderBridges`. The slicer prints a flat underside between two posts as a bridge, without support, and
lowering the angle is no substitute: a 20 mm span got no support at 68 or 40 degrees and only a little at 10, but full support with
`--support-bridges` (2.71 g to 3.65 g). A plate on a single post gets support either way. Use it when a bridge would sag.

Which angle this printer needs is not known; nothing has been printed with supports yet. The files' other support settings are
MakerBot's defaults. The JSON summary shows only whether supports are on; the angle is in `meta.json`, under `miracle_config`.

## Test cube

20 mm cube, default position, on the NixOS machine. One slice takes about 0.6 s.

| Settings | Layers | Printed Z (mm) | X and Y (mm) | Time | Filament |
|---|---|---|---|---|---|
| Default (0.2 mm, raft) | 105 (100 + 5 raft) | 0.3 to 21.38 | -15.24 to 15.24 | 21 min | 4.05 g |
| `--no-raft` | 100 | 0.2 to 20.0 | -10 to 10 | 19 min | 3.13 g |
| `--layer-height 0.1` | 206 | 0.3 to 21.65 | -15.24 to 15.24 | 36 min | 4.46 g |

The time is the slicer's own estimate. `num_z_layers` in `meta.json` is one higher than the layer count above.

`tools/slice/test_slice.py` checks this and the refusals. Without a slicer it runs only the tests that don't slice.

## Differences from the official samples

Compared with `cube.makerbot` in `reference/repos/charely6__mbotmake/testcases/makerbotslicer makerbot/`: also a 20 mm cube with
raft for `replicator_5`, but for the `mk13` extruder and from a newer slicer (5.24.1; ours reports 3.9.4).

| | Ours | Sample |
|---|---|---|
| `meta.json` version | 1.0.0 | 1.2.0 |
| Only in one | `machine_config`, `printer_settings`, `thing_id`, `toolhead_0_temperature`, `max_extrusion_flow_*` | `bounding_box`, `commanded_duration_s`, `model_counts`, `platform_temperature`, `preferences`, and list forms such as `tool_types` |
| `material` | `PLA` | `pla` |
| Thumbnails | none | six PNG files |
| First command | 1 mm retract at the start position, undone (`Restart`) at the first print position | `set_toolhead_temperature` 215; no retract. At the first print position a `Long Restart` command, which ours does not have |
| Temperature | only in `meta.json` | in `meta.json` and the toolpath |
| Comments in the toolpath | none | layer and material notes |
| Retract | 1.0 mm | 0.5 mm |
| Fan | 0.5 | 0.5 and 0.95 |
| Raft edge beyond the model | 5.24 mm | 3.99 mm (from its `bounding_box`) |
| `num_z_layers`, time, filament | 106, 21 min, 4.05 g | 107, 25 min, 4.71 g |

The first print finished well without the `Long Restart`. In the sample it has feed rate 0 and pushes no filament
itself; what the printer does with it is not known.

## How a file starts and ends

- The file starts at X -125, Y -99 and crosses the plate to the first print position at 150 mm/s, with the nozzle at Z 0.2 mm without a
  raft and 0.3 mm with one. Keep the plate clear of clips and tape edges that stand up.
- It ends with a retract at the last printed point. The nozzle is not lifted or moved away in the file; the printer does that itself.
  After the first print a thin string ran from the cube to the front right.

Firmware 2.6.1 accepts the older `meta.json`. The printed file had six thumbnails added to it, which `slice.py` does not do. What the
printer's screen shows without them has not been tried.
