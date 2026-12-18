#!/usr/bin/env python3
"""Inject a screener JSON result into template.html -> index.html.
Usage: python build_site.py dividend_screen_YYYY-MM-DD.json [out_dir]"""
import glob
import json
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
src = sorted(glob.glob(sys.argv[1]))[-1]
out_dir = sys.argv[2] if len(sys.argv) > 2 else here
data = json.load(open(src, encoding="utf-8"))
edit = os.environ.get("WATCHLIST_EDIT_URL", "").strip()
_fn = os.path.join(here, "..", "watchlist_url.txt")
if not edit and os.environ.get("GITHUB_ACTIONS") and os.path.exists(_fn):
    edit = open(_fn, encoding="utf-8").read().strip()
if edit.startswith("https://"):
    data["sheet_url"] = edit
    data["hosted"] = "github"
blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
tpl = open(os.path.join(here, "template.html"), encoding="utf-8").read()
os.makedirs(out_dir, exist_ok=True)
with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as fh:
    fh.write(tpl.replace("/*DATA*/", blob))
print(os.path.join(out_dir, "index.html"))
