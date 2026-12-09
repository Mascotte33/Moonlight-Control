# Agent screenshot

The agent returns a PNG of the worker's whole X11 screen so a user can see what the bot sees without
a shell or VNC on the machine. Capture is read-only through `mss`; no input library is involved.

## Sub-features

- `screenshot-png` returns `200` with `Content-Type: image/png`, `Cache-Control: no-store` and the
  full screen (all monitors) as one PNG.
- `screenshot-no-display` is `503 {"detail": "no display (DISPLAY is not set)"}`.
- `screenshot-wayland` is `503 {"detail": "wayland session not supported, X11 only"}` when
  `XDG_SESSION_TYPE=wayland` or `WAYLAND_DISPLAY` is set.
- `screenshot-capture-error` is `503 {"detail": "capture failed: <ExceptionType>"}` for any capture
  failure (display gone, XError); the agent keeps serving `/health` and every other route.
- `screenshot-timeout` is `503 {"detail": "capture timed out"}` when a capture takes over 10 s (frozen X
  server); the capture runs on its own daemon thread, never on the request thread pool.
- `screenshot-busy` is `503 {"detail": "capture busy"}` at once while an earlier capture is still running;
  at most one capture runs at a time, so hung captures cannot block `/command` (estop) or agent exit.
- `screenshot-auth` needs the bearer token like every route except `/health` and the static `/dashboard` files.

## How to get to it (user POV)

- `GET /screenshot` on the agent with `Authorization: Bearer $MLC_TOKEN`.
- The agent captures the display in its own environment (`DISPLAY`, `XDG_SESSION_TYPE`); on a worker
  that is the autologin X11 session.

## Driving it with mlc-verify

Preconditions:

- `Xvfb` installed. Start one: `Xvfb :93 -screen 0 640x480x24 -nolisten tcp &`.
- Launch with that display: `env -u WAYLAND_DISPLAY DISPLAY=:93 XDG_SESSION_TYPE=x11 mlc-verify launch hunt`;
  doctor passes. `R=$(readlink /tmp/mlc-verify/current)`, port from `$R/run.json`, token `$R/token`.

- **PNG.** `curl -s -o shot.png -w '%{http_code}' -H "Authorization: Bearer $T" 127.0.0.1:$PORT/screenshot`
  prints `200`; `file shot.png` shows `PNG image data, 640 x 480`.
- **Auth.** The same `curl` without the header prints `401`.
- **Capture error.** Kill that Xvfb (by PID, not `pkill -f`); `/screenshot` returns 503
  `capture failed: XError`; `mlc-verify http /health ...` still answers and doctor passes.
- **Frozen X server.** `kill -STOP <xvfb pid>`; `/screenshot` returns 503 `capture timed out` after 10 s,
  the next one 503 `capture busy` at once, and `mlc-verify post /command '{"cmd":"estop"}' ...` still
  returns 200 with `/state` `stopped`. `kill -CONT` and `/screenshot` is 200 again.
- **No display / Wayland.** Relaunch with `env -u DISPLAY` or with `XDG_SESSION_TYPE=wayland`; `/screenshot`
  returns the matching 503 reason.

## Gotchas

- `mlc-verify http` parses JSON, so fetch the PNG and the 503/401 cases with `curl` and keep the files
  in `.verify-evidence/<run_id>/`.
- A black or blank PNG is still `200`: a blanked screen or a locked session shows up only in the
  image. The base role disables blanking and locking.
- `pkill -f "Xvfb :93"` also matches the shell running it; kill the Xvfb PID instead.
- The screenshot can show anything on the worker's screen, so it is only for token holders.
