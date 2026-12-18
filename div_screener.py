#!/usr/bin/env python3
"""
Dividend Growth Screener - implements "DIVIDEND GROWTH SCREENING FILTERS v4" (17 Dec 2026).

Data sources
  * US-listed companies (and foreign issuers filing on EDGAR): financial statements from SEC EDGAR
    XBRL company facts (data.sec.gov)                                  -> tag [EDGAR]  (Level 1)
  * Everything else: Yahoo Finance via yfinance                        -> tag [Web]    (Level 4, UNVERIFIED)
  * Prices, market cap, dividend payment history, splits, FX: Yahoo Finance, with date (rule R6)

Usage
  python div_screener.py AAPL JNJ PEP KO ULVR.L NESN.SW
  python div_screener.py -f tickers.txt --momentum
  Set your own SEC User-Agent (recommended by the SEC):  --ua "Your Name your@mail.com"

Requires: Python 3.9+,  pip install yfinance requests pandas
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import statistics
import sys
import time
from dataclasses import dataclass, field

import requests

try:
    import yfinance as yf
except ImportError:  # pragma: no cover
    sys.exit("yfinance missing: pip install yfinance requests pandas")

TODAY = dt.date.today()
CACHE_DIR = os.path.join(os.path.expanduser("~"), ".div_screener_cache")
SEC_UA = os.environ.get("SEC_USER_AGENT", "DividendScreener/1.0 research admin@example.com")

# ---------------------------------------------------------------- rules (sections 1-3)
A_YIELD, A_RAISES, A_CAGR = 0.02, 5, 0.03
B_YIELD_MIN, B_RAISES, B_CAGR, B_LAST, B_YOC, B_PAYOUT, B_FCFPS = 0.01, 10, 0.07, 0.05, 0.02, 0.60, 0.05
C_PAYOUT_A, C_PAYOUT_A_IDEAL, C_EVFCF, C_OCFDEBT = 1.00, 0.75, 34.0, 0.10
TOKEN_RAISE = 0.02
NEAR = 0.10  # D4 borderline band

# ---------------------------------------------------------------- section 5: WHT table for a Swiss resident
# country: (rating, WHT at source, treaty/credit rate or None)
WHT = {
    "Switzerland": ("A", 0.35, 0.35), "United Kingdom": ("A", 0.0, 0.0), "Singapore": ("A", 0.0, 0.0),
    "Hong Kong": ("A", 0.0, 0.0), "United Arab Emirates": ("A", 0.0, 0.0),
    "United States": ("B", 0.30, 0.15), "Canada": ("B", 0.25, 0.15), "Netherlands": ("B", 0.15, 0.15),
    "Luxembourg": ("B", 0.15, 0.15), "Ireland": ("B", 0.25, 0.15), "France": ("B", 0.128, 0.15),
    "Australia": ("B", 0.30, 0.15), "China": ("B", 0.10, 0.10), "Mexico": ("B", 0.10, 0.15),
    "Japan": ("C", 0.153, 0.10), "Germany": ("C", 0.264, 0.15), "Italy": ("C", 0.26, 0.15),
    "Spain": ("C", 0.19, 0.15), "Belgium": ("C", 0.30, 0.15), "Austria": ("C", 0.275, 0.15),
    "Sweden": ("C", 0.30, 0.15), "Denmark": ("C", 0.27, 0.15), "Norway": ("C", 0.25, 0.15),
    "Finland": ("C", 0.35, 0.10), "Portugal": ("C", 0.25, 0.15), "South Korea": ("C", 0.22, 0.15),
    "Israel": ("C", 0.25, 0.15), "South Africa": ("C", 0.20, 0.15), "India": ("C", 0.20, 0.15),
    "Taiwan": ("D", 0.21, None), "Brazil": ("D", 0.10, None),
}
COUNTRY_ALIAS = {"USA": "United States", "US": "United States", "UK": "United Kingdom",
                 "Korea": "South Korea", "Republic of Korea": "South Korea", "Hong Kong SAR": "Hong Kong"}
SUFFIX_COUNTRY = {"SW": "Switzerland", "L": "United Kingdom", "SI": "Singapore", "HK": "Hong Kong",
                  "TO": "Canada", "AS": "Netherlands", "PA": "France", "DE": "Germany", "F": "Germany",
                  "MI": "Italy", "MC": "Spain", "BR": "Belgium", "VI": "Austria", "ST": "Sweden",
                  "CO": "Denmark", "OL": "Norway", "HE": "Finland", "LS": "Portugal", "KS": "South Korea",
                  "TA": "Israel", "JO": "South Africa", "NS": "India", "BO": "India", "TW": "Taiwan",
                  "SA": "Brazil", "T": "Japan", "AX": "Australia", "MX": "Mexico", "IR": "Ireland"}

# ---------------------------------------------------------------- home listing -> US ADR that files on EDGAR
# Financial statements come from the ADR's 20-F/40-F/10-K (Level 1); price and dividends stay on the home listing.
ADR_MAP = {
    "NOVN.SW": "NVS", "UBSG.SW": "UBS", "ALC.SW": "ALC", "LOGN.SW": "LOGI", "CFR.SW": None,
    "ULVR.L": "UL", "AZN.L": "AZN", "GSK.L": "GSK", "DGE.L": "DEO", "SHEL.L": "SHEL", "BP.L": "BP",
    "HSBA.L": "HSBC", "RIO.L": "RIO", "BATS.L": "BTI", "NG.L": "NGG", "REL.L": "RELX", "LSEG.L": None,
    "BARC.L": "BCS", "LLOY.L": "LYG", "NWG.L": "NWG", "VOD.L": "VOD", "IHG.L": "IHG", "SN.L": "SNN",
    "SAP.DE": "SAP", "DTE.DE": None, "NOVO-B.CO": "NVO", "ASML.AS": "ASML", "PHIA.AS": "PHG",
    "INGA.AS": "ING", "UNA.AS": "UL", "TTE.PA": "TTE", "SAN.PA": "SNY", "SAN.MC": "SAN", "BBVA.MC": "BBVA",
    "TEF.MC": "TEF", "ENI.MI": "E", "STLAM.MI": "STLA", "ERIC-B.ST": "ERIC", "NOKIA.HE": "NOK",
    "EQNR.OL": "EQNR", "7203.T": "TM", "6758.T": "SONY", "8306.T": "MUFG", "8316.T": "SMFG", "7267.T": "HMC",
    "6501.T": None, "BHP.AX": "BHP", "2330.TW": "TSM", "INFY.NS": "INFY", "HDFCBANK.NS": "HDB",
    "ICICIBANK.NS": "IBN", "ENB.TO": "ENB", "RY.TO": "RY", "TD.TO": "TD", "BNS.TO": "BNS", "BMO.TO": "BMO",
    "CM.TO": "CM", "CNR.TO": "CNI", "CP.TO": "CP", "TRP.TO": "TRP", "SU.TO": "SU", "CNQ.TO": "CNQ",
    "MFC.TO": "MFC", "SLF.TO": "SLF", "BCE.TO": "BCE", "T.TO": "TU", "FTS.TO": "FTS", "BN.TO": "BN",
    "TRI.TO": "TRI", "WCN.TO": "WCN", "0700.HK": None, "0005.HK": "HSBC", "D05.SI": None,
}

# ---------------------------------------------------------------- XBRL tag lists (first = preferred)
TAGS = {
    "ocf": ["us-gaap:NetCashProvidedByUsedInOperatingActivities",
            "us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
            "ifrs-full:CashFlowsFromUsedInOperatingActivities"],
    "capex": ["us-gaap:PaymentsToAcquirePropertyPlantAndEquipment",
              "us-gaap:PaymentsToAcquireProductiveAssets",
              "us-gaap:PaymentsForCapitalImprovements",
              "us-gaap:PaymentsToAcquireOtherPropertyPlantAndEquipment",
              "ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
              "ifrs-full:PurchaseOfPropertyPlantAndEquipment",
              "ifrs-full:PurchaseOfPropertyPlantAndEquipmentIntangibleAssetsOtherThanGoodwillInvestmentPropertyAndOtherNoncurrentAssets"],
    "divpaid": ["us-gaap:PaymentsOfDividendsCommonStock", "us-gaap:PaymentsOfDividends",
                "us-gaap:PaymentsOfOrdinaryDividends",
                "ifrs-full:DividendsPaidToEquityHoldersOfParentClassifiedAsFinancingActivities",
                "ifrs-full:DividendsPaidClassifiedAsFinancingActivities", "ifrs-full:DividendsPaid"],
    "buyback": ["us-gaap:PaymentsForRepurchaseOfCommonStock",
                "ifrs-full:PaymentsToAcquireOrRedeemEntitysShares", "ifrs-full:PurchaseOfTreasuryShares"],
    "issuance": ["us-gaap:ProceedsFromIssuanceOfCommonStock", "us-gaap:ProceedsFromStockOptionsExercised",
                 "ifrs-full:ProceedsFromIssuingShares"],
    "netincome": ["us-gaap:NetIncomeLoss", "ifrs-full:ProfitLossAttributableToOwnersOfParent",
                  "ifrs-full:ProfitLoss"],
    "da": ["us-gaap:DepreciationDepletionAndAmortization", "us-gaap:DepreciationAndAmortization",
           "us-gaap:DepreciationAmortizationAndAccretionNet",
           "ifrs-full:AdjustmentsForDepreciationAndAmortisationExpense"],
    "opincome": ["us-gaap:OperatingIncomeLoss", "ifrs-full:ProfitLossFromOperatingActivities"],
    "dilshares": ["us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding",
                  "ifrs-full:AdjustedWeightedAverageShares", "ifrs-full:WeightedAverageShares"],
    "eps": ["us-gaap:EarningsPerShareDiluted", "ifrs-full:DilutedEarningsLossPerShare"],
    "dps": ["us-gaap:CommonStockDividendsPerShareDeclared", "us-gaap:CommonStockDividendsPerShareCashPaid",
            "ifrs-full:DividendsRecognisedAsDistributionsToOwnersPerShare"],
    "assets": ["us-gaap:Assets", "ifrs-full:Assets"],
    "equity": ["us-gaap:StockholdersEquity", "ifrs-full:EquityAttributableToOwnersOfParent"],
    "cash": ["us-gaap:CashAndCashEquivalentsAtCarryingValue",
             "us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
             "us-gaap:Cash", "ifrs-full:CashAndCashEquivalents"],
}
# Debt: each group = list of alternatives; an alternative is a list of tags that are summed.
DEBT_GROUPS = {
    "long-term debt": [["us-gaap:LongTermDebt"],
                       ["us-gaap:LongTermDebtNoncurrent", "us-gaap:LongTermDebtCurrent"],
                       ["us-gaap:LongTermDebtAndCapitalLeaseObligations",
                        "us-gaap:LongTermDebtAndCapitalLeaseObligationsCurrent"],
                       ["us-gaap:LongTermDebtNoncurrent", "us-gaap:DebtCurrent"],
                       ["us-gaap:DebtLongtermAndShorttermCombinedAmount"],
                       ["us-gaap:LongTermNotesPayable", "us-gaap:NotesPayableCurrent"],
                       ["ifrs-full:Borrowings"],
                       ["ifrs-full:NoncurrentPortionOfNoncurrentBorrowings",
                        "ifrs-full:CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings"],
                       ["ifrs-full:LongtermBorrowings", "ifrs-full:ShorttermBorrowings"],
                       ["us-gaap:NotesPayable", "us-gaap:SecuredDebt"],
                       ["us-gaap:SeniorNotes", "us-gaap:SecuredDebt"],
                       ["us-gaap:UnsecuredDebt", "us-gaap:SecuredDebt"]],
    "credit lines": [["us-gaap:LineOfCredit"], ["us-gaap:LongTermLineOfCredit"]],
    "short-term borrowings": [["us-gaap:ShortTermBorrowings"], ["us-gaap:CommercialPaper"],
                              ["us-gaap:OtherShortTermBorrowings"]],
    "operating leases": [["us-gaap:OperatingLeaseLiability"],
                         ["us-gaap:OperatingLeaseLiabilityNoncurrent", "us-gaap:OperatingLeaseLiabilityCurrent"],
                         ["ifrs-full:LeaseLiabilities"],
                         ["ifrs-full:NoncurrentLeaseLiabilities", "ifrs-full:CurrentLeaseLiabilities"]],
    "finance leases": [["us-gaap:FinanceLeaseLiability"],
                       ["us-gaap:FinanceLeaseLiabilityNoncurrent", "us-gaap:FinanceLeaseLiabilityCurrent"]],
}


# ================================================================ helpers
def d(s: str) -> dt.date:
    return dt.date.fromisoformat(s[:10])


def cagr(new, old, years):
    if new is None or old is None or old <= 0 or new <= 0 or years <= 0:
        return None
    return (new / old) ** (1 / years) - 1


def pct(x, nd=1):
    return "n/a" if x is None else f"{x * 100:.{nd}f}%"


def num(x, nd=1):
    return "n/a" if x is None else f"{x:.{nd}f}"


def http_json(url: str, cache_hours: float = 20.0):
    os.makedirs(CACHE_DIR, exist_ok=True)
    fn = os.path.join(CACHE_DIR, url.replace("https://", "").replace("/", "_"))
    if os.path.exists(fn) and time.time() - os.path.getmtime(fn) < cache_hours * 3600:
        with open(fn, encoding="utf-8") as f:
            return json.load(f)
    for attempt in range(3):
        r = requests.get(url, headers={"User-Agent": SEC_UA, "Accept-Encoding": "gzip, deflate"}, timeout=30)
        if r.status_code == 200:
            data = r.json()
            with open(fn, "w", encoding="utf-8") as f:
                json.dump(data, f)
            time.sleep(0.15)  # SEC fair-access: max 10 requests/second
            return data
        if r.status_code == 404:
            return None
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"HTTP {r.status_code} for {url}")


# ================================================================ EDGAR facts
class Facts:
    """Thin wrapper around SEC companyfacts JSON."""

    def __init__(self, cf: dict, splits: list[tuple[dt.date, float]]):
        self.cf = cf
        self.splits = splits  # (date, ratio) from Yahoo, used to restate old per-share values
        self.used: dict[str, str] = {}

    def _units(self, tag: str, per_share=False, shares=False):
        tax, name = tag.split(":")
        node = self.cf.get("facts", {}).get(tax, {}).get(name)
        if not node:
            return None, []
        for unit, rows in node["units"].items():
            if per_share and unit.endswith("/shares"):
                return unit, rows
            if shares and unit == "shares":
                return unit, rows
            if not per_share and not shares and "/" not in unit and unit != "shares" and unit != "pure":
                return unit, rows
        return None, []

    def currency(self) -> str | None:
        for tag in TAGS["ocf"] + TAGS["assets"]:
            u, rows = self._units(tag)
            if rows:
                return u
        return None

    def split_factor_after(self, filed: dt.date) -> float:
        f = 1.0
        for sd, ratio in self.splits:
            if sd > filed:
                f *= ratio
        return f

    def durations(self, key: str, per_share=False, shares=False) -> dict[tuple[dt.date, dt.date], float]:
        """Merged {(start, end): value} across the tag list; latest filing wins; first tag wins."""
        out: dict = {}
        for tag in TAGS[key]:
            _, rows = self._units(tag, per_share, shares)
            best: dict = {}
            for r in rows:
                if "start" not in r or r.get("form", "") not in ("10-K", "10-Q", "20-F", "40-F", "10-K/A",
                                                                   "10-Q/A", "20-F/A", "6-K", "10-KT"):
                    continue
                k = (d(r["start"]), d(r["end"]))
                if k not in best or r["filed"] > best[k]["filed"]:
                    best[k] = r
            added = False
            for k, r in best.items():
                if k in out:
                    continue
                v = float(r["val"])
                if per_share:
                    v /= self.split_factor_after(d(r["filed"]))
                if shares:
                    v *= self.split_factor_after(d(r["filed"]))
                out[k] = v
                added = True
            if added:
                self.used.setdefault(key, tag.split(":")[1])
        return out

    def meta(self, key_or_tags, end: dt.date, instant=False):
        """(form, filed, accn, start) of the latest filing that reports a value ending at `end`."""
        tags = TAGS[key_or_tags] if isinstance(key_or_tags, str) else key_or_tags
        best = None
        for tag in tags:
            _, rows = self._units(tag)
            for r in rows:
                if d(r["end"]) != end or (("start" in r) == instant):
                    continue
                if best is None or r["filed"] > best["filed"]:
                    best = r
            if best:
                break
        if not best:
            return None
        return best.get("form"), best.get("filed"), best.get("accn"), best.get("start")

    def instants(self, tag: str) -> dict[dt.date, float]:
        _, rows = self._units(tag)
        best: dict = {}
        for r in rows:
            if "start" in r:
                continue
            k = d(r["end"])
            if k not in best or r["filed"] > best[k]["filed"]:
                best[k] = r
        return {k: float(r["val"]) for k, r in best.items()}

    # ---------------------------------------------------------- derived
    @staticmethod
    def annuals(series: dict) -> dict[dt.date, float]:
        """{fiscal year end: value} for ~1-year durations."""
        out = {}
        for (s, e), v in series.items():
            if 350 <= (e - s).days <= 380:
                out[e] = v
        return dict(sorted(out.items()))

    @staticmethod
    def ttm(series: dict):
        """R1: TTM = latest annual + latest YTD - prior-year YTD. Returns (value, end date, method)."""
        if not series:
            return None, None, None
        latest_end = max(e for (_, e) in series)
        same_end = [(s, e) for (s, e) in series if e == latest_end]
        for s, e in same_end:
            if 350 <= (e - s).days <= 380:
                return series[(s, e)], e, "FY"
        s, e = min(same_end)  # longest YTD ending at latest_end
        near = lambda a, b: abs((a - b).days) <= 12  # noqa: E731
        prior = annual = None
        for (s2, e2), v in series.items():
            if near(s2, s - dt.timedelta(days=365)) and near(e2, e - dt.timedelta(days=365)):
                prior = v
            if near(e2, s - dt.timedelta(days=1)) and 350 <= (e2 - s2).days <= 380:
                annual = v
        if prior is not None and annual is not None:
            return annual + series[(s, e)] - prior, e, "FY+YTD-PYTD"
        # fall back to latest annual
        ann = Facts.annuals(series)
        if ann:
            k = max(ann)
            return ann[k], k, "FY (no matching YTD)"
        return None, None, None

    def balance(self, keys_or_tags, date: dt.date):
        for tag in keys_or_tags:
            v = self.instants(tag).get(date)
            if v is not None:
                return v, tag.split(":")[1]
        return None, None

    def latest_balance_date(self) -> dt.date | None:
        dates = []
        for tag in TAGS["assets"]:
            dates += list(self.instants(tag).keys())
        return max(dates) if dates else None

    def total_debt(self, date: dt.date):
        total, parts = 0.0, []
        lt_tags_used = []
        for group, alts in DEBT_GROUPS.items():
            if group == "finance leases" and any("CapitalLease" in t for t in lt_tags_used):
                continue
            for alt in alts:
                vals = [self.instants(t).get(date) for t in alt]
                if vals[0] is None:
                    continue
                v = sum(x for x in vals if x is not None)
                total += v
                parts.append(f"{group}: " + "+".join(t.split(":")[1] for t, x in zip(alt, vals) if x is not None))
                if group == "long-term debt":
                    lt_tags_used = alt
                break
        return total, parts


# ================================================================ Yahoo helpers
def yahoo_quote(tk):
    info = {}
    try:
        info = tk.info or {}
    except Exception:
        pass
    hist = None
    try:
        hist = tk.history(period="13mo", auto_adjust=False)
    except Exception:
        pass
    price = pdate = None
    if hist is not None and len(hist):
        hist = hist.dropna(subset=["Close"])
    if hist is not None and len(hist):
        price = float(hist["Close"].iloc[-1])
        pdate = hist.index[-1].date()
    if price is None:
        price = info.get("currentPrice") or info.get("regularMarketPrice")
        pdate = TODAY
    return info, price, pdate, hist


def unit_scale(ccy: str | None):
    """Yahoo quotes some markets in minor units (GBp, ZAc, ILA)."""
    if ccy in ("GBp", "GBX"):
        return "GBP", 0.01
    if ccy in ("ZAc", "ZAC"):
        return "ZAR", 0.01
    if ccy in ("ILA",):
        return "ILS", 0.01
    return ccy, 1.0


_FX: dict = {}


def fx(src: str | None, dst: str | None) -> float | None:
    if not src or not dst or src == dst:
        return 1.0
    k = (src, dst)
    if k not in _FX:
        try:
            h = yf.Ticker(f"{src}{dst}=X").history(period="5d")
            _FX[k] = float(h["Close"].iloc[-1]) if len(h) else None
        except Exception:
            _FX[k] = None
    return _FX[k]


def dividend_payments(tk):
    try:
        s = tk.dividends
    except Exception:
        return []
    return [(i.date(), float(v)) for i, v in s.items() if v and v > 0]


def split_history(tk):
    try:
        s = tk.splits
    except Exception:
        return []
    return [(i.date(), float(v)) for i, v in s.items() if v and v > 0 and v != 1]


def classify_payments(pays):
    """Return (frequency, ordinary payments, special payments). Specials: >1.8x median of neighbours."""
    recent = [p[0] for p in pays if p[0] >= TODAY - dt.timedelta(days=4 * 365)]
    freq = 0
    if len(recent) >= 2:  # median gap between payments is robust to missing records
        gap = statistics.median((b - a).days for a, b in zip(recent, recent[1:]) if (b - a).days > 10) \
            if any((b - a).days > 10 for a, b in zip(recent, recent[1:])) else 365
        freq = min((1, 2, 4, 12), key=lambda f: abs(365 / f - gap))
    elif recent:
        freq = 1
    ordinary, special = [], []
    for i, (day, amt) in enumerate(pays):
        if freq >= 4:
            window = [a for _, a in pays[max(0, i - 4): i + 5] if a != amt] or [amt]
            if amt > 1.8 * statistics.median(window):
                special.append((day, amt))
                continue
        ordinary.append((day, amt))
    # same-day duplicates (special paid with regular) -> keep the smaller as ordinary
    return freq, ordinary, special


def annual_from_payments(ordinary, freq):
    """Annual ordinary dividend per calendar year (complete years only).
    Quarterly/monthly payers: last payment of the year x frequency (robust to payment-timing shifts).
    Semi-annual/annual payers: sum of the year's payments."""
    by, last = {}, {}
    for day, amt in ordinary:
        by[day.year] = by.get(day.year, 0.0) + amt
        last[day.year] = amt
    if freq >= 4:
        by = {y: a * freq for y, a in last.items()}
    by.pop(TODAY.year, None)
    return dict(sorted(by.items()))


