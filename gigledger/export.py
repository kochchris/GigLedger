"""Shifts as CSV, for the CLI and the web UI."""
import csv
from typing import TextIO

from gigledger.shifts import Shift

COLUMNS = ("id", "date", "start_time", "end_time", "ends_next_day", "hours", "miles", "gross", "mpg", "gas_price",
           "gas_est", "net", "tax_set_aside", "apps_used", "notes", "tolls_parking")


def write(shifts: list[Shift], file: TextIO) -> None:
    out = csv.writer(file)
    out.writerow(COLUMNS)
    for s in shifts:
        out.writerow((s.id, s.date, s.start_time, s.end_time, "yes" if s.ends_next_day else "no", f"{s.hours:.2f}", s.miles,
                      f"{s.gross:.2f}", s.mpg, s.gas_price, f"{s.gas:.2f}", f"{s.net:.2f}", f"{s.tax:.2f}",
                      " ".join(s.apps_used), s.notes, f"{s.tolls:.2f}"))
