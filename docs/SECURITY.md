# Security

ClassroomCast is a classroom tool, not a hardened broadcast platform. Its job is
to keep the stream on the classroom LAN and stop casual access. It assumes the
laptop and the Wi-Fi are physically controlled by the school.

## What is protected

| Control | Implementation |
|---|---|
| Teacher/dashboard access | Admin PIN → HMAC-signed HttpOnly cookie (`cc_admin`), 12 h TTL |
| TV viewer access | Separate viewer PIN → scoped HttpOnly cookie (`cc_viewer`), cannot control |
| Brute force | 6 failures per 5 min per IP and scope → 5 min lockout |
| Rotation | Rotating either PIN immediately revokes tokens issued under it |
| Transport for control | HTTPS with a local CA; HSTS not set (TVs use HTTP) |
| LAN restriction | RFC1918 + current LAN subnet allow-list, applied to every route |
| Phone publish | MediaMTX internal auth, `camera` user restricted to `camera` path |
| MediaMTX API | bound to `127.0.0.1:9997` |
| WebRTC signalling | bound to `127.0.0.1:8889`, proxied by FastAPI |
| Secrets at rest | PINs/secret/camera password mode 0600, `var/` mode 0700 |
| Media retention | no recording, no playback, HLS segments are transient |
| Browser hardening | CSP, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` |

The PINs are pairing codes. They are stored in plain text because the teacher
must be able to read them; anyone with shell access to the laptop can read them,
and anyone with the admin PIN can control the class. The viewer PIN is
deliberately separate so a student who learns the TV PIN still cannot open the
dashboard.

## Setup

```bash
# generated automatically, shown by the launcher and dashboard:
cat var/pin.txt          # admin PIN
cat var/viewer_pin.txt   # TV PIN (only used when viewer PIN is enabled)
python3 -m app.cli rotate-pin          # admin PIN
python3 -m app.cli rotate-viewer-pin   # viewer PIN (or use the dashboard)

# CA fingerprint and certificate details
openssl x509 -in var/certs/ca.crt -noout -fingerprint -sha256 -subject
```

Installing the CA on the teacher laptop (once):

- **Windows**: double-click `ca.crt` → Install Certificate → Local Machine →
  Place all certificates in **Trusted Root Certification Authorities**.
- **macOS**: double-click → Keychain Access → System → trust **Always Trust**.
- Chrome/Edge/Firefox on Linux: import into the OS trust store
  (`/usr/local/share/ca-certificates/` + `update-ca-certificates`) or the
  browser's own authorities list.

Without the CA, the browser still works after clicking through the warning, but
screen capture is allowed because the page is HTTPS either way. The CA only
removes the warning.

If the LAN IP changes, the controller re-issues the server certificate with the
new IP after ~10 s. Devices that pinned the old certificate must trust the CA
(not the leaf) to avoid warnings. **Regenerate certificates** in the dashboard
creates a new CA; every teacher device must then re-trust it.

## What is not protected

- **The HLS URL is public to the LAN** when `viewer_requires_pin` is off, and
  even with it on the underlying MediaMTX HLS endpoint on port 8888 accepts LAN
  readers. Treat the video as visible to anyone on the classroom Wi-Fi. The
  viewer PIN prevents the TV page from starting playback without the PIN; it is
  not DRM and does not encrypt segments.
- **The TV page is plain HTTP** by design, for old TV browsers. Anyone on the LAN
  can watch the page source and traffic. Do not use this over an untrusted
  network.
- **No per-viewer identity.** Heartbeats are self-reported and can be spoofed on
  the LAN; they are for diagnostics, not billing or attendance.
- **No protection against a compromised laptop.** Malware, a keylogger or a
  local user can read the PIN, certificates, camera password and media.
- **No internet-facing hardening.** Do not port-forward 8090/8443/8554/8888 to
  the internet. The allow-list is not a substitute for a firewall.
- **The PIN is 6 digits.** It is fine for a classroom pairing code; it is not a
  strong password against an attacker already on the LAN who can try many
  guesses. The rate limiter slows this down but is in-memory and resets when the
  controller restarts.

## Recommended practices

1. Use a private hotspot/router with client isolation **off** but no internet.
2. Turn on **Require PIN for TV viewers** if students should not be able to open
   the stream from their own phones. Remember the HLS limitation above.
3. Rotate the PIN between classes if the previous class saw it.
4. Use `./scripts/firewall.sh` so only private ranges reach the service ports.
5. Keep the laptop OS updated; do not install unrelated browser extensions on
   the teacher profile.
6. Do not reuse the camera password elsewhere; rotate it by deleting
   `var/camera_password.txt` and restarting the controller.
7. After a class, press **Stop class**; the compositor and bridge exit, and the
   stream paths close.

## Reporting a concern

This is a local project without a security team. If you find a vulnerability,
open an issue with reproduction steps and avoid posting real classroom footage
or PINs. Rotate the PIN and CA if either may have leaked.