def ycol(df, names):
    if df is None or getattr(df, "empty", True):
        return None
    for n in names:
        if n in df.index:
            return df.loc[n]
    return None


def yval(series, i=0):
    if series is None:
        return None
    vals = [float(v) for v in series.values if v == v]  # drop NaN
    return vals[i] if len(vals) > i else None


# ================================================================ result model
@dataclass
class Check:
    code: str
    ok: bool | None          # None = not computable
    near: bool = False       # within 10% of the limit (D4)
    note: str = ""


@dataclass
class Row:
    ticker: str
    name: str = ""
    country: str = "?"
    wht: str = "?"
    kind: str = "company"     # company | bank | insurer | reit | fund
    source: str = "[Web]"
    tier: str = "-"
    group: str = "Fail"
    yld: float | None = None
    shy: float | None = None  # dividend + net buyback yield
    payout: float | None = None
    ev_fcf: float | None = None
    ocf_debt: float | None = None
    div_cagr5: float | None = None
    last_raise: float | None = None
    raises: int | None = None
    raises_capped: bool = False
    fcfps_cagr: float | None = None
    net_yield: float | None = None
    momentum: float | None = None
    roa: float | None = None
    price: float | None = None
    price_ccy: str = ""
    price_date: dt.date | None = None
    data_date: dt.date | None = None
    unverified: bool = False
    checks: list = field(default_factory=list)
    caveats: list = field(default_factory=list)
    prov: list = field(default_factory=list)   # [{what, source, doc, asof, url}]
    error: str = ""


