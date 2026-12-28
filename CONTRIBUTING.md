# Contributing

Use a clean clone and a local virtual environment. Follow README.md and
TESTING.md. Run `python -m unittest discover -s tests -v` and
`node tests/test_browser_client.js` before proposing changes.

For display, capture, audio or input changes, also run the opt-in physical
Windows/Android tests. Never test new touch code against an unrelated desktop.
Keep the 9-byte little-endian video/audio header compatible with upstream.
Do not include personal device serials, pairing URLs, screenshots, logs,
ADB keys, virtual display backups or installed drivers in commits.
Preserve the original MIT notice and third-party attribution.

See SECURITY.md for vulnerability reports; avoid posting exploitable details
or private information publicly.
