# Internet mode — experimental, single-owner relay

The original USB mode is unchanged and remains the default. Internet mode is
a separate opt-in transport for the **same independent IDD monitor**, H.264,
optional WASAPI/Opus audio and optional native touch. It needs no Android app
and no USB cable. Host and viewer may use different networks.

## Security and limitations

The PC establishes an **outbound TLS WebSocket** to a self-hosted HTTPS relay;
no incoming port, ADB, local HTTP server or remote Windows startup is needed.
The relay has no Windows device API. One host and one viewer per relay are
supported. The operator of the relay must be trusted: TLS protects each
network hop, but the relay can read video, audio and touch messages. This
is **not end-to-end encryption** or a public multi-tenant service.

- Register the PC using a randomly generated 256-bit relay secret (never
  put it in GitHub, CLI arguments, logs or URLs).
- A new private, one-use 256-bit viewer token is generated for each session.
  It is put in a URL fragment (not sent in normal HTTP requests/logs); the
  join page exchanges it in a HTTPS POST for a path-scoped Secure, HttpOnly,
  SameSite=Strict cookie. The fragment is cleared once read.
- Pairing expires after five minutes. After pairing the PC must explicitly
  approve that viewer within 30 seconds. Until approval there is no stream
  queue, no audio/video transmission and no accepted touch.
- One authorized viewer. Disconnect or relay loss ends the Windows session
  and triggers the existing monitor/input/audio cleanup. A new connection
  requires a new locally started session, fresh link and new approval.
- Exact Host and Origin checks, bounded WebSocket messages, rate limits,
  heartbeat, backpressure timeouts; sessions have a maximum eight-hour
  lifetime. No recordings or permanent user/session data are stored.
- USB remains loopback-only. Do not bind this relay directly to the public
  network or disable TLS/certificate checks. No automatic NAT forwarding,
  no UPnP, no access to the PC's primary monitor or microphone.
- A compromised relay/PC/browser is outside this trust boundary; never use
  an untrusted shared relay. Do not expose the root control secret to viewers.

## 1. Deploy on your own Ubuntu VPS or public-facing Linux server

Prerequisites: a Linux server with sudo, Python 3.11+ and a public DNS name
pointing to the server (replace `display.example.org` everywhere). Permit
TCP 80/443 in the server firewall/cloud security group, retaining your
existing SSH access. The relay itself listens only on 127.0.0.1:8765. Do not
open 8765 or ADB ports. You may use a subdomain of an existing domain.
No paid provider or domain is automatically provisioned by this repository.

Run on the server (not on the Windows PC):

```bash
sudo apt update
sudo apt install python3 python3-venv git nginx certbot
sudo useradd --system --no-create-home --shell /usr/sbin/nologin usbdisplay
sudo git clone -b feature/internet-mode https://github.com/adalys2007/USB-Display-Windows.git /opt/usb-display-relay
cd /opt/usb-display-relay
sudo python3 -m venv .venv
sudo .venv/bin/python -m pip install --only-binary=:all: -r requirements-relay.txt
sudo install -d -m 0700 /etc/usb-display-relay
sudo .venv/bin/python internet_relay.py --generate-secret
```

Keep the generated secret privately. Use `sudoedit /etc/usb-display-relay/relay.env`
to create the following two lines, replacing **both** placeholders:

```ini
USB_DISPLAY_RELAY_ORIGIN=https://display.example.org
USB_DISPLAY_RELAY_SECRET=PASTE_GENERATED_43_CHARACTER_SECRET
```

```bash
sudo chmod 600 /etc/usb-display-relay/relay.env
sudo install -m 644 deploy/usb-display-relay.service /etc/systemd/system/usb-display-relay.service
sudo systemctl daemon-reload
sudo systemctl enable --now usb-display-relay
sudo systemctl status usb-display-relay
curl -fsS -H 'Host: display.example.org' http://127.0.0.1:8765/
```

The service runs unprivileged and serves files from a root-owned source tree.
Keep that tree non-writable by the service identity. If updating the code,
restart the service after reviewing changes; active sessions will end.

## 2. Nginx and HTTPS

Make sure the DNS A record (and AAAA if present) reaches this server. Review
the supplied templates; adapt only this virtual host, not other hosted sites.
Enable the bootstrap configuration first (replace every placeholder domain):