# ================================================================ official hand-entered data (Level 1/2)
SPECIALS: dict = {}


def load_official():
    fn = os.path.join(os.path.dirname(os.path.abspath(__file__)), "official_data.json")
    if not os.path.exists(fn):
        return {}
    with open(fn, encoding="utf-8") as fh:
        raw = json.load(fh)
    out = {}
    for k, v in raw.items():
        if k == "_special_dividends":
            SPECIALS.update({t.upper(): {int(y): float(a) for y, a in m.items()}
                             for t, m in v.items() if not t.startswith("_")})
        if k.startswith("_"):
            continue
        for a in v.get("aliases", [k]):
            out[a.upper()] = v
    return out


OFFICIAL = load_official()


def screen_official(row: Row, o: dict, info, ordinary, freq) -> Row:
    row.source = "[Official]"
    rep_ccy = o["currency"]
    fcf = o["ocf"] - o["capex"]
    mcap = info.get("marketCap")
    px_ccy, _ = unit_scale(info.get("currency"))
    rate = fx(px_ccy, rep_ccy)
    mcap_rep = mcap * rate if mcap and rate else None
    row.data_date = d(o["period_end"])
    fill_ratios(row, fcf, o["ocf"], o["divpaid"], o["debt"], o["cash"], mcap_rep, o.get("buyback"),
                o.get("issuance"), o.get("netincome"), o.get("assets"), o.get("equity"))
    annual = {int(k): float(v) for k, v in o["dps"].items()}
    cut5 = dividend_record(row, annual, "official DPS")
    if o.get("consecutive_raises") and row.raises_capped:
        row.raises = max(row.raises or 0, int(o["consecutive_raises"]))
        row.raises_capped = False
    age = (TODAY - row.data_date).days
    row.caveats.append(f"official report figures, TTM {o['ttm_method']} (to {o['period_end']}); "
                       f"debt: {o.get('debt_note', 'n/a')}")
    if age > 270:
        row.caveats.append("official figures older than 9 months: update official_data.json")
    row.caveats.append("FCF/share history not entered (only needed for Tier B)")
    srcs = o.get("sources", [])
    row.prov.insert(0, dict(what="Cashflow (OCF, Capex, Dividenden)", source="Geschäftsbericht (Level 1, manuell erfasst)",
                            doc=f"{o['ttm_method']}, 12 Monate bis {o['period_end']}", asof=o["period_end"],
                            url=srcs[0] if srcs else ""))
    row.prov.insert(1, dict(what="Bilanz (Schulden inkl. Leasing, Cash)", source="Halbjahresbericht (Level 1, manuell erfasst)",
                            doc=f"Stichtag {o['period_end']}", asof=o["period_end"], url=srcs[0] if srcs else ""))
    row.prov.insert(2, dict(what="Dividendenhistorie (pro Aktie)", source="Unternehmen (Level 1/2)",
                            doc=f"Geschäftsjahre {min(o['dps'])}–{max(o['dps'])}", asof=max(o["dps"]),
                            url=srcs[-1] if srcs else ""))
    row.caveats.append("sources: " + ", ".join(o.get("sources", [])))
    evaluate(row, cut5)
    return row


