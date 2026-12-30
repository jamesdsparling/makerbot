# Slicer settings and gaps in top surfaces

**If the top has slits between the fill lines, try `slice.py --slow-fill`.** It prints the fill and the inner outlines at 30 mm/s instead of
90. It is off by default, because no print has shown yet that it helps.

This page first said "change nothing". That was wrong: it was worked out from sliced files only, and a flat model with lettering
then printed with a poor top (`print-tests.md`, print 2). The numbers below show where the slicer plans lines, not how much plastic arrives.

## Slits in the printed top

The slits lie between the fill lines, over the whole top. The maintainer's photo was laid over the path of the top layer (the outlines overlap 97 %).

| | |
|---|---|
| Shown by the photos and the file | The unfed line ends described below are not the main cause: they are only about 3 % of the top, and the slits are all over it. The fill and the inner outlines are printed at 90 mm/s. The parts that came out well are slower: the outer outline (20 mm/s) and the first layer (30 mm/s) |
| Likely, not proven | At 90 mm/s the short, turning fill lines get too little plastic |
| Possible | The filament is thinner than the 1.77 mm the slicer assumes. At 1.70 mm everything gets 8 % less plastic. The maintainer's filament has not been measured |

### What `--slow-fill` changes

It sets `extrusionProfiles.infill.feedrate` and `extrusionProfiles.insets.feedrate` to 30. For the printed model:

| | Default | `--slow-fill` |
|---|---|---|
| Fill and inner outlines | 90 mm/s | 30 mm/s |
| Time | 16.4 min | 19.3 min |
| Filament | 1.07 m | 1.07 m |

In `meta.json` only those two settings change, besides the time, flow, command count and id. The raft, the outer outline and bridges keep
their speeds. The speed applies to all fill, not only the top: `roofSurfaceFills` has no effect in this slicer, also when it is mapped.

To find the cause, measure the filament first, then print the same model with and without `--slow-fill`. If both have slits, speed is not the
main cause.

## The measuring error

About 3 mm before each retraction the slicer stops feeding filament but keeps moving along the line. It tags these moves
`Trailing Extrusion Move`. The pressure left in the nozzle is meant to print them. `slice_check.py` counted them as not printed, so
it reported a groove about 0.4 x 3 mm at the end of many lines, and missing edges where the outlines end.

The same files, sliced on the Linux machine with the default settings:

| | Trailing moves | Grooves in the top layer | Hollow through the top 5 layers | Edge not printed |
|---|---|---|---|---|
| Left | not counted | 11, 4.9 mm2 | 3, 0.7 mm2 | 2.1 mm2 |
| Left | counted | 11, 0.9 mm2 | 2, 0.1 mm2 | 0 |
| Right | not counted | 9, 6.5 mm2 | 0 | 2.1 mm2 |
| Right | counted | 6, 0.5 mm2 | 0 | 0 |

`slice_check.py` now counts these moves. For an earlier file (`--file`) it uses the position given with `-x` and `-y`, default 0.

### Does the last 3 mm really print?

Two things support it. Neither is a direct measurement:

- **It is a slicer setting.** `preOozeFeedstockDistance` is 0.1 mm of filament, which is enough for about 3 mm of line. After most
  retractions the slicer feeds 0.1 mm extra (`restartExtraDistance`).
- **The 10 mm cube printed well** (`print-tests.md`) with the same setting. In each of its top six layers, two lines end with 3.08 mm of
  these moves. One is always the outline, at the same corner, so a real gap would show as a notch there. The maintainer's photos show square edges
  and a closed top, with one small dark mark near a top corner; whether that mark is related is not known.

The end of a line may still come out thinner than the rest. The print does not settle that: it has slits
everywhere, not only at line ends.

## Other settings tried

Worked out from sliced files before that model was printed. Speeds were left alone.

23 changes, one at a time, each on both halves at the same six plate positions up to 0.4 mm apart (288 slices with the defaults, on the
Mac). Several positions are needed because the uncorrected numbers moved by up to 3 mm2 with position alone. The values are averages with
the trailing moves counted. "Plastic" is the volume of the top layer compared with the space it has to fill.

