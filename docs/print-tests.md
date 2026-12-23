# Print tests

What happened when files from `tools/slice/slice.py` were printed. James starts every print.

## 1. 10 mm cube, 2026-12-23

**It worked.** James: "The print was successful." Firmware 2.6.1 accepted and printed a file from MakerBot's command-line slicer, sent over
the USB cable, without MakerBot Desktop.

| | |
|---|---|
| Printer | Replicator (5th Generation), firmware 2.6.1.724, Smart Extruder 12.1 |
| File | `cube-10mm-thumbs.makerbot`, SHA-256 `8848c3ab...61467e`, with six thumbnails added |
| Settings | PLA, 215 C, 0.2 mm layers, 10% infill, 2 shells, raft, no supports |
| Position | X 60, Y 40: 60 mm right of the plate's centre and 40 mm behind it |
| Slicer's estimate | 55 layers (5 of them raft), 7 min 41 s, 1.00 g |
| Sent with | `tools/send/send upload` (`docs/sending.md`), then started by James on the printer's screen |
| Surface | Blue tape |

### Result

From James, and read from his three photos, which are not in the repository.

- **Position: as asked.** The raft's centre is about 61 mm right of the plate's centre and 40 mm behind it. This is an estimate from
  pixels, good to a few mm. It confirms that positive X is right and positive Y is the back, seen from the front of the printer.
- **Raft:** flat on the tape. The cube came off it.
- **Cube:** square edges and a closed top, with one small dark mark near a top corner.
- **Size: 10 mm**, as in the model (James).
- **Quality:** "as expected for this printer, no issues" (James).

### Seen on the plate

- **A string** runs from the cube to the front right. The file ends at the cube, so the printer itself moved the nozzle away, and the nozzle
  probably oozed on the way (inferred).
- **A line along the front edge**, roughly 5 to 15 mm from the front edge, estimated from the photo: a clear line from the left side to
  about 25 mm right of the centre, then faint traces almost to the right edge. That the traces belong to the same line is inferred. The file
  extrudes only at X 51 to 69 and Y 31 to 49, so the line is not from the file. It is the printer
  starting extrusion, which is normal (James), so expect the tape to wear there.

### Not tested

- A file without thumbnails, which is what `slice.py` writes.
- Supports, printing without a raft, and other layer heights or infill.
- Other positions, and models larger than this cube.
- Loading from a USB stick: it hangs, see `docs/usb-loading.md`.
