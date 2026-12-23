# Sending a file to the printer over USB

`tools/send/send` reads the printer's status and copies a sliced `.makerbot` file into its internal storage, through the USB-B port,
without MakerBot Desktop. **It can't start a print**: James does that on the printer's screen.

**Not yet tried on the real printer.** Everything below was tested against a simulated printer (`tools/send/simulator.py`).

## Use

    tools/send/send status
    tools/send/send upload cube.makerbot
    tools/send/send upload cube.makerbot --name cube-2.makerbot

It runs on the Mac and needs Nix, which provides Python with pyusb and libusb at a fixed version (`tools/send/python.nix`). Nothing is
installed; `nix-collect-garbage` removes them and the next run downloads them again. `status --json` shows everything the printer
answered, including its serial number.

`upload` stops before contacting the printer unless the file passes the checks of `slice.py` (`replicator_5`, `mk12`, 215 C, inside the
build volume). It also refuses a file that asks for heat elsewhere: another `toolhead_0_temperature`, a heated chamber or plate, or a
temperature command in the toolpath. On the printer it refuses when something is running or the name is already taken.

## Uploading without printing

Possible, according to the firmware code. A file put in `/home/things` is only stored. `put_init`, `put_raw` and `put_term` write the
file and report progress to a print process only if one is waiting for that path (`transfer.py`, `server.py:1602-1624`). Printing takes
a separate `print` call, which this program does not contain. The printer's screen program has the path `/var/home/things`, which is the
same folder (`/home` is a link to `var/home`), and the text "Internal Storage" (strings in `printerpanel`, 2.6.1). So the file
should appear there (inferred). If the screen does not list it, or hangs as in #10, starting a print needs another way: a new issue.

## Calls used

These are all the calls the program can send. `ALLOWED` in `tools/send/printer.py` lists them with a check for every parameter, and any
other call or parameter raises an error before a byte is sent.

The evidence is `kaiten`, the printer's own service, in firmware 2.6.1. In that version `transfer.py`, `usb.py`, `jsonrpc.py` and
`json_reader.py` are identical to the Replicator+ copies in
`reference/repos/abbrowna__makerbotGcodeBridge/mbot ripped files/site-packages/kaiten/`; `server.py` differs only in its TLS setup (from line
1020, so later line numbers are about 14 lower in 2.6.1). Line numbers are those of the copies. "Desktop" is `conveyor` 3.10.1,
`machine/birdwing.py`.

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
- The end of a USB transfer is a packet that is not full. When only full packets are left, the last byte is sent on its own, so the
  printer's driver does not wait for more. This is a precaution, not something seen on the printer.
- The printer drops a USB client that leaves a message unread for 5 seconds (`usb.py`, `USBTimeoutGenerator`). After an interrupted
  upload, wait 10 seconds before the next command.
- When an upload fails with the cable still connected, the program ends it with a wrong CRC, so the printer deletes the part it has.
  After a disconnect it can't: an incomplete file may stay, and the program says so. Delete it on the printer's screen.
- `usb_transport.py` is the only file that knows about USB. A network transport needs the same `read`, `write` and `close`, plus the
  pairing the printer asks for on the network.

## First try on the real printer

James is at the printer, which is idle. The supervisor runs the commands, one at a time, and stops at the first surprise.

1. `tools/send/send status`. Expected: firmware 2.6.1, Smart Extruder 12.1, a plausible temperature, "idle". The printer should not
   move, heat or change its screen. If it does, unplug the USB cable.
2. `tools/send/send status` again after 10 seconds, to see that a second connection works.
3. `tools/send/send upload` with the 10 mm cube from #6. Expected: "is in the printer's internal storage", and still no movement or heat.
4. James opens the internal storage on the printer's screen and looks for the file. Printing it is James's decision.

If macOS refuses access to the device, stop and report the message. Don't use `sudo`.

## Tests

    python3 tools/send/test_send.py

They use the simulated printer and a pretend pyusb, and never open a device. The simulator follows the code above, so it can't show
where the real printer differs from it.
