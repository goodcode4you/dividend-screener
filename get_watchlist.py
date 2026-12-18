#!/usr/bin/env python3
"""Print the watchlist tickers, one per line.
Source: Google Sheet CSV (env WATCHLIST_CSV_URL, first column = tickers) or watchlist.txt as fallback."""
import csv
import io
import os
import re
import sys

import requests

VALID = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,14}$")


def from_text(text):
    out = []
    for line in text.splitlines():
        line = line.split("#")[0]
        out += [t.strip().upper() for t in re.split(r"[,;\s]+", line) if t.strip()]
    return out


def main():
    url = os.environ.get("WATCHLIST_CSV_URL", "").strip()
    edit = os.environ.get("WATCHLIST_EDIT_URL", "").strip()
    fn = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watchlist_url.txt")
    if not edit and os.path.exists(fn):
        edit = open(fn, encoding="utf-8").read().strip()
    m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", edit)
    if not url and m:  # a sheet shared as "anyone with the link" can be read as CSV
        gid = re.search(r"[#&?]gid=(\d+)", edit)
        url = f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv" + (f"&gid={gid.group(1)}" if gid else "")
    tickers = []
    if url:
        try:
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            for row in csv.reader(io.StringIO(r.content.decode("utf-8-sig"))):
                if row:
                    tickers += from_text(row[0])
            print(f"watchlist from Google Sheet: {len(tickers)} entries", file=sys.stderr)
        except Exception as e:
            print(f"WARNING: Google Sheet not readable ({e}); using watchlist.txt", file=sys.stderr)
            tickers = []
    if not tickers:
        here = os.path.dirname(os.path.abspath(__file__))
        tickers = from_text(open(os.path.join(here, "watchlist.txt"), encoding="utf-8").read())
    seen = []
    for t in tickers:
        if VALID.match(t) and t not in seen and t not in ("TICKER", "TICKERS", "SYMBOL"):
            seen.append(t)
    print("\n".join(seen[:150]))


if __name__ == "__main__":
    main()
