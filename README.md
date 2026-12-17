# X96 RTL-SDR Server

On-demand RTL-TCP sharing for a rooted Android TV box running Termux, with an in-progress ADS-B integration.

## Target hardware

- X96 Max Plus Q2 (Android 9, `armv7l`)
- Nooelec NESDR SMArt v5 (USB ID `0bda:2838`, serial `74756487`)
- Termux-built Osmocom `rtl-sdr` tools

## Existing stable behavior

The currently deployed proxy listens on TCP port 1234 without opening the USB dongle. When an RTL-TCP client connects, it launches `rtl_tcp` on loopback port 1235 and relays the stream. When the client disconnects, it stops the child process.

## ADS-B integration branch

Branch: `feature/adsb-control`

Implemented on this branch:

- ADS-B/SDR ownership state machine in `src/adsb_manager.py`.
- Persistent Unix-domain lease protocol between manager and proxy.
- Authenticated local HTTP API for status and explicit ADS-B start/stop.
- Decoder process lifecycle tracking and unexpected-exit handling.
- Example root-owned manager configuration.
- Lease lifecycle unit tests.

See:

- [ADS-B architecture](docs/ADSB-ARCHITECTURE.md)
- [Proxy/manager lease protocol](docs/PROXY-MANAGER-PROTOCOL.md)
- [ADS-B manager setup and API](docs/ADSB-MANAGER.md)
- [readsb Termux/ARMv7 build and validation plan](docs/READSB-TERMUX-ARMV7.md)

**This branch is not ready to deploy yet.** The ADS-B decoder command is intentionally unconfigured. An Android/Termux ARMv7 `readsb` build and receiver test, Python tests, Termux C compilation, end-to-end lease tests, and a device rollback plan are still required. The readsb build approach and validation criteria are documented, but have not yet been run on the device. Do not install the updated proxy by itself: it requires the manager socket and will reject RTL-TCP clients when the manager is unavailable.

## Device facts confirmed

- Android 9, Linux 4.9.113, ARMv7, root access.
- Nooelec NESDR SMArt v5, USB ID `0bda:2838`, serial `74756487`.
- Termux Python 3.14 and existing RTL-SDR binaries/libraries.
- Existing service listens on TCP 1234; internal `rtl_tcp` backend uses loopback TCP 1235.
- Termux:Boot invokes `scripts/server.sh start`.

## Safety requirements

1. Only one process may own the RTL-SDR USB interface at a time.
2. SDR++/RTL-TCP has priority over ADS-B.
3. ADS-B starts only on an explicit web action.
4. When SDR++ disconnects, the manager returns to idle and must not restart ADS-B automatically.
5. In idle state, no decoder or `rtl_tcp` process may own the dongle.
6. Keep the deployed device files and boot script unchanged until the manager and proxy are tested together and a backup and rollback are prepared.
