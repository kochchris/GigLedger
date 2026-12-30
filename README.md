# GigLedger

A local-first earnings tracker for delivery drivers on DoorDash, Grubhub and Uber.

Log a shift in under 30 seconds and see whether it was worth it: pay per hour and per mile,
progress against your weekly target, and how much to set aside for tax. Drivers
often run several apps at once, so a shift is one combined block.

![The Week page, with made-up data](docs/screenshots/week.png)

| Charts | On a phone |
|---|---|
| ![Charts, with made-up data](docs/screenshots/charts.png) | ![The Week page on a phone, with made-up data](docs/screenshots/phone.png) |

All shifts and amounts in the screenshots are made up.

## Features

- **Real hourly and per-mile pay**, so you can see which days and times are worth driving.
- **Weekly targets and pace.** Set a normal target and a higher one for push weeks.
- **Tax set-aside** of 20% after estimated gas, per shift, with a running total of what's
  still to move. It's a simple rule of thumb, not tax advice.
- **Estimated gas** from your MPG and a gas price you set, or the EIA weekly average for your region.
- **Shifts past midnight** count as one shift.
- **Gas near me**: stations around a point you choose.
- **CLI, web UI and a small Mac app**, all on the same data, plus CSV export.
- **Private**: no accounts, no telemetry, no cloud. See [SECURITY.md](SECURITY.md).

## Try it with made-up data

Needs Python 3. The background service and Mac app are macOS only.

```
git clone https://github.com/kochchris/GigLedger.git
cd GigLedger
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m gigledger.demo      # http://127.0.0.1:8030
```

The demo keeps its data in a temporary folder and deletes it when you press Ctrl-C.

## Usage

The CLI needs only Python 3 (tested on 3.15), with nothing to install. Run from this folder:

```
python3 -m gigledger add                # log a shift, with prompts
python3 -m gigledger week               # this week, Mon-Sun
python3 -m gigledger week --tax-moved   # tick off the tax set-aside
python3 -m gigledger week --last        # previous week; add --tax-moved to tick it
python3 -m gigledger list               # recent shifts, newest first
python3 -m gigledger edit 3             # change shift 3; Enter keeps a value
python3 -m gigledger delete 3           # remove shift 3 (id from list), asks first
python3 -m gigledger export             # CSV of all shifts, into the data folder
```

A shift that ends past midnight is one shift: enter the times as they were, and
an end before the start means the next day, shown as (+1). It counts toward the
day and week it started.

Pace on the dashboard spreads the weekly target evenly over seven days. Today
isn't over, so you're behind only if you haven't covered the days before it.

## Your data

Shifts are in `gigledger.db` and settings in `config.json`, both in
`~/Library/Application Support/GigLedger`. That's outside the project folder, so they
can't be committed by accident. An empty database is created the first time you
use it. Set `GIGLEDGER_HOME` to use another folder.

You can change everything on the Settings page. To start from a file instead, copy
`config.example.json` there as `config.json`.

Gas is always estimated: miles x (gas price / MPG). Each shift keeps the price
and MPG from when it was logged, so changing them never alters past tax.

An older database is upgraded the first time newer code opens it, after a copy is
saved in the `backups` folder beside it. To go back to older code, stop the service,
restore the matching copy and check out that commit.

### Auto gas price

Settings > Auto gas price uses EIA's weekly average for regular in the region you
choose, instead of the manual price. It needs a free key from
https://www.eia.gov/opendata/register.php, kept in `config.json` in the data folder.
The web server refreshes the price once a day (hourly after a failure); the CLI uses
whatever it last saved. If EIA can't be reached, the last price stays in use and
Settings says it's stale. With no price at all, the manual one is used.

### Gas near me

The button on the Week page lists stations within 5 miles of the home point you set in
Settings, from OpenStreetMap, refreshed daily. There's no home point until you set one.
OpenStreetMap has no prices, so each station links to Google Maps and GasBuddy. Log
what you paid and it's shown next time; it's never used in shift math.

## Web UI

The same data and settings as the CLI, in a browser. With the `.venv` from above:

```
.venv/bin/python -m gigledger.web           # http://127.0.0.1:8020
```

To keep it running in the background, starting at every login (macOS):

```
.venv/bin/python -m gigledger.service install    # also: status, uninstall
.venv/bin/python -m gigledger.service restart    # after updating the code
```

### On your phone

With [Tailscale](https://tailscale.com) on both your Mac and phone:

```
.venv/bin/python -m gigledger.phone         # once: let your phone in
.venv/bin/python -m gigledger.phone --off   # stop sharing with the phone
```

It prints the address to open. Without the background service, restart the web UI after
turning phone access on or off. If the phone shows a white page, GigLedger isn't
running on the Mac.

The server listens on 127.0.0.1 only, so other devices on your Wi-Fi can't reach it.
Requests through Tailscale must carry your private address and your login. Never turn
on Tailscale Funnel.

### Mac app

```
sh desktop/build.sh     # puts GigLedger.app in ~/Applications
```

A window onto the same pages. It starts the server if needed and shows under its
title whether the phone can get in. With the background service installed,
quitting the app leaves the server running; without it, quitting stops it. It needs
the `.venv` above and Apple's command line tools. Build it again if you move this folder.

## Tests

```
.venv/bin/python -m unittest
```

147 tests. They use made-up data and temporary folders, and never the network.

## Stack

Python, SQLite, FastAPI, and plain HTML, CSS and JavaScript. The Mac app is Swift.
The design is in [SPEC.md](SPEC.md).

## License

[MIT](LICENSE)
