"""Try GigLedger with made-up shifts, without touching your own data.

    .venv/bin/python -m gigledger.demo

It runs on its own port with a temporary data folder, which is deleted when you
stop it. Every shift, amount and price is invented.
"""
import argparse
import tempfile
import threading
import webbrowser
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from gigledger import config, db
from gigledger.paths import config_file, data_dir
from gigledger.shifts import Shift, week_bounds
from gigledger.tax import Payment, owed

PORT = 8030  # beside the real one; macOS keeps 8021 for itself
# (weekday, start, end, miles, gross, apps); Monday is 0. The last one runs past midnight.
WEEK = (
    (0, "10:00", "13:00", "22", "66.66", ("doordash",)),
    (1, "17:00", "21:00", "36", "99.99", ("doordash", "uber")),
    (2, "11:00", "14:00", "30", "44.44", ("grubhub",)),
    (3, "15:30", "19:30", "40", "88.88", ("uber",)),
    (5, "21:00", "01:00", "48", "123.45", ("doordash", "grubhub", "uber")),
)
WEEKS = 8


def seed(root: Path, today: date) -> int:
    """Fill an empty data folder with fake shifts up to today. Returns how many."""
    config.save(config_file(root), config.Config())
    monday = week_bounds(today)[0]
    with closing(db.connect(data_dir(root) / "gigledger.db")) as conn:
        if db.recent_shifts(conn, 1):
            raise ValueError("there are already shifts here")
        for back in range(WEEKS - 1, -1, -1):
            week = monday - timedelta(weeks=back)
            for n, (weekday, start, end, miles, gross, apps) in enumerate(WEEK):
                day = week + timedelta(days=weekday)
                if day > today or (back + n) % 4 == 3:  # leave gaps, so weeks differ
                    continue
                db.add_shift(conn, Shift(day, start, end, Decimal(miles), Decimal(gross) + back, config.Config.mpg,
                                         config.Config.gas_price, apps, "demo"))
            if back > 1:
                sunday = week + timedelta(days=6)
                db.add_tax_payment(conn, Payment(sunday, owed(db.shifts_between(conn, week, sunday)), "demo"))
        return len(db.shifts_between(conn, date.min, date.max))


def main(argv: list[str] | None = None) -> None:
    import uvicorn

    from gigledger.web import create_app

    parser = argparse.ArgumentParser(prog="python -m gigledger.demo", description="Try GigLedger with made-up shifts.")
    parser.add_argument("--no-browser", action="store_true", help="don't open it in your browser")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="gigledger-demo-") as tmp:
        root, url = Path(tmp), f"http://127.0.0.1:{PORT}/"
        print(f"{seed(root, date.today())} made-up shifts: {url}\nPress Ctrl-C to stop. Nothing is kept.", flush=True)
        if not args.no_browser:
            timer = threading.Timer(1.5, webbrowser.open, args=[url])
            timer.daemon = True
            timer.start()
        uvicorn.run(create_app(root), host="127.0.0.1", port=PORT, log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    main()
