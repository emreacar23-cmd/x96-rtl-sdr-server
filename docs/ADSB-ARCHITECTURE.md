# ADS-B integration architecture

## Goals

Add explicit, on-demand ADS-B reception to the X96 while preserving the existing RTL-TCP endpoint and its on-demand behavior.

Hard requirements:

- The Nooelec NESDR Smart v5 is an exclusive resource: only one process may own it.
- The web interface starts and stops ADS-B explicitly.
- An incoming SDR++/RTL-TCP client has priority. The proxy must request an SDR handoff before starting `rtl_tcp`.
- When the SDR++ client disconnects, the state returns to idle. ADS-B must not restart automatically.
- In idle state, neither `rtl_tcp` nor the ADS-B decoder may run. The existing lightweight proxy may remain listening on TCP 1234.
- Keep the current external endpoint TCP 1234 and internal loopback backend TCP 1235.
- Do not modify or deploy device files until the new branch has been reviewed and tested.

## Components

1. **Existing `sdr_proxy`** — remains the TCP 1234 listener and RTL-TCP byte-stream relay.
2. **ADS-B manager** — a small Python service running with the required root privileges. It owns the state machine, starts/stops the ADS-B decoder, serves the web API, and arbitrates SDR ownership.
3. **ADS-B decoder** — candidate: `readsb`, after ARMv7/Android/Termux build and runtime validation.
4. **Web UI** — served by the manager; exposes status and explicit ADS-B start/stop actions. Map integration is a separate UI layer and must not be required for the receiver to operate.

## State machine

- `IDLE`: no SDR process owns the dongle. The proxy may listen on 1234.
- `ADSB`: the ADS-B decoder owns the dongle, started only by an explicit web action.
- `SDRPP`: the proxy has obtained an SDR handoff and its `rtl_tcp` child owns the dongle.

Allowed transitions:

- `IDLE -> ADSB`: explicit web start request.
- `ADSB -> IDLE`: explicit web stop request.
- `ADSB -> SDRPP`: incoming proxy client; manager stops ADS-B, verifies it has exited, then grants the proxy permission to launch `rtl_tcp`.
- `IDLE -> SDRPP`: incoming proxy client; manager grants permission.
- `SDRPP -> IDLE`: proxy reports that its client session ended.
- `SDRPP -> ADSB`: forbidden automatic transition. A new explicit web start is required.

An ADS-B start request during `SDRPP` must be rejected as busy. A second proxy client remains unsupported, consistent with the current single-client proxy.

## Proxy/manager coordination

Use a local Unix-domain control socket under `/data/local/tmp/x96-rtl-sdr/`. The proxy must complete a request/response handshake before spawning `rtl_tcp`:

- On accepted client: request `SDRPP_CONNECT`.
- Manager serializes the transition, stops ADS-B if active, verifies decoder exit and replies `OK` only when the dongle is free.
- Proxy launches `rtl_tcp` only after `OK`.
- On every exit path (normal disconnect, backend startup failure, signal), proxy reports `SDRPP_DISCONNECT`.
- Manager then sets state to `IDLE`; it never restarts ADS-B automatically.

Fail-safe behavior: once the coordinated version is deployed, a missing/unresponsive manager must not allow the proxy to start `rtl_tcp` blindly. This avoids a possible USB ownership collision if the manager or ADS-B process is unhealthy.

The manager must use bounded waits, explicit process tracking, and cleanup on shutdown. The control socket is local-only and must not expose arbitrary command execution.

## Web API and security

Initial API surface:

- `GET /api/status` — current mode, decoder state, proxy state, and last error.
- `POST /api/adsb/start` — explicit ADS-B start; returns conflict while SDR++ owns the dongle.
- `POST /api/adsb/stop` — stop ADS-B and return to idle.

The web UI should be LAN-accessible only when intentionally enabled. Require an authentication token/password for state-changing actions; do not expose a shell or arbitrary process command endpoint. Bind to loopback by default during development. Choose the LAN bind address and credentials during deployment.

## Startup and compatibility

Keep the existing Termux:Boot entry point unchanged. Its current command invokes `scripts/server.sh start`; update that command's implementation so it starts the manager first and the proxy second. The manager must be ready before the proxy accepts clients. Preserve the existing ports and log locations.

The existing device deployment remains untouched until the new branch is built and reviewed. Deployment must include a backup and a rollback command.

## Implementation sequence

1. Add the manager/proxy IPC protocol and unit-level tests without changing the device.
2. Update the C proxy to require a successful manager handoff before starting `rtl_tcp`, including cleanup notifications on every path.
3. Implement the Python manager state machine and local API with explicit process ownership.
4. Add an initial web control page; integrate the aircraft map after receiver operation is validated.
5. Validate/build an ARMv7 `readsb` binary and confirm its RTL-SDR input options.
6. Test transitions and failure cases on a separate test setup where possible.
7. Deploy only after review, with backups and a verified rollback path.

## Known device facts

- X96 Model-X3, Android 9, Linux 4.9.113, ARMv7.
- Root access is available.
- Nooelec NESDR Smart v5, USB ID `0bda:2838`, serial `74756487`.
- Termux Python 3.14 is installed.
- Existing RTL-SDR tools and `librtlsdr.so` are present.
- Existing proxy listens on TCP 1234 and starts `rtl_tcp` on loopback TCP 1235 only for an active client.
- Existing Termux:Boot script calls `scripts/server.sh start`.
- Device currently has approximately 1.3 GB free RAM and 50 GB free `/data` storage.
