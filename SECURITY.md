# Security policy

## Scope and reporting

Report vulnerabilities privately using GitHub's private vulnerability reporting
if enabled, or contact the repository maintainer privately. Do not include
active pairing URLs, Android serials, screenshots of private desktops, ADB
keys, account names or local file paths in public issues. Provide a minimal
synthetic reproduction and relevant software versions. No security audit or
certification is claimed.

## Trust model

- In USB mode, the host listens on IPv4 loopback only, with one viewer. ADB reverse is
  installed only for the selected authorized USB transport. No LAN listener,
  cloud relay, telemetry collector or Wi-Fi streaming is used in USB mode.
- Each run generates a new 192-bit random pairing credential. ADB opens the
  private pairing URL; a successful pair redirects to a credential-free
  viewer URL and supplies an HttpOnly, SameSite=Strict cookie. Unpaired
  requests, mismatched hosts/origins and expired credentials are refused.
  Do not share the pairing URL, copy it to public logs or open it in another
  device. Stop the session to invalidate it. Local HTTP over the USB tunnel
  is not TLS, and does not protect against malicious software with access to
  the host, phone, ADB, browser profile, or the pairing URL.
- The binary frame protocol is unchanged. Messages are size-limited;
  control traffic is rate-limited, with a bounded video queue and only one
  active viewer. Native touch is opt-in and targets only the independent
  virtual display; it is cancelled on disconnect. It has the usual authority
  of local touch input in the current Windows desktop. Keep the trusted phone
  physically under your control.
- Audio is opt-in, from the default playback loopback only, not the microphone.
  No recordings are saved by the application.
- Elevated privileges are needed for the dedicated MttVDD adapter. Install
  the official signed driver separately, never disable signing, Secure Boot,
  or memory integrity. Build and run only trusted, reviewed source and
  dependencies from a directory other users cannot modify.
- The repository contains no personal settings, ADB keys, driver backups,
  logs or binaries from a user's installation. GUI settings live locally;
  serial, custom ADB path, audio and touch choices are not persisted.
  Device discovery and local diagnostics may still display device details;
  review any logs before sharing them.

## Limits

An authorized USB debugging host has broad Android privileges. Revoke debugging
authorization when done. This project is not an isolation boundary against
local administrators, malicious drivers, a compromised phone, or a shared
browser profile. Windows security mechanisms remain enabled. Builds produced
by the local build script are not Authenticode signed. Dependency updates
and hardware validation are required before distributing binaries.


## Experimental Internet transport

See INTERNET.md for the distinct trust model. The optional self-hosted relay
is authenticated, HTTPS/WSS only (via a reverse proxy), single-owner and
single-viewer. A one-use private link plus local PC approval are required.
The Windows host initiates an outbound connection and creates no inbound
listener. TLS terminates at the trusted relay; media is not end-to-end
encrypted against it. Never expose the relay without HTTPS, never publish
the relay secret, and never authorize unexpected viewers.