# ================================================================ data collection
def sec_ticker_map():
    data = http_json("https://www.sec.gov/files/company_tickers.json", cache_hours=72)
    return {v["ticker"].upper(): int(v["cik_str"]) for v in data.values()}


def classify_kind(sic: int | None, info: dict) -> str:
    q = (info.get("quoteType") or "").upper()
    if q in ("ETF", "MUTUALFUND"):
        return "fund"
    ind = (info.get("industry") or "").lower()
    if sic:
        if 6020 <= sic <= 6036 or sic in (6111, 6199) and "bank" in ind:
            return "bank"
        if 6311 <= sic <= 6411:
            return "insurer"
        if sic == 6798:
            return "reit"
    if "reit" in ind:
        return "reit"
    if "bank" in ind:
        return "bank"
    if "insurance" in ind:
        return "insurer"
    return "company"


def norm_country(c: str | None, ticker: str) -> str:
    if c:
        return COUNTRY_ALIAS.get(c, c)
    if "." in ticker:
        return SUFFIX_COUNTRY.get(ticker.rsplit(".", 1)[1].upper(), "?")
    return "?"


def screen(ticker: str, secmap: dict, momentum: bool) -> Row:
    row = Row(ticker=ticker)
    tk = yf.Ticker(ticker)
    info, price, pdate, hist = yahoo_quote(tk)
    if price is None:
        row.error = "no price found on Yahoo (check ticker / exchange suffix)"
        return row
    px_ccy, scale = unit_scale(info.get("currency"))
    price *= scale
    row.price, row.price_ccy, row.price_date = price, px_ccy or "", pdate
    yurl = f"https://finance.yahoo.com/quote/{ticker}"
    row.prov.append(dict(what="Kurs, Marktkap., laufende Dividende (Rendite)", source="Yahoo Finance (Level 4)",
                         doc="Schlusskurs; Dividende = letzte Zahlungen", asof=str(pdate), url=yurl))
    row.name = (info.get("shortName") or info.get("longName") or ticker)[:28]
    row.country = norm_country(info.get("country"), ticker)
    w = WHT.get(row.country)
    row.wht = w[0] if w else "?"

    if momentum and hist is not None and len(hist) > 200:
        c = hist["Close"]
        r6 = c.iloc[-1] / c.iloc[max(0, len(c) - 127)] - 1
        r12 = c.iloc[-1] / c.iloc[0] - 1
        row.momentum = float((r6 + r12) / 2)

    pays = dividend_payments(tk)
    splits = split_history(tk)
    freq, ordinary, special = classify_payments(pays)
    special = [p for p in special if p[0] >= TODAY - dt.timedelta(days=6 * 365) and p[1] > 0.005]
    if special:
        row.caveats.append("special dividend(s) excluded: " +
                           ", ".join(f"{a:.2f} ({dd:%b %Y})" for dd, a in special[-3:]))
    # D3/D8 current ordinary yield: indicated (last x freq) for quarterly/monthly payers, else TTM sum
    last12 = [a for dd, a in ordinary if dd > TODAY - dt.timedelta(days=365)]
    if freq >= 4 and ordinary and ordinary[-1][0] > TODAY - dt.timedelta(days=200):
        div_rate = ordinary[-1][1] * freq
    else:
        div_rate = sum(last12)
    div_rate *= scale if info.get("currency") in ("GBp", "GBX", "ZAc", "ILA") and div_rate / price > 0.5 else 1
    row.yld = div_rate / price if price else None
    if not pays:
        row.caveats.append("no dividend history found")

    # -------------------------------------------------------------- official hand-entered data
    off = OFFICIAL.get(ticker.upper())
    if off:
        row.kind = off.get("kind") or classify_kind(None, info)
        return screen_official(row, off, info, ordinary, freq)

    # -------------------------------------------------------------- EDGAR path
    cik = secmap.get(ticker.upper().replace(".", "-")) if not any(
        ticker.upper().endswith("." + sfx) for sfx in SUFFIX_COUNTRY) else None
    adr = ADR_MAP.get(ticker.upper())
    if cik is None and adr:
        cik = secmap.get(adr)
        if cik:
            row._adr = adr
            row.caveats.append(f"financials from SEC filings of the US listing {adr} (Level 1); "
                               "price and dividends from the home listing")
    cf = None
    if cik:
        try:
            cf = http_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")
            sub = http_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        except Exception as e:  # network / SEC block
            row.caveats.append(f"EDGAR not reachable ({e}); fell back to Yahoo")
            cf = None
    if cf and Facts(cf, splits).currency():
        try:
            sic = int(sub.get("sic") or 0) if sub else None
        except ValueError:
            sic = None
        row.kind = classify_kind(sic, info)
        row._cik, row._filer = cik, (sub or {}).get("name", "")
        return screen_edgar(row, Facts(cf, splits), info, tk, ordinary, freq)
    row.kind = classify_kind(None, info)
    return screen_yahoo(row, info, tk, ordinary, freq)


