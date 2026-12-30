# makerbot

Slice and send prints to a MakerBot Replicator (5th Generation) without MakerBot Desktop.

The tools run MakerBot's own command-line slicer, so the files are what the printer expects. They cannot start a print:
you do that on the printer's screen.

| Tool | What it does | Docs |
|---|---|---|
| `tools/slice/slice.py` | Turns an STL into a `.makerbot` file, on an Apple silicon Mac or on Linux | [slicing.md](docs/slicing.md), [mac.md](docs/mac.md) |
| `tools/place/place.py` | A local web page to choose where on the plate the model is printed | [plate-picker.md](docs/plate-picker.md) |
| `tools/send/send` | Reads the printer's status and uploads a file over USB | [sending.md](docs/sending.md) |
| `mcp/server.py` | An MCP server that lets an agent slice a model and check it for likely problems | [mcp-server.md](docs/mcp-server.md) |

![Choosing where on the plate to print](docs/screenshots/place.png)

## Use on a Mac

Needs an Apple silicon Mac with Rosetta 2, Python 3.9 or later, and [Nix](https://nixos.org) for `send`.

```sh
tools/fetch-vendor.sh          # download MakerBot's files and check their hashes
tools/slice/setup-mac.sh       # unpack the slicer; installs nothing system-wide
tools/slice/slice.py cube.stl cube.makerbot
tools/send/send status
tools/send/send upload cube.makerbot
```

Then start the print on the printer.

## Status

Tested on one printer: firmware 2.6.1, Smart Extruder 12.1 (`mk12`), PLA at 215 °C. Files for any other printer or extruder
are refused. [print-tests.md](docs/print-tests.md) records the prints made so far. Use it at your own risk, and stay with
the printer.

MakerBot's software and firmware are not in this repository; `vendor.tsv` lists where they come from. Not affiliated with
MakerBot.

## Licence

Copyright © 2026 James Sparling. Free software under the [GNU General Public License v3.0](LICENSE) only: you may use,
change and share it, and anything you publish that is based on it must be under the same licence, with its source.
