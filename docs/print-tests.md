# Print tests

What happened when files from `tools/slice/slice.py` were printed. The maintainer starts every print.

## 1. 10 mm cube, 2026-12-23

**It worked.** the maintainer: "The print was successful." Firmware 2.6.1 accepted and printed a file from MakerBot's command-line slicer, sent over
the USB cable, without MakerBot Desktop.

| | |
|---|---|
| Printer | Replicator (5th Generation), firmware 2.6.1.724, Smart Extruder 12.1 |
| File | `cube-10mm-thumbs.makerbot`, SHA-256 `8848c3ab...61467e`, with six thumbnails added |
| Settings | PLA, 215 C, 0.2 mm layers, 10% infill, 2 shells, raft, no supports |
| Position | X 60, Y 40: 60 mm right of the plate's centre and 40 mm behind it |
| Slicer's estimate | 55 layers (5 of them raft), 7 min 41 s, 1.00 g |
| Sent with | `tools/send/send upload` (`docs/sending.md`), then started by the maintainer on the printer's screen |
| Surface | Blue tape |

### Result

From the maintainer, and read from three photos, which are not in the repository.

- **Position: as asked.** The raft's centre is about 61 mm right of the plate's centre and 40 mm behind it. This is an estimate from
  pixels, good to a few mm. It confirms that positive X is right and positive Y is the back, seen from the front of the printer.
- **Raft:** flat on the tape. The cube came off it.
- **Cube:** square edges and a closed top, with one small dark mark near a top corner.
- **Size: 10 mm**, as in the model (the maintainer).
- **Quality:** "as expected for this printer, no issues" (the maintainer).

### Seen on the plate

- **A string** runs from the cube to the front right. The file ends at the cube, so the printer itself moved the nozzle away, and the nozzle
  probably oozed on the way (inferred).
- **A line along the front edge**, roughly 5 to 15 mm from the front edge, estimated from the photo: a clear line from the left side to
  about 25 mm right of the centre, then faint traces almost to the right edge. That the traces belong to the same line is inferred. The file
  extrudes only at X 51 to 69 and Y 31 to 49, so the line is not from the file. It is the printer
  starting extrusion, which is normal (the maintainer), so expect the tape to wear there.

### Not tested

- A file without thumbnails, which is what `slice.py` writes.
- Supports, printing without a raft, and other layer heights or infill.
- Other positions, and models larger than this cube. Tested since: print 2, a larger model at the plate's centre.
- Loading from a USB stick: it hangs, for a reason not found yet.

## 2. Flat model with lettering, 2026-12-23

**It printed, but the top surface is poor.** the maintainer: "Imperfections in the lettering, especially in the digits. Generally poor
quality top surface, cuts/holes visible and inconsistent layer line blending. General outline and zigzag are good."

| | |
|---|---|
| Model | A flat model with raised lettering, 3 mm thick, before its lettering was made larger |
| File | SHA-256 `49958815...c88def` |
| Settings | PLA, 215 C, 0.2 mm layers, 10% infill, 2 shells, raft, no supports; fill at the default 90 mm/s |
| Position | X 0, Y 0: the plate's centre |
| Slicer's estimate | 20 layers (5 of them raft), 16 min 21 s, 3.27 g |

### Seen, and why

From two of the maintainer's photos, which are not in the repository: one of the top, laid over the path of the top layer, and one of the underside,
which shows the first layer.

| Seen | Cause | How sure |
|---|---|---|
| Slits between the fill lines, over the whole top | Too little plastic in the fill at 90 mm/s. The slower parts, the outline and first layer, came out well | Likely, not proven |
| | Filament thinner than the slicer assumes. Not measured | Possible |
| Big blob in one "0" | The file ends on the 0.7 mm island in that "0", so the nozzle retracts and stops there | Likely |
| Strings over the lettering and in the hole | Ooze while the nozzle travels | Possible |

This print shows that the advice in `surface-settings.md` to change nothing was wrong. `slice.py --slow-fill` is there to test the likely
cause; nothing has been printed with it yet.