def dividend_record(row: Row, annual: dict, src_note: str):
    """annual: {year or date: DPS}. Sets raises, CAGR, last raise, cut info. Returns cut_in_5y."""
    sp = SPECIALS.get(row.ticker.upper(), {})
    annual = dict(annual)
    for k in list(annual):
        y = k.year if isinstance(k, dt.date) else k
        if y in sp:
            annual[k] -= sp[y]
            row.caveats.append(f"special dividend {sp[y]} in {y} excluded (D8)")
    keys = sorted(annual)
    vals = [annual[k] for k in keys]
    if len(vals) < 2:
        row.caveats.append(f"dividend history too short ({src_note})")
        return None
    streak, cut_year = 0, None
    for i in range(len(vals) - 1, 0, -1):
        ch = vals[i] / vals[i - 1] - 1 if vals[i - 1] > 0 else None
        if ch is not None and ch > 0.005:
            streak += 1
        else:
            break
    for i in range(1, len(vals)):
        if vals[i - 1] > 0 and vals[i] / vals[i - 1] - 1 < -0.01:
            cut_year = keys[i]
    row.raises = streak
    row.raises_capped = streak == len(vals) - 1
    if len(vals) >= 6:
        row.div_cagr5 = cagr(vals[-1], vals[-6], 5)
    elif len(vals) >= 3:
        row.div_cagr5 = cagr(vals[-1], vals[0], len(vals) - 1)
        row.caveats.append(f"div CAGR over {len(vals) - 1}y only")
    row.last_raise = vals[-1] / vals[-2] - 1 if vals[-2] > 0 else None
    last_key = keys[-1]
    last_year = last_key.year if isinstance(last_key, dt.date) else last_key
    cut_recent = None
    if cut_year is not None:
        cy = cut_year.year if isinstance(cut_year, dt.date) else cut_year
        cut_recent = (last_year - cy) < 5
        row.caveats.append(f"dividend cut in {cy}")
    return bool(cut_recent)


def dividend_prov(row, ordinary):
    last = ordinary[-1][0] if ordinary else None
    return dict(what="Dividendenhistorie (Zahlungen)", source="Yahoo Finance (Level 4)",
                doc=f"{len(ordinary)} Zahlungen, letzte {last}" if last else "keine Zahlungen",
                asof=str(last or ""), url=f"https://finance.yahoo.com/quote/{row.ticker}/history?filter=div")


def screen_edgar(row: Row, f: Facts, info, tk, ordinary, freq) -> Row:
    row.source = "[EDGAR]"
    rep_ccy = f.currency()
    ocf_s, capex_s, div_s = f.durations("ocf"), f.durations("capex"), f.durations("divpaid")
    ocf, end, how = Facts.ttm(ocf_s)
    capex, _, _ = Facts.ttm(capex_s)
    divpaid, _, _ = Facts.ttm(div_s)
    bb, _, _ = Facts.ttm(f.durations("buyback"))
    iss, _, _ = Facts.ttm(f.durations("issuance"))
    ni, _, _ = Facts.ttm(f.durations("netincome"))
    row.data_date = end
    if ocf is None:
        row.error = "no operating cash flow in EDGAR XBRL"
        return row
    if capex is None:
        capex = 0.0
        row.caveats.append("capex tag not found (FCF = OCF)")
    fcf = ocf - capex
    bdate = f.latest_balance_date()
    debt, debt_parts = f.total_debt(bdate) if bdate else (None, [])
    cash, _ = f.balance(TAGS["cash"], bdate) if bdate else (None, None)
    assets, _ = f.balance(TAGS["assets"], bdate) if bdate else (None, None)
    equity, _ = f.balance(TAGS["equity"], bdate) if bdate else (None, None)
    if rep_ccy and rep_ccy != "USD":
        row.caveats.append(f"20-F/40-F filer, reports in {rep_ccy}: TTM = latest annual report (less timely)")

    # market cap in reporting currency
    mcap = info.get("marketCap")
    px_ccy, _ = unit_scale(info.get("currency"))
    rate = fx(px_ccy, rep_ccy)
    mcap_rep = mcap * rate if mcap and rate else None
    if mcap_rep is None:
        row.caveats.append("market cap unavailable")

    if not debt_parts and row.kind not in ("bank", "insurer"):
        try:
            ytd0 = yval(ycol(tk.quarterly_balance_sheet, ["Total Debt"])) or yval(ycol(tk.balance_sheet, ["Total Debt"]))
            if ytd0 and (info.get("financialCurrency") or rep_ccy) == rep_ccy:
                debt = ytd0
                debt_parts = ["Yahoo Total Debt"]
                row.caveats.append("debt ~ from Yahoo: company uses custom XBRL tags (check 10-Q)")
        except Exception:
            pass
    # cross-check FCF and debt vs Yahoo (R7); not meaningful for banks/insurers
    try:
        if row.kind in ("bank", "insurer"):
            raise StopIteration
        q = ycol(tk.quarterly_cashflow, ["Free Cash Flow"])
        qv = [float(v) for v in q.values[:4] if v == v] if q is not None else []
        yfcf = sum(qv) if len(qv) == 4 else None
        fin_ccy = info.get("financialCurrency") or rep_ccy
        if yfcf and fcf and fin_ccy == rep_ccy and abs(yfcf - fcf) / abs(fcf) > 0.10:
            lo, hi = sorted([yfcf, fcf])
            row.caveats.append(f"FCF TTM sources differ >10%: range {lo/1e9:.2f} to {hi/1e9:.2f}bn (Yahoo vs EDGAR); EDGAR used")
        ytd = yval(ycol(tk.quarterly_balance_sheet, ["Total Debt"])) or yval(ycol(tk.balance_sheet, ["Total Debt"]))
        if ytd and debt and debt_parts != ["Yahoo Total Debt"] and abs(ytd - debt) / max(ytd, debt) > 0.10 and fin_ccy == rep_ccy:
            row.caveats.append(f"debt: EDGAR {debt/1e9:.1f}bn vs Yahoo {ytd/1e9:.1f}bn (EDGAR used)")
    except Exception:
        pass

    fill_ratios(row, fcf, ocf, divpaid, debt, cash, mcap_rep, bb, iss, ni, assets, equity)
    if not debt_parts:
        row.caveats.append("no debt tags found in XBRL (treated as debt-free)")

    # dividend record: EDGAR fiscal-year DPS, else Yahoo calendar-year payments
    dps = Facts.annuals(f.durations("dps", per_share=True))
    dps = {k: v for k, v in dps.items() if v > 0}
    # keep a continuous run of fiscal years (stop at a gap)
    keys = sorted(dps)
    run = keys[-1:]
    for k in reversed(keys[:-1]):
        if 300 <= (run[0] - k).days <= 430:
            run.insert(0, k)
        else:
            break
    if len(run) >= 6 and run[-1] >= TODAY - dt.timedelta(days=550):
        annual = {k: dps[k] for k in run}
        div_src = "EDGAR FY DPS"
    else:
        annual = annual_from_payments(ordinary, freq)
        div_src = "Yahoo payments"
        row.caveats.append("dividend record from Yahoo payment history (no XBRL DPS) ~")
    row._annual_src = div_src
    cut5 = dividend_record(row, annual, div_src)
    if div_src == "EDGAR FY DPS" and row.raises is not None:
        tmp = Row(ticker=row.ticker)
        dividend_record(tmp, annual_from_payments(ordinary, freq), "Yahoo")
        if tmp.raises is not None and tmp.raises >= row.raises + 3 and not row.raises_capped:
            row.caveats.append(f"R7: Yahoo payment history shows {tmp.raises} raises in a row, EDGAR FY DPS "
                               f"{row.raises} (EDGAR used; check the 10-K, a one-off may sit in one year)")

    # FCF / share 5y CAGR from annual figures
    ocf_a, capex_a, sh_a = Facts.annuals(ocf_s), Facts.annuals(capex_s), Facts.annuals(f.durations("dilshares", shares=True))
    fcfps = {}
    for k in ocf_a:
        if k in sh_a and sh_a[k]:
            fcfps[k] = (ocf_a[k] - capex_a.get(k, 0.0)) / sh_a[k]
    ks = sorted(fcfps)
    if len(ks) >= 6:
        row.fcfps_cagr = cagr(fcfps[ks[-1]], fcfps[ks[-6]], 5)
    elif len(ks) >= 3:
        row.fcfps_cagr = cagr(fcfps[ks[-1]], fcfps[ks[0]], len(ks) - 1)
    # bank/insurer: EPS growth instead
    if row.kind in ("bank", "insurer"):
        eps = Facts.annuals(f.durations("eps", per_share=True))
        ek = sorted(eps)
        if len(ek) >= 6:
            row.fcfps_cagr = cagr(eps[ek[-1]], eps[ek[-6]], 5)
    if row.kind == "reit":
        opi, _, _ = Facts.ttm(f.durations("opincome"))
        da, _, _ = Facts.ttm(f.durations("da"))
        if opi is not None and da is not None and debt is not None:
            ebitda = opi + da
            if ebitda > 0:
                nde = (debt - (cash or 0)) / ebitda
                row.caveats.append(f"net debt/EBITDA {nde:.1f}x" + (" (high)" if nde > 6.5 else ""))
    evaluate(row, cut5)
    row.caveats.append(f"TTM to {end} ({how}); debt incl. leases at {bdate}")
    cik = getattr(row, "_cik", None)

    def furl(m):
        return (f"https://www.sec.gov/Archives/edgar/data/{cik}/{m[2].replace('-', '')}/" if m and m[2] and cik
                else f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}")
    m = f.meta("ocf", end)
    docs = {"FY": "Jahresbericht", "FY+YTD-PYTD": "Jahresbericht + Quartalsbericht (TTM)"}.get(how, how)
    row.prov.insert(0, dict(what="Cashflow (OCF, Capex, Dividenden, Rückkäufe)",
                            source=f"SEC EDGAR {m[0] if m else ''} (Level 1)".replace("  ", " ")
                            + (f", US-Listing {row._adr}" if getattr(row, "_adr", None) else ""),
                            doc=f"{docs}, 12 Monate bis {end}" + (f", eingereicht {m[1]}" if m else ""),
                            asof=str(end), url=furl(m)))
    mb = f.meta(TAGS["assets"], bdate, instant=True) if bdate else None
    if debt_parts == ["Yahoo Total Debt"]:
        row.prov.insert(1, dict(what="Schulden", source="Yahoo Finance (Level 4)",
                                doc="Total Debt (Firma nutzt eigene XBRL-Tags)", asof="", url=f"https://finance.yahoo.com/quote/{row.ticker}/balance-sheet"))
    row.prov.insert(1, dict(what="Bilanz (Schulden inkl. Leasing, Cash)" if debt_parts != ["Yahoo Total Debt"] else "Bilanz (Cash)",
                            source=f"SEC EDGAR {mb[0] if mb else ''} (Level 1)".replace("  ", " "),
                            doc=f"Stichtag {bdate}" + (f", eingereicht {mb[1]}" if mb else ""),
                            asof=str(bdate), url=furl(mb)))
    if div_src == "EDGAR FY DPS":
        last = max(annual)
        md = f.meta(TAGS["dps"], last)
        row.prov.insert(2, dict(what="Dividendenhistorie (pro Aktie, Geschäftsjahr)", source="SEC EDGAR 10-K/20-F (Level 1)",
                                doc=f"{len(annual)} Geschäftsjahre bis {last}", asof=str(last), url=furl(md)))
    else:
        row.prov.insert(2, dividend_prov(row, ordinary))
    return row


