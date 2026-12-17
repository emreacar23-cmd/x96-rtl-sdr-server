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

The updated C proxy now requires an explicit ownership lease from a local ADS-B manager over a Unix-domain socket before it launches `rtl_tcp`. The lease remains open for the entire SDR++ session and is released on disconnect. If the manager is unavailable or does not grant ownership, the proxy rejects the client and does not touch the dongle.

See:

- [ADS-B architecture](docs/ADSB-ARCHITECTURE.md)
- [Proxy/manager lease protocol](docs/PROXY-MANAGER-PROTOCOL.md)

**This branch is not ready to deploy yet.** The Python manager, web API, and ARMv7 ADS-B decoder have not been implemented or validated. Do not build or install this branch's proxy on the X96 until the manager is available; doing so would cause new RTL-TCP connections to be rejected because the required control socket does not yet exist.

## Device facts confirmed

- Android 9, Linux 4.9.113, ARMv7, root access.
- Nooelec NESDR SMArt v5, USB ID `0bda:2838`, serial `74756487`.
- Termux Python 3.14 and existing RTL-SDR binaries/libraries.
- Existing service listens on TCP 1234; internal `rtl_tcp` backend uses loopback port 1235.
- Termux:Boot invokes `scripts/server.sh start`.

## Safety requirements

1. Only one process may own the RTL-SDR USB interface at a time.
2. SDR++/RTL-TCP has priority over ADS-B.
3. ADS-B starts only on an explicit web action.
4. When SDR++ disconnects, the manager returns to idle and must not restart ADS-B automatically.
5. In idle state, no decoder or `rtl_tcp` process may own the dongle.
6. Keep the deployed device files and boot script unchanged until the manager and proxy are tested together and a rollback is prepared.
