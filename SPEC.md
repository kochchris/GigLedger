# GigLedger Spec

A shift is one combined block across all apps, gas is always estimated, and the
CLI and web UI share the same data and settings.

## Goal
Answer three questions after every shift and every week:
1. What did I actually make per hour and per mile?
2. Am I on pace for my weekly target?
3. How much should I set aside for tax?

## Shift log fields
- date
- start time, end time (hours derived; an end before the start is the next day)
- miles driven
- gross earnings (base + tips + promos, one number from the app summary)
- apps used (optional tag: doordash / grubhub / uber, no math attached)
- MPG and gas price: copied from settings when logged; the gas price is EIA's weekly average when auto is on
- tolls and parking (optional; only used for estimated taxable income)
- notes (optional, e.g. "rain")

## Derived per shift
- $/hour = gross / hours
- $/mile = gross / miles
- gas (est.) = miles × (gas price ÷ MPG)
- net after gas = gross - gas (est.)
- tax set-aside = 20% × (gross - gas (est.)), never below zero

## Weekly view
- a shift belongs to the week of the day it started; weeks run Monday to Sunday
- total gross / net / hours / miles
- progress and pace against a weekly target you set, with a second, higher target for push weeks
- tax set-aside for this week, and still to move over all time (dated payments)
- best/worst shift by $/hour

## Out of scope
- Route tracking or GPS
- App API imports / scraping (manual entry only)
- A native phone app (the web UI works in a phone browser)
- Multi-user, accounts, or cloud sync

## Data
- SQLite file and settings in `~/Library/Application Support/GigLedger`, never in the project folder
- CSV export command
