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
- **When it pays.** A heatmap of average $/hour by weekday and hour over the last 60 days.
- **True cost.** Net and $/hour after the whole cost of the car, beside the cash figures.
- **Weekly targets and pace.** Set a normal target and a higher one for push weeks, and see how
  many hours are left to reach it.
- **Tax set-aside** of 20% after estimated gas, per shift, with a running total of what's
  still to move. It's a simple rule of thumb, not tax advice.
- **Quarter and year view** with an estimated IRS mileage deduction, tolls and parking.
- **Estimated gas** from your MPG and a gas price you set, or the EIA weekly average for your region.
- **Shifts past midnight** count as one shift, and likely typos get a warning.
- **Gas near me**: stations around a point you choose.
- **CLI, web UI and a small Mac app**, all on the same data, plus CSV export
  by year and optional nightly backups.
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
python3 -m gigledger week --last        # previous week
python3 -m gigledger tax                # quarter and year to date, for tax
python3 -m gigledger tax --moved 50     # record money moved; no amount means all of it
python3 -m gigledger tax --undo 2       # remove payment 2
python3 -m gigledger list               # recent shifts, newest first
python3 -m gigledger edit 3             # change shift 3; Enter keeps a value
python3 -m gigledger delete 3           # remove shift 3 (id from list), asks first
python3 -m gigledger export             # CSV of all shifts, into the data folder; --year 2026 for one year
```

A shift that ends past midnight is one shift: enter the times as they were, and
an end before the start means the next day, shown as (+1). It counts toward the
day and week it started.

Adding or editing warns about anything that looks like a typo: a duplicate or overlapping
shift, an unlikely $/hour, too many miles for the time, or a very long shift. It never
stops you saving. In the web form you can also enter odometer readings, and it works out
the miles.

Pace on the dashboard goes by your weekly blocks (Settings > Weekly blocks), not calendar
days. What's expected by now grows only while a block is running, never overnight. If you're
short of it, it says "Behind pace" only once today's last block is over, or if the blocks
left this week, at your average $/hour over the last four weeks, wouldn't reach the target.
A block counts as left until it ends. With no blocks set, each day before today counts as an
even seventh of the target.

"Cash" figures take off estimated gas only. "True" figures take off the whole cost of the
car instead (gas, wear, repairs, insurance) at a flat rate per mile: the IRS standard rate
for the shift's date, or your own in Settings. Changing it changes past true figures too.
The tax set-aside always uses cash.

A push week can have a last day. The target goes back to normal the day after.
Changing the switch or the date does nothing until you press Save.

"When it pays" on the Week page averages the last 60 days by weekday and hour. Only a
shift's total is entered, so its pay is spread evenly over its hours. An hour is called
the best only with 4 or more hours worked in it.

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

### Tax

The set-aside is 20% of gross after estimated gas: a rule of thumb, not tax advice. Record
what you move as dated payments, in parts if you like. The Tax page (linked from the
Week page) shows the quarter and year to date: gross, miles, hours, an estimated mileage
deduction, and estimated taxable income, which is gross - deduction - tolls and parking.
The deduction uses the IRS standard rate on each shift's date: 72.5¢ from January 1, 2026
and 76¢ from July 1. Set the 2027 rate in Settings once the IRS announces it.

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

### Backups

Settings > Backup downloads a zip of the database and settings. It can also copy one to a
folder you pick each night (from 2 AM, or when the Mac is next awake), while the web
server is running. To restore, stop GigLedger, copy `gigledger.db` and `config.json` from
the zip into the data folder, and start it again. Your EIA key is left out of backups.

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

212 tests. They use made-up data and temporary folders, and never the network.

## Stack

Python, SQLite, FastAPI, and plain HTML, CSS and JavaScript. The Mac app is Swift.
The design is in [SPEC.md](SPEC.md).

## License

[MIT](LICENSE)