| Setting (default) | Tried | Grooves left / right, mm2 | Plastic left / right | Time left / right, min | Filament left / right, m |
|---|---|---|---|---|---|
| Defaults | | 0.92 / 0.54 | 102.0 / 101.7 % | 16.4 / 16.7 | 1.071 / 1.096 |
| `insetDistanceMultiplier` (1.0), space between shells | 0.9 | 0.43 / 0.10 | 104.6 / 103.6 % | 16.4 / 16.8 | 1.077 / 1.102 |
| `infillShellSpacingMultiplier` (0.55), infill to shell | 0.45 | 0.38 / 0.38 | 104.3 / 103.4 % | 16.5 / 16.8 | 1.077 / 1.101 |
| | 0.35 | 0.38 / 0.38 | 105.8 / 106.4 % | 16.6 / 16.9 | 1.084 / 1.108 |
| | 0.7 | 2.77 / 1.35 | 99.7 / 99.5 % | 16.2 / 16.6 | 1.063 / 1.089 |
| `gridSpacingMultiplier` (0.99), space between fill lines | 0.95 | 0.77 / 0.78 | 105.2 / 104.4 % | 16.7 / 17.0 | 1.089 / 1.114 |
| | 0.9 | 0.38 / 0.41 | 108.4 / 107.5 % | 17.2 / 17.4 | 1.114 / 1.142 |
| `numberOfShells` (2) | 1 | 0.49 / 0.09 | 101.6 / 102.1 % | 15.8 / 16.2 | 1.047 / 1.071 |
| | 3 | 1.57 / 1.26 | 101.4 / 101.1 % | 16.8 / 17.1 | 1.094 / 1.120 |
| `coarseness` (0.0001), detail removed | 0.01 | 0.51 / 0.33 | 103.2 / 102.3 % | 16.5 / 16.9 | 1.068 / 1.093 |
| | 0 | 0.99 / 0.57 | 102.4 / 102.0 % | 16.6 / 17.0 | 1.072 / 1.096 |
| `solidFillOrientationOffset` (0), fill direction | 45 | 0.79 / 1.48 | 101.0 / 101.9 % | 17.0 / 17.6 | 1.068 / 1.099 |
| `doInternalSpurs` (off), thin-gap fill | on | 1.42 / 1.01 | 102.4 / 101.9 % | 16.5 / 16.9 | 1.071 / 1.096 |
| `maxConnectionLength` (10), longest joining line | 3 | 1.19 / 0.54 | 100.9 / 101.3 % | 16.4 / 16.7 | 1.045 / 1.079 |
| | 0 | 1.47 / 0.69 | 97.5 / 97.6 % | 17.0 / 17.3 | 1.027 / 1.059 |

No useful change in the grooves (within 0.1 mm2):

- `roofThickness` 1.2 (default 0.8): more solid top layers, and 1 min longer.
- `doFixedShellStart` off: outlines start elsewhere.
- `minSpurWidth` 0.05 with `minSpurLength` 0.1 (0.12 and 0.34), and `doExternalSpurs` off (on): shortest and thinnest single lines.
- `adjacentFillLeakyConnections` off (on), `adjacentFillLeakyDistanceRatio` 2.0 (1.4), `leakyConnectionsAdjacentDistance` 0 (0.8),
  `shellsLeakyConnections` off (on): whether short joins between lines are fed.
- `maxConnectionLength` 30 (10).

The schema (`miracle_grue --config-schema`) also has `extrusionVolumeMultiplier` (not set), which feeds more plastic everywhere. It was
not tried: that is over-extrusion.

## Why none of these is recommended

- The two best, `insetDistanceMultiplier` 0.9 and `infillShellSpacingMultiplier` 0.45, save 0.2 to 0.5 mm2 of specks on a surface of
  several hundred mm2. In the pictures the top looks almost the same, and the lettering is unchanged.
- Both do it by overlapping lines: 2 to 3 % more plastic in a top layer that is already slightly overfull. That can make ridges, which
  these numbers don't show.
- One shell gives a weaker wall. `coarseness` 0.01 follows the model less closely: lines cover 14 % of the lettering instead of 9 %, and
  the plastic outside the model's outline and over the lettering in the top layer roughly doubles, from 4.4 to 8 or 9 mm2.
- Combinations were not tried, because the planned lines leave so little to gain.

If a print with `--slow-fill` still shows gaps between the outline and the fill, try `insetDistanceMultiplier` 0.9
first. In `meta.json` it changes one setting, `miracle_config.insetDistanceMultiplier` from 1.0 to 0.9, besides the time,
filament, flow and command counts that differ in every file. `tools/send/file_check.py` refuses such a file until its settings check
is extended.
