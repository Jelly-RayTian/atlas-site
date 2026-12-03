#!/usr/bin/env python3
"""Publish metadata and original links from the companies' own announcement feeds."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

FEEDS = (
    ("nvidia", "NVIDIA", "https://nvidianews.nvidia.com/releases.xml",
     {"nvidianews.nvidia.com", "blogs.nvidia.com", "investor.nvidia.com", "www.nvidia.com"}),
    ("apple", "Apple", "https://www.apple.com/newsroom/rss-feed.rss", {"www.apple.com"}),
    ("openai", "OpenAI", "https://openai.com/news/rss.xml", {"openai.com", "www.openai.com"}),
)
OUTPUT = Path("data/disclosures.json")
ATOM = "{http://www.w3.org/2005/Atom}"
BODY_LIMIT = 8 * 1024 * 1024
TWSE_REVENUE = "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"


def articles_from_feed(body, hosts):
    root = ET.fromstring(body)
    records = {}
    if root.tag == ATOM + "feed":
        entries = []
        for item in root.findall(ATOM + "entry"):
            link = next((node.get("href", "") for node in item.findall(ATOM + "link")
                         if node.get("rel", "alternate") == "alternate"), "")
            timestamp = item.findtext(ATOM + "published") or item.findtext(ATOM + "updated")
            entries.append((item.findtext(ATOM + "title"), link, timestamp, True))
    else:
        entries = [(item.findtext("title"), item.findtext("link"), item.findtext("pubDate"), False)
                   for item in root.findall("./channel/item")]

    for title, link, date, atom in entries:
        if not title or not link or not date:
            continue
        title = " ".join(title.split())
        link = link.strip()
        url = urlsplit(link)
        if not title or url.scheme != "https" or url.hostname not in hosts or url.username or url.password:
            continue
        try:
            stamp = datetime.fromisoformat(date.replace("Z", "+00:00")) if atom else parsedate_to_datetime(date)
        except ValueError:
            continue
        records.setdefault(link, (stamp.date(), title, link))

    if not records:
        raise ValueError("No valid, dated publisher links in the feed")
    newest = sorted(records.values(), key=lambda item: item[0], reverse=True)
    return [{"title": title, "date": date.isoformat(), "url": link} for date, title, link in newest[:12]]


def fetch_feed(url):
    request = Request(url, headers={"User-Agent": "Atlas by Quantica (https://jelly-raytian.github.io/atlas-site/)"})
    with urlopen(request, timeout=18) as response:
        body = response.read(BODY_LIMIT + 1)
    if len(body) > BODY_LIMIT:
        raise ValueError("Publisher response exceeds the feed limit")
    return body


def checked_time():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def tsmc_monthly_revenue():
    rows = json.loads(fetch_feed(TWSE_REVENUE))
    row = next((row for row in rows if row.get("公司代號", "").strip() == "2330"), None)
    if not row:
        raise ValueError("TSMC company code 2330 is missing")
    period = row["資料年月"].strip()
    if not period.isdigit() or len(period) != 5:
        raise ValueError("Unexpected reporting period")
    year, month = int(period[:3]) + 1911, int(period[3:])
    reporting_month = datetime(year, month, 1).strftime("%Y-%m")
    # The TWSE feed reports NT$ thousands. TSMC's own report displays NT$ millions.
    thousands = int(row["營業收入-當月營收"].strip().replace(",", ""))
    yoy = Decimal(row["營業收入-去年同月增減(%)"].strip().replace(",", ""))
    if thousands <= 0 or not yoy.is_finite():
        raise ValueError("Invalid monthly revenue")
    return {"entityId": "tsmc", "publisher": "Taiwan Stock Exchange", "checkedAt": checked_time(), "articles": [],
            "monthlyRevenue": {"period": reporting_month, "amountTwd": thousands * 1000,
                               "changeYoYPercent": float(round(yoy, 2)), "url": TWSE_REVENUE}}


def main():
    previous = {}
    if OUTPUT.exists():
        previous = {source["entityId"]: source for source in json.loads(OUTPUT.read_text())["sources"]}
    current = []
    successes = 0
    for entity, publisher, url, hosts in FEEDS:
        try:
            items = articles_from_feed(fetch_feed(url), hosts)
        except (OSError, ET.ParseError, ValueError) as error:
            print(f"::warning::{publisher}: {error}")
            if entity in previous:
                current.append(previous[entity])
            continue
        successes += 1
        current.append({"entityId": entity, "publisher": publisher, "checkedAt": checked_time(), "articles": items})
        print(f"{publisher}: {len(items)} publisher links")
    try:
        current.append(tsmc_monthly_revenue())
        successes += 1
        print("Taiwan Stock Exchange: TSMC monthly revenue")
    except (OSError, InvalidOperation, TypeError, ValueError, KeyError) as error:
        print(f"::warning::Taiwan Stock Exchange: {error}")
        if "tsmc" in previous:
            current.append(previous["tsmc"])
    if not successes:
        raise SystemExit("All publisher feeds failed. The last saved release was retained.")
    OUTPUT.write_text(json.dumps({"version": 1, "sources": current}, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
