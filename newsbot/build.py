"""Build the daily news site.

    python -m newsbot.build --site-dir site            # latest trading day
    python -m newsbot.build --site-dir site --date 2026-10-27 --force
"""

import argparse
import json
import logging
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from . import config, fetch, market, summarize, translate
from .trading_calendar import (
    ET, is_trading_day, latest_trading_day, news_window, previous_trading_day, session_closed,
)

log = logging.getLogger("newsbot")
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
ANALYSIS_DIR = WEB_DIR.parent / "analysis"


class Site:
    """Site directory: index.html, data/manifest.json, data/<date>.json."""

    def __init__(self, root: Path):
        self.root = root
        self.data = root / "data"
        self.data.mkdir(parents=True, exist_ok=True)

    def _read(self, name: str):
        path = self.data / name
        return json.loads(path.read_text()) if path.exists() else None

    def _write(self, name: str, obj) -> None:
        (self.data / name).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

    def has_day(self, day: date) -> bool:
        return (self.data / f"{day.isoformat()}.json").exists()

    def save_day(self, report: dict) -> None:
        self._write(f"{report['date']}.json", report)
        manifest = [m for m in (self._read("manifest.json") or []) if m["date"] != report["date"]]
        manifest.append({
            "date": report["date"],
            "headline": report.get("headline"),
            "count": sum(len(s["items"]) for s in report["sections"]),
        })
        manifest.sort(key=lambda m: m["date"], reverse=True)
        self._write("manifest.json", manifest)

    def write_static(self) -> None:
        for name in ("index.html", "robots.txt"):
            shutil.copy(WEB_DIR / name, self.root / name)
        (self.root / ".nojekyll").touch()
        out = self.root / "analysis"
        out.mkdir(exist_ok=True)
        for path in ANALYSIS_DIR.glob("*.json"):
            shutil.copy(path, out / path.name)


def build_report(day: date, prev_closes: dict[str, float] | None = None) -> dict:
    start, end = news_window(day)
    log.info("trading day %s, window %s -> %s", day, start.isoformat(), end.isoformat())
    buckets = fetch.collect(start, end)
    quotes = market.snapshot(config.MARKET_SYMBOLS, day, prev_closes)
    sectors = market.snapshot(config.SECTOR_SYMBOLS, day, prev_closes)
    tickers = sorted({t for stocks in config.COVERAGE.values() for t, _, _ in stocks})
    coverage_quotes = {q["symbol"]: q for q in market.snapshot([(t, t) for t in tickers], day, prev_closes)}
    sections, digest = summarize.summarize(day.isoformat(), buckets, quotes + sectors)
    translated = translate.translate_sections(sections)
    return {
        "date": day.isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "model": summarize.MODEL if any(s["ai"] for s in sections) else None,
        "translated": translated,
        "headline": digest["headline"] if digest else None,
        "key_points": digest["key_points"] if digest else [],
        "market": quotes,
        "sectors": sectors,
        "coverage_quotes": coverage_quotes,
        "sections": sections,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--site-dir", default="site", type=Path)
    parser.add_argument("--date", type=date.fromisoformat, help="trading day (default: latest)")
    parser.add_argument("--force", action="store_true", help="rebuild even if the day exists")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    day = args.date or latest_trading_day(datetime.now(ET))
    if not is_trading_day(day):
        log.error("%s is not an NYSE trading day", day)
        return 2
    if not session_closed(day, datetime.now(ET)):
        log.error("%s has not closed yet; building now would record intraday prices", day)
        return 2

    site = Site(args.site_dir)
    site.write_static()
    if site.has_day(day) and not args.force:
        log.info("%s already built; use --force to rebuild", day)
        return 0
    if not summarize.enabled():
        log.info("ANTHROPIC_API_KEY not set: using machine-translated headlines instead of Claude summaries")
    prev_closes = market.recorded_closes(site._read(f"{previous_trading_day(day).isoformat()}.json"))
    report = build_report(day, prev_closes)
    if not any(s["items"] for s in report["sections"]):
        log.error("no news fetched for %s; keeping the site unchanged", day)
        return 1
    site.save_day(report)
    log.info("built %s: %d stories", day, sum(len(s["items"]) for s in report["sections"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
