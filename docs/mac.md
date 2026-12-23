# Slicing on the Mac

`tools/slice/slice.py` runs MakerBot's own slicer on an Apple silicon Mac, without the Linux machine. It uses the slicer from MakerBot
Desktop 3.10.1 for macOS, an Intel program that macOS runs through Rosetta 2. Options, checks and output are those in `slicer.md`.
It never contacts the printer. Unlike on Linux, the slicer runs without a sandbox: it can reach the network and the files of the user who
starts it.

## Setup

    tools/fetch-vendor.sh       # only if vendor/ does not have the disk image yet
    tools/slice/setup-mac.sh

It needs Rosetta 2. `setup-mac.sh` checks the disk image against `vendor.tsv`, mounts it read-only and unpacks the slicer into
`~/.local/share/makerbot-slicer/root` (39 MB). It does not run MakerBot's installer and needs no root. Running it again changes nothing.
If `root` exists and was not made by the script, it stops. To remove everything, delete `~/.local/share/makerbot-slicer`.
Set `MAKERBOT_SLICER_DIR` to use another directory.

The setup can be interrupted with Ctrl-C and run again. If that happens while the disk image is being mounted, the script keeps the mount
folder and prints how to eject the image: without that folder macOS cannot eject it, and probably only a restart helps. Two cases are left:

- Killed with `kill -9`, the script can't clean up. Look for `makerbot-image` in the output of `mount` and eject it with `hdiutil detach <folder>`.
- macOS might still mount the image after the script has ended. This was seen with an earlier version; the present one waits for the mount to
  finish first, but only a few interrupts were tested. The printed commands cover this case as well.

Only the files the slicer uses are unpacked, of 407 MB in the package: its three programs, the libraries they link to (from `otool -L`),
its Python code, and Python 3.4 without its tests and unused packages. The 8 test slices below have the same toolpaths with these files
as with all of them.

## Use

    tools/slice/slice.py cube.stl cube.makerbot

The plate picker (`placement.md`) and the MCP server (`mcp.md`) use `tools/slice/dispatch.py`, which picks the computer:

1. This computer, if its slicer works.
2. The Linux machine over ssh, only if the slicer here is missing or can't start.

They always say which one was used and, for the Linux machine, why. A slicing error, such as a model off the plate, is reported
and not tried on the other computer. `slice.py` itself only slices on the computer it runs on.

`MAKERBOT_SLICER_HOST` sets the ssh name of the second computer; set but empty means none. To use the Linux machine on purpose, set
`MAKERBOT_SLICER_DIR` to a directory that does not exist.

## Compared with the Linux slicer

Measured on 2026-12-23 on a Mac with an M1 and macOS 27.2.1. All times include the checks of `slice.py`.

| Model | Mac | Linux |
|---|---|---|
| 20 mm cube | 1.5 s | 0.6 s |
| 60 mm sphere | 13 s | 5 s |
| 60 mm sphere, 0.1 mm layers, 40 % infill, supports | 43 s | 20 s |

The first slice after setup takes about 10 s longer; probably macOS translates the programs then.

Eight slices were compared: four of a cube, two of a plate on a post and two of a sphere, with different layer heights, infill, raft,
supports and one off-centre position.

- Both slicers report version 3.9.4 (`grue_version`), and all settings in `meta.json` are the same.
- Bot type, tool, temperature, layer count, layer heights and print bounds are the same in all eight.
- Two toolpaths are identical to the byte. **The other six differ slightly, and the cause was not found.** In the three cubes with
  a raft, only infill lines and the moves around them differ, shifted by up to 0.17 mm, with the same amount of filament. In the other
  three (the plate with a raft and supports, and both spheres) more of the path differs; filament and print time are within 0.2 %.
- Slicing the cube twice on the Mac gave the same toolpath.
- The Mac files pass the checks in `tools/send/file_check.py`.

No file sliced on the Mac has been printed yet.

## After macOS 27

Apple says Rosetta "will be available through macOS 27" as a general tool, and that later only a subset stays for older games
([Apple](https://developer.apple.com/documentation/apple-silicon/about-the-rosetta-translation-environment)). So expect this slicer to
stop working with macOS 28. The picker and the MCP server then use the Linux machine and say so.

| Option | State | After macOS 27 | Cost |
|---|---|---|---|
| macOS slicer through Rosetta | In use | Expected to stop | Nothing to install |
| Linux slicer in an ARM Linux virtual machine, with Apple's Intel translation | **Not tested** | Unclear, see below | A virtual machine or container |
| Linux slicer with plain emulation (QEMU) | **Not tested on the Mac** | Does not depend on Rosetta | QEMU or a virtual machine, and slow |
| PrusaSlicer and a converter (`approach.md`) | Not built | Lasts, native | Much more work, and output that needs its own checks and test prints |

**Virtual machine.** Before moving to macOS 28, try this without the Linux machine:

1. Make an ARM Linux virtual machine or container with Intel translation turned on.
2. In it, set up the Linux slicer as in `slicer.md`. `setup.sh` only accepts x86_64, and its sandbox (`bwrap`) has not been tried under
   translation, so expect some work there.
3. Give it ssh and set `MAKERBOT_SLICER_HOST` to its name.

For macOS 27, Apple says that Intel translation for Linux programs is part of macOS and needs no Rosetta installation
([Apple](https://developer.apple.com/documentation/virtualization/running-intel-binaries-in-linux-vms)); it does not say there what happens later.
Parallels expects it to go away together with Rosetta ([Parallels](https://kb.parallels.com/en/131226)). Check this when macOS 28 is announced.

**Plain emulation.** On the Linux machine, `miracle_grue` under `qemu-x86_64` 11.1.2 gave the same toolpath as without it, but took 2.4 s
instead of 0.17 s for the cube and 29 s instead of 2.4 s for the sphere: 12 to 14 times as long. The time on the Mac is not known.

## Tests

    tools/slice/test_slice.py       # slice.py with the slicer on this computer
    tools/slice/test_dispatch.py    # which computer is used, and the cube with a wrong name for the Linux machine
