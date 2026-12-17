# ADS-B manager

The manager is the single authority for RTL-SDR ownership. It provides a local
Unix-domain lease to `sdr_proxy` and a small authenticated HTTP API.

## Current implementation status

- Unix socket lease protocol implemented in `src/adsb_manager.py`.
- Proxy handoff protocol implemented in `src/sdr_proxy.c`.
- HTTP status/start/stop endpoints implemented.
- Decoder binary and argv are intentionally not configured yet. The manager
  returns HTTP 503 for ADS-B start until a validated ARMv7 decoder command is
  added to the root-owned configuration.
- HTTP binds to loopback (`127.0.0.1:8765`) by default. LAN exposure is not
  enabled until authentication and firewall/access policy are reviewed.

## Configuration

Copy the example file to the runtime state directory, then edit it:

```sh
su -c 'mkdir -p /data/local/tmp/x96-rtl-sdr'
su -c 'cp /data/data/com.termux/files/home/x96-rtl-sdr-server/config/adsb-manager.example.json /data/local/tmp/x96-rtl-sdr/adsb-manager.json'
su -c 'chmod 600 /data/local/tmp/x96-rtl-sdr/adsb-manager.json'
```

Replace `api_token` with a randomly generated secret of at least 24 characters.
Keep `http_host` at `127.0.0.1` during development.

The `decoder_command` property must be an argv array, not a shell string. It
must remain empty until an ARMv7-compatible decoder has been built and tested.
Never put shell fragments, pipelines, or user-supplied values in this array.

## Run manually (development only)

The manager must run as root so it can stop/start the SDR processes and create
the protected control socket. The example below assumes the project is already
present in Termux:

```sh
su -c 'export PYTHONPATH=/data/data/com.termux/files/usr/lib/python3.14/site-packages; /data/data/com.termux/files/usr/bin/python /data/data/com.termux/files/home/x96-rtl-sdr-server/src/adsb_manager.py'
```

Do not run the updated service script on the production device yet. The updated proxy intentionally rejects connections if the manager socket is unavailable. First complete host-side review, compile the proxy with Termux clang, and prepare a device backup and rollback.

## HTTP API

All endpoints except `GET /health` require:

`Authorization: Bearer YOUR_API_TOKEN`

- `GET /health` — unauthenticated process health check.
- `GET /api/status` — current mode and process status.
- `POST /api/adsb/start` — explicitly start the configured decoder.
- `POST /api/adsb/stop` — stop the decoder and return to idle.

Possible modes are `IDLE`, `ADSB`, and `SDRPP`. An ADS-B start request while
SDR++ holds the lease returns HTTP 409. After SDR++ disconnects, the manager
returns to `IDLE`; it never restarts ADS-B automatically.

The HTTP listener is loopback-only by default. Do not expose it to the LAN or
internet without adding a reviewed authentication/session design and network
access controls.

## Important deployment warning

This code is a development implementation, not yet validated on the X96. It
has not been deployed to the device. The current production proxy and
Termux:Boot script must remain untouched until:

1. Python syntax and unit tests pass.
2. The updated `scripts/server.sh` is reviewed and its shell syntax is checked on-device in a non-disruptive way.
3. Proxy C code compiles with Termux clang.
4. The manager and proxy pass lease lifecycle tests.
5. A compatible ADS-B decoder is built and tested with the actual receiver.
6. A backup and rollback procedure are prepared.