```bash
sudo mkdir -p /var/www/usb-display-acme
sudo cp deploy/nginx-bootstrap.conf.example /etc/nginx/sites-available/usb-display
sudoedit /etc/nginx/sites-available/usb-display
sudo ln -s /etc/nginx/sites-available/usb-display /etc/nginx/sites-enabled/usb-display
sudo nginx -t && sudo systemctl reload nginx
sudo certbot certonly --webroot -w /var/www/usb-display-acme -d display.example.org
```

After Certbot successfully creates a valid certificate, replace the bootstrap
config with the TLS template (again edit the domain in all locations):

```bash
sudo cp deploy/nginx.conf.example /etc/nginx/sites-available/usb-display
sudoedit /etc/nginx/sites-available/usb-display
sudo nginx -t && sudo systemctl reload nginx
curl -fsS https://display.example.org/
sudo certbot renew --dry-run
```

Arrange a Certbot deploy hook to reload Nginx after successful renewal, for
example a root-owned executable hook in
`/etc/letsencrypt/renewal-hooks/deploy/` containing
`#!/bin/sh` and `systemctl reload nginx`. Keep cert renewal and OS/package
security updates maintained. If a DNS, firewall or certificate check fails,
fix it; do not disable TLS verification.

## 3. Run from Windows 11

Install the branch source, dependencies, and the signed dedicated MttVDD
adapter as documented in README.md and drivers/README.md. If your driver
already works, don't reinstall it. For Internet-only use, ADB is not needed
(`install.ps1 -SkipAdbDownload`), although the universal executable build
still bundles ADB for USB mode.

**GUI** (run `launch_gui.ps1`): choose a resolution, initially 720p at 30
or 60 FPS with a modest bitrate. Activate touch/audio only if desired. Click
**Internet…**, enter the relay HTTPS URL and secret (masked), and confirm
local launch. Once ready, click **Copier URL**. Open the private link on the
trusted Android phone, tap Connect, then click **Autoriser le téléphone**
on the Windows PC within 30 seconds. Stop ends the connection and removes
the virtual display. A private pairing link is not a public share link.

**CLI** (administrator PowerShell, interactive):

```powershell
.\run.ps1 --internet-relay https://display.example.org --resolution 1280x720 --fps 60 --bitrate 3000 --encoder auto --touch
```

Enter the secret at the hidden prompt. Alternatively set
`USB_DISPLAY_RELAY_SECRET` in the process environment using a trusted secret
manager; do not put it on the command line. Copy the private printed URL to
your trusted phone; it is valid for five minutes. After it connects, press
Y locally to authorize, or N to deny. Ctrl+C stops. Do not share the terminal
output containing the private link. Audio is opt-in (`--audio`). No ADB
authorization or debugging is required for Internet mode.

The GUI uses the same code and deliberately does not persist the relay URL
or secret, audio or touch settings. For USB mode, use the usual Démarrer
button or the CLI without `--internet-relay`.

## 4. Verification

- On the VPS, `curl https://display.example.org/` returns a relay status
  message. Plain HTTP redirects to HTTPS.
- On Windows, start the Internet session and verify Settings → System →
  Display shows a new independent extended monitor.
- Disconnect the USB cable. Use the Android phone over mobile data or a
  different Wi-Fi network. The pair link requires an explicit local approval;
  nothing should be visible before approval.
- Drag Notepad to the virtual display; verify video, then test optional
  touch and audio. Never use confidential content during initial tests.
- Stop the app, close the phone tab, or disconnect the network. Verify that
  the virtual display disappears, touch is released and old links cannot
  reconnect. See the driver recovery docs if the process is forcibly killed.
- Try a wrong secret, second host, unknown link, second viewer or expired
  link. They must be refused.
- Test 30/60 FPS first, then compare higher rates. Existing capture encoding
  and packet format are retained; Internet latency and throughput depend on
  RTT, server path, network congestion and phone hardware.

## 5. Current development status

The 48 Python regression tests and browser JavaScript checks passed in
the development workspace. The Internet suite runs real local WebSockets
through the relay, including a temporary HTTPS/WSS certificate test that
rejects an untrusted certificate and accepts a locally trusted test CA. It tests
authorization, pairing, local approval, video/audio/control packet forwarding,
and disconnect cleanup. The Linux development environment does not include a
Windows/Android device or a deployed public VPS. Physical WAN tests and a
new frozen EXE build remain required before merging to main.

For the next phase, WebRTC with a trusted signaling service and ICE/STUN/TURN
can improve behavior under network loss and provide encrypted media between
endpoints; Wi-Fi LAN mode and adaptive bitrate are also planned. This version
does not claim WebRTC, adaptive bitrate or a validated 90 FPS over the Internet.