def screen_yahoo(row: Row, info, tk, ordinary, freq) -> Row:
    row.source = "[Web]"
    row.unverified = True
    try:
        qcf, acf = tk.quarterly_cashflow, tk.cashflow
        qbs, abs_ = tk.quarterly_balance_sheet, tk.balance_sheet
        ainc = tk.income_stmt
    except Exception as e:
        row.error = f"Yahoo fundamentals unavailable ({e})"
        return row

    def ttm(names):
        q = ycol(qcf, names)
        if q is not None:
            vals = [float(v) for v in q.values[:4] if v == v]
            if len(vals) == 4:
                return sum(vals), "4Q"
        return yval(ycol(acf, names)), "FY"

    ocf, how = ttm(["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
    capex, _ = ttm(["Capital Expenditure"])
    divpaid, _ = ttm(["Cash Dividends Paid", "Common Stock Dividend Paid"])
    bb, _ = ttm(["Repurchase Of Capital Stock", "Common Stock Payments"])
    iss, _ = ttm(["Issuance Of Capital Stock", "Common Stock Issuance"])
    ni, _ = ttm(["Net Income From Continuing Operations", "Net Income"])
    if ocf is None:
        row.error = "no cash-flow data on Yahoo"
        return row
    fcf = ocf + (capex or 0.0)          # Yahoo capex is negative
    divpaid = abs(divpaid) if divpaid else None
    bb = abs(bb) if bb else None
    debt = yval(ycol(qbs, ["Total Debt"])) or yval(ycol(abs_, ["Total Debt"]))
    cash = yval(ycol(qbs, ["Cash And Cash Equivalents"])) or yval(ycol(abs_, ["Cash And Cash Equivalents"]))
    assets = yval(ycol(qbs, ["Total Assets"])) or yval(ycol(abs_, ["Total Assets"]))
    equity = yval(ycol(qbs, ["Stockholders Equity"])) or yval(ycol(abs_, ["Stockholders Equity"]))
    try:
        row.data_date = (qcf.columns[0] if how == "4Q" else acf.columns[0]).date()
    except Exception:
        pass
    fin_ccy = info.get("financialCurrency")
    px_ccy, _ = unit_scale(info.get("currency"))
    mcap = info.get("marketCap")
    rate = fx(px_ccy, fin_ccy)
    mcap_rep = mcap * rate if mcap and rate else None
    fill_ratios(row, fcf, ocf, divpaid, debt, cash, mcap_rep, bb, iss, ni, assets, equity)
    row.caveats.append(f"Yahoo data ({how}, to {row.data_date}); FCF = OCF - capex; 'Total Debt' as reported by Yahoo")

    annual = annual_from_payments(ordinary, freq)
    cut5 = dividend_record(row, annual, "Yahoo payments")
    yq = f"https://finance.yahoo.com/quote/{row.ticker}"
    row.prov.insert(0, dict(what="Cashflow und Bilanz", source="Yahoo Finance (Level 4, UNVERIFIED)",
                            doc=("letzte 4 Quartale" if how == "4Q" else "letztes Geschäftsjahr") + f" bis {row.data_date}",
                            asof=str(row.data_date or ""), url=yq + "/cash-flow"))
    row.prov.insert(1, dividend_prov(row, ordinary))
    if fin_ccy and px_ccy and fin_ccy != px_ccy:
        row.caveats.append(f"dividends in {px_ccy}, reports in {fin_ccy}: FX moves can mimic raises/cuts")
    # FCF/share CAGR over available years (usually 4)
    o, c = ycol(acf, ["Operating Cash Flow"]), ycol(acf, ["Capital Expenditure"])
    s = ycol(ainc, ["Diluted Average Shares"])
    if o is not None and c is not None and s is not None:
        pts = []
        for col in o.index:
            try:
                ov, cv, sv = float(o[col]), float(c[col]), float(s[col])
                if sv == sv and ov == ov and cv == cv and sv > 0:
                    pts.append((col, (ov + cv) / sv))
            except Exception:
                pass
        pts.sort()
        if len(pts) >= 3:
            row.fcfps_cagr = cagr(pts[-1][1], pts[0][1], len(pts) - 1)
            row.caveats.append(f"FCF/share CAGR over {len(pts) - 1}y only")
    evaluate(row, cut5)
    return row


def fill_ratios(row, fcf, ocf, divpaid, debt, cash, mcap, bb, iss, ni, assets, equity):
    row._fcf, row._ocf, row._ni, row._div, row._equity = fcf, ocf, ni, divpaid, equity
    if divpaid is not None and fcf and fcf > 0:
        row.payout = divpaid / fcf
    elif fcf is not None and fcf <= 0:
        row.payout = None
        row.caveats.append("FCF TTM negative")
    if mcap is not None and fcf and fcf > 0:
        ev = mcap + (debt or 0) - (cash or 0)
        row.ev_fcf = ev / fcf
    if debt and debt > 0 and ocf is not None:
        row.ocf_debt = ocf / debt
    elif debt == 0 or debt is None:
        row.ocf_debt = math.inf
    if mcap and row.yld is not None:
        nb = ((bb or 0) - (iss or 0)) / mcap
        row.shy = row.yld + max(nb, 0) if nb > 0 else row.yld
    if ni is not None and assets:
        row.roa = ni / assets


# ================================================================ evaluation (sections 1-3, D4)
def chk(code, value, limit, higher_is_better=True, strict=True):
    if value is None:
        return Check(code, None, note="n/a")
    if value == math.inf:
        return Check(code, True)
    ok = (value > limit if strict else value >= limit) if higher_is_better else (
        value < limit if strict else value <= limit)
    near = abs(value - limit) <= abs(limit) * NEAR if limit else False
    return Check(code, ok, near)


def evaluate(row: Row, cut5):
    y = row.yld or 0.0
    shy = row.shy or y
    dividend_checks_a, dividend_checks_b, ratio_checks = [], [], []
    kind = row.kind

    # ---- ratio tests (adapted per business type)
    if kind in ("bank", "insurer"):
        row.caveats = [c for c in row.caveats if not c.startswith(("capex tag", "FCF TTM negative"))]
        ep = row._div / row._ni if getattr(row, "_div", None) and getattr(row, "_ni", None) and row._ni > 0 else None
        ratio_checks.append(chk("payout/earnings<=60%", ep, 0.60, False, False))
        roe = row._ni / row._equity if getattr(row, "_ni", None) and getattr(row, "_equity", None) else None
        row.caveats.append(f"{kind}: adapted tests; earnings payout {pct(ep, 0)}, ROE {pct(roe, 0)}; "
                           "check CET1/solvency and NPL trend manually")
        row.payout, row.ev_fcf, row.ocf_debt = ep, None, None
    elif kind == "reit":
        op = row._div / row._ocf if getattr(row, "_div", None) and getattr(row, "_ocf", None) else None
        ratio_checks.append(chk("OCF payout<100%", op, 1.0, False))
        ratio_checks.append(chk("C3 OCF/debt>0.1", row.ocf_debt, C_OCFDEBT))
        row.caveats.append(f"REIT: adapted tests; payout vs OCF {pct(op, 0)} (AFFO not in filings)")
        row.payout, row.ev_fcf = op, None
    elif kind == "fund":
        row.caveats.append("fund/ETF: judge distribution record and holdings, ratios not applicable")
        row.payout = row.ev_fcf = row.ocf_debt = None
    else:
        ratio_checks.append(chk("C2 EV/FCF<34", row.ev_fcf, C_EVFCF, False))
        ratio_checks.append(chk("C3 OCF/debt>0.1", row.ocf_debt, C_OCFDEBT))

    # ---- dividend tests
    cut = Check("C5 no cut in 5y", None if cut5 is None else not cut5)
    decel = None
    if row.last_raise is not None and row.div_cagr5:
        decel = row.last_raise < row.div_cagr5 / 2
        if decel:
            row.caveats.append("C6 decelerating: latest raise < half of 5y CAGR")
    if row.last_raise is not None and 0 <= row.last_raise < TOKEN_RAISE:
        row.caveats.append(f"token raise ({pct(row.last_raise)})")

    dividend_checks_a = [chk("A2 raises>=5", row.raises, A_RAISES, True, False),
                         chk("A3 CAGR>=3%", row.div_cagr5, A_CAGR, True, False), cut]
    yoc = y * (1 + row.div_cagr5) ** 5 if row.div_cagr5 is not None else None
    dividend_checks_b = [chk("B2 raises>=10", row.raises, B_RAISES, True, False),
                         chk("B3 CAGR>=7%", row.div_cagr5, B_CAGR, True, False),
                         chk("B3 last raise>=5%", row.last_raise, B_LAST, True, False),
                         chk("B4 YoC>=2%", yoc, B_YOC, True, False), cut]
    if row.raises_capped and row.raises is not None:
        # history limited by data, so streak is a lower bound: do not fail on it if it is long
        for c in dividend_checks_a + dividend_checks_b:
            if c.code.startswith(("A2", "B2")) and c.ok is False:
                c.note = "history limited by data"

    # Tier A
    a_yield = chk("A1 yield>2%", max(y, shy), A_YIELD)
    a_ratios = ratio_checks + ([] if kind in ("bank", "insurer", "reit", "fund") else
                               [chk("C1 FCF payout<100%", row.payout, C_PAYOUT_A, False)])
    # Tier B
    b_yield = Check("B1 yield 1-2%", B_YIELD_MIN <= y <= A_YIELD, near=abs(y - B_YIELD_MIN) <= B_YIELD_MIN * NEAR)
    b_ratios = ratio_checks + ([] if kind in ("bank", "insurer", "reit", "fund") else
                               [chk("B5/C1 FCF payout<60%", row.payout, B_PAYOUT, False)]) + \
        [chk("B6 FCF/sh CAGR>=5%", row.fcfps_cagr, B_FCFPS, True, False)] if kind != "fund" else []

    def status(checks):
        hard = [c for c in checks if c.ok is False and not c.near]
        soft = [c for c in checks if c.ok is False and c.near]
        unknown = [c for c in checks if c.ok is None]
        near_pass = [c for c in checks if c.ok and c.near]
        return hard, soft, unknown, near_pass

    candidates = []
    if a_yield.ok or a_yield.near:
        candidates.append(("A", [a_yield], a_ratios, dividend_checks_a))
    if b_yield.ok or (y >= B_YIELD_MIN * (1 - NEAR) and y <= A_YIELD):
        candidates.append(("B", [b_yield], b_ratios, dividend_checks_b))
    if not candidates:
        row.tier = "-"
        row.group = "Fail"
        row.checks = [a_yield]
        row.caveats.insert(0, f"yield {pct(y)} below 1%")
        return

    best = None
    for tier, yc, rc, dc in candidates:
        h_r, s_r, u_r, n_r = status(yc + rc)
        h_d, s_d, u_d, n_d = status(dc)
        if h_r or h_d:
            grp = "Pass ratios but fail dividend rule" if not h_r else "Fail"
        elif s_r or s_d or u_r or u_d or n_r or n_d:
            grp = "Borderline"
        else:
            grp = f"Pass Tier {tier}"
        rank = GROUPS.index(grp)
        if best is None or rank < best[0]:
            best = (rank, tier, grp, yc + rc + dc)
    _, row.tier, row.group, row.checks = best
    fails = [c.code + (" (near)" if c.near else "") for c in row.checks if c.ok is False]
    unknown = [c.code for c in row.checks if c.ok is None]
    nears = [c.code for c in row.checks if c.ok and c.near]
    if fails:
        row.caveats.insert(0, "fails: " + ", ".join(fails))
    if nears:
        row.caveats.insert(0, "borderline: " + ", ".join(nears))
    if unknown:
        row.caveats.insert(0, "not computable: " + ", ".join(unknown))
    if row.group.startswith("Pass") and row.payout and row.tier == "A" and row.payout > C_PAYOUT_A_IDEAL \
            and kind == "company":
        row.caveats.append("FCF payout above ideal 75%")
    if row.unverified and row.group.startswith("Pass Tier"):
        row.group = "Borderline"
        row.caveats.insert(0, f"UNVERIFIED (Tier {row.tier} on aggregator data, not a clean pass)")
    # net yield after unrecoverable WHT for C/D
    w = WHT.get(row.country)
    if w and w[0] in ("C", "D") and row.yld is not None:
        lost = w[1] if w[2] is None else max(w[1] - w[2], 0)
        row.net_yield = row.yld * (1 - lost)


# ================================================================ output (section 8)
GROUPS = ["Pass Tier A", "Pass Tier B", "Borderline", "Pass ratios but fail dividend rule", "Fail"]


def fmt_row(r: Row) -> list[str]:
    t = "~" if r.source in ("[Web]", "[Aggregator]") else ""
    ev = "n/a" if r.ev_fcf is None else f"{t}{r.ev_fcf:.1f}"
    od = "n/a" if r.ocf_debt is None else ("no debt" if r.ocf_debt == math.inf else f"{t}{r.ocf_debt:.2f}")
    raises = "n/a" if r.raises is None else (f"≥{r.raises}" if r.raises_capped else str(r.raises))
    yld = pct(r.yld)
    if r.net_yield is not None:
        yld += f" (net {pct(r.net_yield)})"
    if r.shy and r.yld and r.shy - r.yld > 0.001:
        yld += f" +bb {pct(r.shy - r.yld)}"
    name = r.ticker + (" UNVERIFIED" if r.unverified else "")
    return [name, f"{r.country} ({r.wht})", r.tier, yld, ("n/a" if r.payout is None else t + pct(r.payout, 0)),
            ev, od, ("n/a" if r.div_cagr5 is None else t + pct(r.div_cagr5)), raises, r.source] + \
        ([pct(r.momentum)] if r.momentum is not None else [])


def render(rows: list[Row], momentum: bool) -> str:
    edgar = [r.ticker for r in rows if r.source == "[EDGAR]" and not r.error]
    web = [r.ticker for r in rows if r.source == "[Web]" and not r.error]
    off = [r.ticker for r in rows if r.source == "[Official]" and not r.error]
    pdates = sorted({str(r.price_date) for r in rows if r.price_date})
    lines = []
    parts = []
    if edgar:
        parts.append(f"EDGAR XBRL for {', '.join(edgar)}")
    if off:
        parts.append(f"official company reports (hand-entered, Level 1) for {', '.join(off)}")
    if web:
        parts.append(f"Yahoo Finance (aggregator/web, LESS RELIABLE THAN EDGAR, UNVERIFIED) for {', '.join(web)}")
    parts.append(f"prices, dividend payments and FX from Yahoo Finance ({', '.join(pdates) or 'n/a'})")
    lines.append("Sources: " + "; ".join(parts) + ".")
    lines.append("")
    hdr = ["Stock", "Country (WHT)", "Tier", "Yield", "FCF payout", "EV/FCF", "OCF/Debt", "5Y div CAGR",
           "Raises", "Source"] + (["Momentum"] if momentum else [])
    for g in GROUPS:
        grp = [r for r in rows if r.group == g and not r.error]
        if not grp:
            continue
        lines.append(f"### {g}")
        lines.append("| " + " | ".join(hdr) + " |")
        lines.append("|" + "---|" * len(hdr))
        for r in sorted(grp, key=lambda r: -(r.yld or 0)):
            lines.append("| " + " | ".join(fmt_row(r)) + " |")
        lines.append("")
        for r in grp:
            if r.caveats:
                lines.append(f"- **{r.ticker}** ({r.name}, {r.kind}): " + "; ".join(dict.fromkeys(r.caveats)))
        lines.append("")
    errs = [r for r in rows if r.error]
    if errs:
        lines.append("### Not screened")
        for r in errs:
            lines.append(f"- **{r.ticker}**: {r.error}")
        lines.append("")
    lines.append("WHT rating per v4 section 5 (information only). Net yield shown for C/D = yield after the "
                 "part of foreign tax that is lost if not reclaimed. Verify rates with ESTV DA-1 list.")
    lines.append("~ = aggregator/web number. Raises '≥n' = streak covers all available data. "
                 "Not financial advice; check the filings before acting.")
    return "\n".join(lines)


def write_csv(rows: list[Row], path: str):
    cols = ["ticker", "name", "country", "wht", "kind", "group", "tier", "source", "unverified", "yld", "shy",
            "net_yield", "payout", "ev_fcf", "ocf_debt", "div_cagr5", "last_raise", "raises", "fcfps_cagr", "roa",
            "momentum", "price", "price_ccy", "price_date", "data_date", "caveats", "error"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            vals = []
            for c in cols:
                v = getattr(r, c)
                if c == "caveats":
                    v = " | ".join(dict.fromkeys(v))
                if isinstance(v, float) and v == math.inf:
                    v = "inf"
                vals.append(v)
            w.writerow(vals)


def write_json(rows: list[Row], path: str):
    out = []
    for r in rows:
        dct = {c: getattr(r, c) for c in ["ticker", "name", "country", "wht", "kind", "group", "tier", "source",
                                         "unverified", "yld", "shy", "net_yield", "payout", "ev_fcf", "ocf_debt",
                                         "div_cagr5", "last_raise", "raises", "raises_capped", "fcfps_cagr", "roa",
                                         "momentum", "price", "price_ccy", "error"]}
        if dct["ocf_debt"] == math.inf:
            dct["ocf_debt"] = "no debt"
        dct["price_date"] = str(r.price_date) if r.price_date else None
        dct["data_date"] = str(r.data_date) if r.data_date else None
        dct["caveats"] = list(dict.fromkeys(r.caveats))
        dct["prov"] = r.prov + [dict(what="Quellensteuer-Rating", source="Tabelle v4 Abschnitt 5",
                                     doc="vor Gebrauch mit ESTV-Liste DA-1 prüfen", asof="17.12.2026",
                                     url="https://www.estv.admin.ch")]
        dct["checks"] = [{"code": c.code, "ok": c.ok, "near": c.near, "note": c.note} for c in r.checks]
        out.append(dct)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"date": TODAY.isoformat(), "sources": render(rows, False).split("\n")[0], "rows": out},
                  fh, ensure_ascii=False, indent=1)


def main(argv=None):
    global SEC_UA
    ap = argparse.ArgumentParser(description="Dividend growth screener (filters v4)")
    ap.add_argument("tickers", nargs="*", help="Yahoo-style tickers, e.g. AAPL KO NESN.SW ULVR.L")
    ap.add_argument("-f", "--file", help="text file with one ticker per line (or comma separated)")
    ap.add_argument("-o", "--out", default=".", help="output folder for report .md and .csv")
    ap.add_argument("--momentum", action="store_true", help="add momentum score (D7)")
    ap.add_argument("--ua", help="User-Agent for SEC (e.g. 'Name email@domain')")
    a = ap.parse_args(argv)
    if a.ua:
        SEC_UA = a.ua
    tickers = list(a.tickers)
    if a.file:
        with open(a.file, encoding="utf-8") as fh:
            for line in fh:
                line = line.split("#")[0]
                tickers += [t.strip() for t in line.replace(";", ",").split(",") if t.strip()]
    tickers = list(dict.fromkeys(t.upper() if "." not in t else t.split(".")[0].upper() + "." +
                                 t.split(".")[1].upper() for t in tickers))
    if not tickers:
        ap.error("no tickers given")
    try:
        secmap = sec_ticker_map()
    except Exception as e:
        print(f"WARNING: SEC ticker list not reachable ({e}); all names use Yahoo data", file=sys.stderr)
        secmap = {}
    rows = []
    for t in tickers:
        print(f"screening {t} ...", file=sys.stderr)
        try:
            rows.append(screen(t, secmap, a.momentum))
        except Exception as e:
            rows.append(Row(ticker=t, error=f"{type(e).__name__}: {e}"))
    report = render(rows, a.momentum)
    os.makedirs(a.out, exist_ok=True)
    stamp = TODAY.isoformat()
    md = os.path.join(a.out, f"dividend_screen_{stamp}.md")
    with open(md, "w", encoding="utf-8") as fh:
        fh.write(f"# Dividend growth screen {stamp}\n\n" + report + "\n")
    write_csv(rows, os.path.join(a.out, f"dividend_screen_{stamp}.csv"))
    write_json(rows, os.path.join(a.out, f"dividend_screen_{stamp}.json"))
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(report)
    print(f"\nSaved: {md} (+ .csv)", file=sys.stderr)


if __name__ == "__main__":
    main()
