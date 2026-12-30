# Sending a file to the printer over USB

`tools/send/send` reads the printer's status and copies a sliced `.makerbot` file into its internal storage, through the USB-B port,
without MakerBot Desktop. **It can't start a print**: the maintainer does that on the printer's screen.

Used on the real printer once, on 2026-12-23 with firmware 2.6.1: two `status` calls and one `upload` worked, and the file then printed
(`docs/print-tests.md`). Refusals, interrupted uploads and other errors were tested only against a simulated printer
(`tools/send/simulator.py`).

## Use

    tools/send/send status
    tools/send/send upload cube.makerbot
    tools/send/send upload cube.makerbot --name cube-2.makerbot

It runs on the Mac and needs Nix, which provides Python with pyusb and libusb at a fixed version (`tools/send/python.nix`). Nothing is
installed; `nix-collect-garbage` removes them and the next run downloads them again. `status --json` shows everything the printer
answered, including its serial number.

`upload` stops before contacting the printer unless the file has exactly the shape of the files `slice.py` makes, and passes the checks of
`slice.py` (`replicator_5`, `mk12`, 215 C, inside the build volume). `tools/send/file_check.py` compares everything with what is known, so
a file that differs is refused, also when the difference is harmless:

- **Zip:** only `meta.json`, `print.jsontoolpath` and PNG thumbnails, each once, with nothing before, between or after them. The printer
  reads the zip with other code than Python, so two readers must not be able to see different files.
- **JSON:** no repeated keys, no NaN or Infinity.
- **`meta.json`:** exactly the known keys. The model, material, versions and all temperatures have fixed values. `machine_config` and
  `miracle_config`, with the nested temperatures, must match a hash, apart from 13 named settings that follow from the options of `slice.py`
  and one copy of `maxSparseFillThickness`. Those only need the right type and a plausible value. The speeds of the fill and the inner
  outlines must both be 90 mm/s (the default) or both 30 (`--slow-fill`).
- **Toolpath:** only `move`, `toggle_fan` and `fan_duty`, each with exactly its known fields. A `move` has x, y, z, a and a feedrate up to
  150 mm/s, and is never relative.
- **Extrusion:** the last `a` must match both extrusion distances in `meta.json` within 0.01 mm. New filament is limited to 0.35 mm per mm of
  travel plus 0.5 mm that travel must earn back, and a retraction to 1.5 mm. In the slicer's files these are at most 0.305 (the raft's
  2.5 x 0.3 mm lines), 0.1 (extra after each retraction) and 1.0.

Tested on 2026-12-23 with 192 slices of an overhanging model (six layer heights from 0.1 to 0.3 mm, infill 0 to 100%, with and without
supports and raft), and with the three cubes from #6: all pass. The extrusion limits were measured on 276 other slices of four models (the
same ranges), those three cubes and 8 files from the macOS 3.10.1 slicer: all pass. When `slice.py` gets a new option or slicer version,
this check can start refusing its files. For `--slow-fill`, 96 slices of a lettered model from the macOS slicer (three layer heights, four infills,
raft and supports on and off, half of them slow) all pass, and files with 90 and 30 mixed or with 60 are refused.
Compare the new files with old ones before changing `SETTINGS`, `VARIABLE` or the extrusion limits.

On the printer it refuses when something is running or the name is already taken.

Ctrl-C takes effect after the current call, at most a few seconds later on a working connection. The printer then deletes the part it has.

## Uploading without printing

This works: the first upload was stored and listed on the printer's screen, and nothing started until the maintainer started it there. The firmware
code agrees. A file put in `/home/things` is only stored. `put_init`, `put_raw` and `put_term` write the
file and report progress to a print process only if one is waiting for that path (`transfer.py`, `server.py:1602-1624`). Printing takes
a separate `print` call, which this program does not contain. The printer's screen program has the path `/var/home/things`, which is the
same folder (`/home` is a link to `var/home`), and the text "Internal Storage" (strings in `printerpanel`, 2.6.1).

## Calls used

These are all the calls the program can send. `ALLOWED` in `tools/send/printer.py` lists them with a check for every parameter, and any
other call or parameter raises an error before a byte is sent.

