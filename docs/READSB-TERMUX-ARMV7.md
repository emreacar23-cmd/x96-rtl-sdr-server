# readsb on Termux / Android ARMv7

## Decision

Use the current `wiedehopf/readsb` fork as the first decoder candidate. Its upstream Makefile supports a manual `make RTLSDR=yes` build and contains ARM-specific compile-time handling. The X96 reports `armv7l`, so the CPU architecture is supported in principle.

This is **not yet a confirmed Android/Termux build**. The upstream build instructions primarily target conventional Linux distributions. Android uses Bionic rather than glibc, so build and runtime validation must happen in Termux before the manager's decoder command is configured.

Upstream:
- https://github.com/wiedehopf/readsb
- https://github.com/wiedehopf/readsb/blob/dev/README.md

## Why build natively in Termux

Do not use a generic Linux ARMv7 binary or a Debian/Raspberry Pi package as the first choice. Build with Termux's own compiler and libraries so the resulting executable targets Android's runtime environment. This avoids assuming that a glibc-linked Linux executable will run under Android's seccomp and linker environment.

Do not use Docker on this Android TV box for this task.

## Build design

Build only the RTL-SDR backend; no BladeRF, HackRF, PlutoSDR, SoapySDR, Debian packaging, systemd, lighttpd, or tar1090 installation is needed for the first test.

The upstream Makefile shows these relevant options:
- `RTLSDR=yes`: compile the RTL-SDR input backend and link librtlsdr/libusb.
- `DISABLE_INTERACTIVE=yes`: omit the interactive terminal UI and its ncurses dependency.
- `OPTIMIZE="-O2"`: use a conservative optimization level for the first ARMv7 build.

The upstream Linux Makefile adds `-lrt`. Android's Bionic environment may not provide a separate `librt`; if the Termux linker reports that `-lrt` cannot be found, remove only `-lrt` from the Linux `LIBS` assignment for this Android build. Do not make this edit to the deployed SDR service or the project's own proxy.

## Termux prerequisites to verify

Use the normal Termux user, not a root shell, for package management. Before compiling, verify availability/install the Termux equivalents of:

- clang
- make
- git
- pkg-config
- libusb
- zstd / libzstd

The box already has a locally built RTL-SDR tree and shared library according to the previous device diagnostics. The exact header, shared-library, and pkg-config locations must be checked before compiling readsb. Do not assume the local `librtlsdr.so` is installed in Termux's standard prefix.

The readsb build needs pkg-config to resolve `librtlsdr`, or explicit include/library paths. If no `librtlsdr.pc` file exists, create a temporary pkg-config file for the existing local build only after confirming the actual header and library paths. Do not overwrite or replace the existing RTL-SDR library.

## First build and validation sequence

Run these as a separate build experiment in Termux. Do not stop the current proxy or alter Termux:Boot.

1. Clone upstream into a separate working directory (not inside the existing `rtl-sdr` or server repository):
   `git clone --depth 1 --branch dev https://github.com/wiedehopf/readsb.git ~/readsb-termux-build`
2. Inspect the Termux compiler and dependency metadata:
   `clang --version`
   `pkg-config --modversion libusb-1.0 zstd librtlsdr`
3. Confirm the RTL-SDR header and shared-library paths, then make pkg-config resolve them without modifying the existing installation.
4. If needed, make the Android-only `-lrt` adjustment described above.
5. Build with:
   `make -j2 RTLSDR=yes DISABLE_INTERACTIVE=yes OPTIMIZE="-O2"`
6. Confirm the executable format and architecture using Termux's `file readsb`, then run:
   `./readsb --help`

A successful compile alone is not sufficient. The next test must confirm that readsb can open the Nooelec receiver, decode live 1090 MHz Mode-S/ADS-B frames, and exit cleanly when sent SIGTERM. That hardware test must be coordinated with the ownership manager; never run readsb concurrently with `rtl_tcp`, SDR++, or another receiver process.

## Planned manager invocation (not yet enabled)

After the binary and receiver test pass, the manager's `decoder_command` can be configured as an argv array, not a shell string. Initial arguments should be limited to the RTL-SDR input and local JSON/network output required by the web UI. The manager must remain the only component that starts and stops this process.

Do not enable this configuration yet. The actual executable path, accepted command-line options, JSON output path, and device access behavior must be confirmed on the X96 first.

## Acceptance criteria

- The binary is an Android/Termux ARMv7 executable.
- `readsb --help` runs without loader or shared-library errors.
- readsb opens the Nooelec receiver when explicitly started by the manager.
- ADS-B messages are decoded and a local aircraft JSON output is produced.
- On manager stop or SDR++ takeover, readsb exits and releases the USB device.
- On SDR++ disconnect, readsb does not restart automatically.
- Existing port 1234 proxy behavior and Termux:Boot startup remain unchanged until the integrated deployment is approved.

## Status

Research completed; no readsb binary has been built or run on the device yet. No device files, running services, or boot scripts were changed as part of this research.
