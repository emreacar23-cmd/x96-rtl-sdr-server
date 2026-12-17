# Proxy-to-manager control protocol

This document defines the local Unix-domain socket protocol used by the ADS-B-aware `sdr_proxy`.

## Endpoint

Default socket path:

`/data/local/tmp/x96-rtl-sdr/control.sock`

The manager creates the socket and accepts local stream connections. The socket directory must be owned by root and not writable by untrusted Android apps. The manager must remove a stale socket file only after verifying no live manager owns it.

The proxy may accept an optional fourth argument to override the socket path:

`sdr_proxy /absolute/path/rtl_tcp 1234 1235 /path/to/control.sock`

## Session protocol

A single connection represents one exclusive SDR++ lease. Messages are UTF-8/ASCII lines terminated by LF.

1. Proxy accepts one TCP client on port 1234.
2. Proxy opens a Unix socket to the manager and sends:
   `SDRPP_CONNECT\n`
3. Manager serializes the request with all ADS-B start/stop operations:
   - If an ADS-B decoder is active, stop it and wait for process exit.
   - Verify the decoder no longer owns the dongle.
   - Mark state as `SDRPP`.
   - Reply `OK\n` only after ownership is safe to transfer.
   - If ownership cannot be made safe, reply with a non-OK line (for example `BUSY reason\n`) or close the connection.
4. Proxy starts `rtl_tcp` only after receiving exactly `OK\n`.
5. The manager connection remains open for the entire RTL-TCP client session. The proxy sends `SDRPP_DISCONNECT\n` when the session ends, then closes the socket.
6. Manager transitions to `IDLE` on the disconnect message or on EOF (for example, if the proxy crashes). It must not restart ADS-B automatically.

## Fail-closed rules

- If the manager socket is missing, connection fails, response times out (15 seconds), or response is anything other than exactly `OK\n`, the proxy rejects the TCP client and does not start `rtl_tcp`.
- The proxy must release the manager lease on fork failure, backend startup failure, normal client disconnect, and shutdown.
- The `rtl_tcp` child must not inherit the manager lease descriptor.
- The manager must never grant a second owner while a lease is active.
- An ADS-B start request while state is `SDRPP` must return conflict/busy.
- Returning to `IDLE` after SDR++ disconnect is mandatory; ADS-B restart is always explicit.

## Manager implementation requirements

The manager must handle the lease connection in a dedicated worker or equivalent non-blocking state machine. It must not reply `OK\n` before ADS-B shutdown is confirmed. It must treat malformed messages as protocol errors and close the connection. A client disconnect/EOF is authoritative lease release.

The HTTP API must not share the raw Unix socket with browser clients. Only the local manager and proxy use this socket.