The evidence is `kaiten`, the printer's own service, in firmware 2.6.1. In that version `transfer.py`, `usb.py`, `jsonrpc.py` and
`json_reader.py` are identical to the Replicator+ copies in
`reference/repos/abbrowna__makerbotGcodeBridge/mbot ripped files/site-packages/kaiten/`; `server.py` differs only in its TLS setup (from line
1020, so later line numbers are about 14 lower in 2.6.1). Line numbers are those of the copies. "Desktop" is `conveyor` 3.10.1,
`machine/birdwing.py`.

To repeat the comparison, copy `.re/firmware/2.6.1/bundle/rootfs` (a UBIFS image) to an empty directory on the Linux machine and run
this there. Then run `shasum -a 256` on the same four files in the reference directory above.

    nix shell nixpkgs#ubi_reader -c ubireader_extract_files -o out rootfs
    cd out/usr/lib/python3.4/site-packages/kaiten
    sha256sum transfer.py usb.py jsonrpc.py json_reader.py

Done on 2026-12-23, all four equal. The hashes start with `5361ff9a`, `007d70cc`, `21775351` and `a871ecb7`, in that order.

| Call | Effect on the printer | Printer | Desktop |
|---|---|---|---|
| `handshake` | None. Returns model, firmware and serial number | `server.py:1371`, `527-552` | 1908 |
| `get_system_information` | None. Returns extruder, temperature and current process | `server.py:1511` | 1927 |
| `birdwing_list`, only `/things` | None. Lists the internal storage | `server.py:1651` | 2408 |
| `put_init`, only `/things/<name>.makerbot` | Creates the file. Would empty an existing one, so the list is read first | `transfer.py`, `put_init` | 2883 |
| `put_raw` | Appends up to 32768 bytes, which follow the call | `transfer.py`, `put_raw` | 2895 |
| `put_term` | Closes the file. With a wrong CRC32 the printer deletes it | `transfer.py`, `put_term` | 2901 |

The printer puts `/home` in front of every path (`transfer.py`, `_chroot_file_path`). Over USB it asks for no pairing or password
(`server.py:580-618`).

## The USB side

- Vendor 0x23C1, product 5, a printer-class interface with one bulk endpoint each way (Desktop, `connection.py:58-155`). JSON objects
  follow each other without a separator. Desktop writes at most 8192 bytes at a time, and so does this.
- A USB transfer normally ends with a packet that is not full. When the last chunk is shorter than 8192 bytes but has only full
  packets, its last byte is sent on its own, so the printer's driver does not wait for more. This is a precaution, not something seen
  on the printer.
- The exception is a last chunk of exactly 8192 bytes, as in every full 32768-byte block: it is sent whole, with no short packet after
  it. Desktop does the same (`connection.py`, `UsbPrinterConnection.write`, `cap = 8192`), with the same block size.
- If a write fails halfway, the printer may take the next command for the rest of the file. It drops a USB client that leaves a message
  unread for 5 seconds (`usb.py`, `USBTimeoutGenerator`), so wait 10 seconds. That this always recovers is not certain: if `status`
  still gets no answer, restart the printer.
- When an upload fails with the cable still connected, the program ends it with a wrong CRC, so the printer deletes the part it has.
  After a disconnect it can't: an incomplete file may stay, and the program says so. Delete it on the printer's screen.
- `usb_transport.py` is the only file that knows about USB. A network transport needs the same `read`, `write` and `close`, plus the
  pairing the printer asks for on the network.

## First try on the real printer

Done on 2026-12-23, with the maintainer at the printer:

1. `tools/send/send status` answered: firmware 2.6.1.724, Smart Extruder 12.1, idle. A second `status` worked too.
2. `tools/send/send upload` with the 10 mm cube from #6 finished without errors.
3. The maintainer saw no change on the printer while it was connected, and found the file in the list on its screen.

`status` and `upload` should not make the printer move, heat or change its screen. If they do, unplug the USB cable.
If macOS refuses access to the device, stop and report the message. Don't use `sudo`.

## Tests

    python3 tools/send/test_send.py
    MAKERBOT_TEST_FILES=<directory> python3 tools/send/test_send.py

The second form also checks every `.makerbot` file in a directory, to confirm that files from `slice.py` still pass.

They use the simulated printer and a pretend pyusb, and never open a device. The simulator follows the code above, so it can't show
where the real printer differs from it.
