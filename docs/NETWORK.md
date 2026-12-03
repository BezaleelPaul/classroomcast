# Network and hotspot setup

ClassroomCast only needs a private LAN. It does not use DNS, internet, mobile
data, STUN, TURN, multicast or IGMP. Every viewer receives a normal unicast
TCP/UDP stream, which is what cheap TVs and phones handle best.

## Recommended topology

```
                 ┌──────────────────────────────┐
                 │ private Wi-Fi hotspot/router │
                 └───┬──────────┬──────────┬────┘
                     │          │          │
             teacher laptop   classroom   TV 1 / TV 2
             (browser)        laptop      (viewer)
                              + OPPO phone (camera)
```

The classroom laptop should be on the same Layer-2 network as the TVs and the
phone. It may be the hotspot itself, but a phone hotspot or a small router is
usually more reliable.

### Option A — phone hotspot (simplest, still offline)

1. On the OPPO phone: **Settings → Connection & sharing → Personal hotspot**.
2. Turn **mobile data off** first. The hotspot still runs; phones/TVs simply have
   no internet, which is the goal.
3. Prefer **2.4 GHz** if the TVs are older or far away; use 5 GHz only if every
   TV and the classroom laptop supports it and the room is small.
4. Disable **client isolation / AP isolation** if the hotspot exposes the option.
   With isolation on, TVs cannot reach the laptop and nothing will play.
5. Connect the classroom laptop, the teacher laptop and every TV to that SSID.

Android hotspots commonly use `192.168.43.0/24`; the exact subnet does not
matter. ClassroomCast adds the current LAN subnet to its allow-list and
regenerates the MediaMTX config when the address changes.

### Option B — laptop hotspot

If the Wi-Fi adapter supports AP mode:

```bash
nmcli device wifi hotspot ifname wlp2s0 ssid ClassroomCast password 'choose-a-password'
nmcli connection show --active
```

Do **not** enable connection sharing/Internet forwarding; it is unnecessary and
can leak traffic. Check `iw list | grep -A3 "Supported interface modes"` for
`AP`. Many Intel cards support it, but verify on the actual laptop.

### Option C — travel router without internet

Any router with the WAN port unplugged works. Disable "AP isolation", give the
LAN a private range, and connect all devices. This is often the most stable
choice for two TVs and a phone in a large room.

## Addressing

| Device | Address |
|---|---|
| classroom laptop | DHCP, e.g. `192.168.1.7` or `192.168.43.1` |
| teacher laptop | DHCP |
| phone | DHCP |
| TVs | DHCP |

The launcher prints the actual IP. `classroomcast.local` is published over Avahi
when the mDNS unit is installed; if a TV cannot resolve it, use the IP.

Static addresses are optional. If the hotspot changes subnet between lessons,
the controller notices within 10 s, re-issues the certificate with the new IP and
restarts MediaMTX. TVs must be pointed at the new IP in that case.

## Bandwidth budget

Each TV pulls its own unicast stream, so plan roughly:

```
total Wi-Fi load ≈ (number of TVs) × programme bitrate + phone upload + overhead
```

| Scenario | Programme | 2 TVs | 3 TVs | Notes |
|---|---:|---:|---:|---|
| Low / weak signal | 1.2–1.5 Mbps | ~3 Mbps | ~4.5 Mbps | best range, 540p |
| Balanced (default) | 2–3.5 Mbps | ~4–7 Mbps | ~6–10 Mbps | 720p, recommended |
| High | 4–6 Mbps | ~8–12 Mbps | ~12–18 Mbps | 1080p, needs clean 5 GHz |

Add ~1 Mbps for the phone's camera upload and a little for signalling. A phone
hotspot or cheap router usually sustains 20–40 Mbps of real UDP/TCP throughput,
so two TVs at Balanced are comfortable; three at High may not be.

HLS viewers buffer ~2–3 seconds and tolerate short loss better than WebRTC, but
they still need sustained throughput. WebRTC reacts faster to loss; its decoder
will reduce quality or freeze if the link collapses.

Practical rules:

- Keep the classroom laptop wired to the router if possible (Ethernet removes
  one Wi-Fi hop).
- Put the hotspot/router high and central; avoid a metal cabinet or the floor.
- Start at Balanced, not High. Downshift is automatic only when viewers report
  heartbeats; verify in the dashboard.
- Turn off TV "eco"/"auto power off" modes that suspend the browser.

## Client isolation is the most common failure

If every device has an IP but the TV cannot load `http://<laptop>:8090/tv` and
the phone cannot publish, suspect AP/client isolation. On a phone hotspot look
for "AP isolation"; on a router look for "Wireless isolation", "Client
isolation", "Guest network" or "Privacy separator". A "guest" SSID usually
isolates clients even when normal isolation is off.

Quick test from the classroom laptop, using the TV's IP shown in the TV network
settings:

```bash
ping -c 3 <tv-ip>
curl -sS -o /dev/null -w '%{http_code}\n' http://<tv-ip>:8000/   # only if the TV has a web UI
```

The included doctor also pings a target:

```bash
./scripts/network-check.sh 192.168.43.22
```

## Firewall

The installer can add rules limited to private ranges:

```bash
sudo ./scripts/install.sh --firewall
# or
sudo ./scripts/firewall.sh
```

It opens 8090/tcp, 8443/tcp, 8554/tcp, 1935/tcp, 8888/tcp, 8890/tcp and
8189/udp **only from RFC1918 sources**. The MediaMTX API (9997) and WebRTC
signalling (8889) stay bound to localhost and are never opened.

If you use another firewall, allow the same ports between LAN clients. Do not
expose the laptop to a public network.

## Verifying offline operation

With the class running:

```bash
# Should fail (no internet) while the class still plays:
curl -m 3 https://example.com || echo "no internet (expected)"

# Should succeed locally:
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8090/healthz
curl -sS http://127.0.0.1:9997/v3/paths/list | head -c 200
```

If the laptop does have internet, ClassroomCast still uses only the LAN; the
doctor reports it as informational, not an error.

## mDNS

Avahi publishes `classroomcast.local` via `scripts/mdns-publish.sh` and the
optional `classroomcast-mdns.service`. It follows DHCP changes on restart. Some
TV browsers do not implement mDNS; always keep the IP URL as the fallback. mDNS
is convenience only — the media path never depends on it.

## Multiple TVs

There is no per-TV pairing and no limit in the software. Each TV simply opens the
same URL. Capacity is a radio/CPU question:

- MediaMTX fans out without transcoding; CPU cost grows modestly with readers.
- Every additional HLS viewer creates its own HLS session and segment requests.
- If TVs stutter only when several are connected, lower the profile before
  blaming the server.
