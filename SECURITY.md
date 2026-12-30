# Privacy and security

GigLedger is local-first. Your shifts and settings stay on your Mac, in
`~/Library/Application Support/GigLedger`. There are no accounts, no telemetry
and no GigLedger server.

## What can leave your Mac

Only these, and only if you use them:

- **Auto gas price** (off by default) sends your EIA key and chosen region to
  api.eia.gov.
- **Gas near me** sends the home point you set in Settings to OpenStreetMap's
  Overpass service. With no home point set, nothing is sent.
- **Station links** open Google Maps or GasBuddy in your browser.
- **Nightly backups** (off by default) go to a folder you pick. If that folder syncs to a
  cloud service, so do your shifts. Your EIA key is never in a backup.
- **Phone access** (off by default) goes through your own Tailscale network.

## How it's protected

- The server listens on 127.0.0.1 only. Requests through Tailscale must carry
  your private address and your login (`gigledger/access.py`).
- Don't turn on Tailscale Funnel for it: that would put it on the public internet.
- The database and your EIA key aren't encrypted, so anyone who can use your Mac
  account can read them. FileVault protects them when the Mac is off.

## Reporting a problem

Open an issue, and leave out your shifts, keys and addresses. If the details
would help an attacker, say only that you've found a security problem and ask for
a private way to send them.
