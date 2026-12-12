#!/usr/bin/env python3
"""Publish venue-specific ICS and normalized snapshots for direct Calendar sync.

The public venue location schedule is the primary source. Fall back to the
previously deployed detail-page scraper if the schedule table cannot be read.
Never replace a good deployment with an empty or dramatically reduced feed.
"""
import hashlib
import json
import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse, parse_qs

from bs4 import BeautifulSoup
from dateutil import parser as dtparse

import tm_venue_to_ics as old

TZ = old.TZ
BASE = old.BASE
VENUES = old.VENUES
CRUNCH_URL = "https://syracusecrunch.com/sports/mens-ice-hockey/schedule"
PAGES = "https://nsmac008.github.io/asm-ics/"
NAMES = {"war": "War Memorial (Synced)", "crouse": "Oncenter (Synced)"}
JSON_FILES = {"war": "asm_warmemorial.json", "crouse": "oncenter_crousehinds.json"}
MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE = MONTH + r"\.?\s+\d{1,2},?\s+20\d{2}"
DATE_RE = re.compile(r"\b" + DATE, re.I)
SHOW_RE = re.compile(r"\b(?P<date>" + DATE + r")\s*(?:[-–—|]\s*)?(?P<time>\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)\b", re.I)
GAME_RE = re.compile(r"\b(?P<month>" + MONTH + r")\.?\s+(?P<day>\d{1,2})\s*(?:\([A-Za-z]{3,9}\))?\s*(?P<time>\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)\b", re.I)


def norm_title(value):
    s = unicodedata.normalize("NFKD", value.casefold())
    return "".join(c for c in s if c.isalnum() and not unicodedata.combining(c))


def performance_key(e):
    return e["venue"], norm_title(e["title"]), e["start"].astimezone(timezone.utc).isoformat()


def source_id(e):
    return "asm-" + hashlib.sha256("|".join(performance_key(e)).encode()).hexdigest()


def unique(events):
    out = {}
    for e in events:
        out.setdefault(performance_key(e), e)
    return sorted(out.values(), key=lambda e: (e["start"], e["venue"], e["title"]))


def parse_showtimes(text, cutoff):
    matches = list(SHOW_RE.finditer(text))
    # A date without a corresponding start time is not safe to silently drop.
    if len(matches) < len(DATE_RE.findall(text)):
        raise ValueError("A schedule date did not have a readable start time")
    starts = []
    for m in matches:
        date = m.group("date")
        time = m.group("time").replace(".", "")
        start = dtparse.parse(date + " " + time).replace(tzinfo=TZ)
        if start >= cutoff:
            starts.append(start)
    return sorted(set(starts))


def parse_location_table(html, venue, cutoff):
    soup = BeautifulSoup(html, "html.parser")
    candidates = []
    for table in soup.find_all("table"):
        rows = []
        for tr in table.find_all("tr"):
            cells = tr.find_all("td", recursive=False)
            if len(cells) < 2:
                continue
            a = next((a for a in cells[0].find_all("a", href=True)
                      if old.normalize_event_url(a["href"])), None)
            if not a:
                continue
            title = a.get_text(" ", strip=True) or cells[0].get_text(" ", strip=True)
            url = old.normalize_event_url(a["href"])
            details = " ".join(c.get_text(" ", strip=True) for c in cells[1:])
            rows.append((title, url, details))
        if rows:
            candidates.append(rows)
    if not candidates:
        raise ValueError("No recognizable venue schedule table")
    rows = max(candidates, key=len)
    events = []
    for title, url, details in rows:
        if not title or re.search(r"\b(cancelled|canceled|postponed)\b", title, re.I):
            continue
        if not DATE_RE.search(details):
            # The venue table also lists archived and undated events.
            continue
        try:
            starts = parse_showtimes(details, cutoff)
        except ValueError as exc:
            raise ValueError(f'{title} ({url}): {exc}') from exc
        events.extend(old.make_events(url, title, venue, starts))
    events = unique(events)
    if not events:
        raise ValueError("Venue schedule contains no current performances")
    return events


def parse_ticket_calendar_links(html, cutoff):
    """Use the venue's explicit per-performance Google Calendar start links.
    
    The detail page's free text also contains door times; never treat those as
    separate performances when the official calendar links are available.
    """
    soup = BeautifulSoup(html, "html.parser")
    starts = set()
    found = False
    for link in soup.find_all("a", href=True):
        url = urlparse(urljoin(BASE, link["href"]))
        if url.scheme != "https" or url.hostname not in ("www.google.com", "calendar.google.com", "google.com"):
            continue
        if url.path not in ("/calendar/render", "/calendar/event"):
            continue
        params = parse_qs(url.query)
        if params.get("action", [""])[0].upper() != "TEMPLATE":
            continue
        if "dates" not in params:
            continue
        found = True
        value = params["dates"][0].split("/")[0]
        if not re.fullmatch(r"\d{8}T\d{6}Z", value):
            raise ValueError("Official calendar link lacks an explicit UTC start")
        start = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(TZ)
        if start >= cutoff:
            starts.add(start)
    return sorted(starts) if found else None


def parse_detail(url, venue, cutoff):
    try:
        html = old.fetch(url)
    except Exception as exc:
        print(f"WARN detail fetch {url}: {exc}; using legacy fallback")
        return old.parse_event_detail(url, venue)
    title = old.title_from_html(html)
    if title and re.search(r"\b(cancelled|canceled|postponed)\b", title, re.I):
        return []
    if title:
        starts = parse_ticket_calendar_links(html, cutoff)
        if starts is not None:
            print(f"{venue}: explicit ticket calendar links {url} -> {len(starts)} start(s)")
            return old.make_events(url, title, venue, starts)
    # Preserve legacy coverage for pages without explicit ticket calendar links.
    if title:
        starts = old.parse_performances(old.page_text(html))
        if starts:
            return old.make_events(url, title, venue, starts)
    return old.parse_event_detail(url, venue)


def venue_events(venue, cutoff):
    page = VENUES[venue]["page"]
    html = None
    try:
        html = old.fetch(page)
        events = parse_location_table(html, venue, cutoff)
        print(f"{venue}: official schedule table -> {len(events)} performance(s)")
        return events, "location-table"
    except Exception as exc:
        print(f"WARN {venue} schedule table: {exc}; using detail-page fallback")
    links = old.event_links_from_location_html(html) if html else []
    if not links:
        links = old.event_links_from_location_mirror(old.fetch_mirror(page))
    if not links:
        raise RuntimeError(f"No event links for {venue}")
    events = []
    for url in links:
        found = parse_detail(url, venue, cutoff)
        if found:
            print(f"{venue}: {url} -> {len(found)} performance(s)")
        events.extend(found)
    events = unique([e for e in events if e["start"] >= cutoff])
    if not events:
        raise RuntimeError(f"Detail fallback produced zero performances for {venue}")
    print(f"{venue}: detail fallback -> {len(events)} performance(s)")
    return events, "detail-fallback"


def parse_crunch_cards(html, cutoff):
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find(["h1", "h2"], string=re.compile(r"20\d{2}[-–]\d{2}"))
    season_match = re.search(r"(20\d{2})[-–](\d{2})\s+Syracuse Crunch Schedule",
                             soup.get_text(" ", strip=True), re.I)
    if not season_match and heading:
        season_match = re.search(r"(20\d{2})[-–](\d{2})", heading.get_text(" ", strip=True))
    if not season_match:
        raise ValueError("Could not determine hockey season from schedule")
    first_year = int(season_match.group(1))
    cards = soup.select("li.sidearm-schedule-game, div.sidearm-schedule-game")
    events = []
    for card in cards:
        text = " ".join(card.stripped_strings)
        if "upstate medical university arena" not in text.casefold():
            continue
        opp = card.select_one(".sidearm-schedule-game-opponent-name")
        if not opp:
            continue
        m = GAME_RE.search(text)
        if not m:
            continue
        month = m.group("month")
        month_num = dtparse.parse(month + " 1 2000").month
        year = first_year if month_num >= 7 else first_year + 1
        start = dtparse.parse(f"{month} {m.group('day')} {year} {m.group('time').replace('.', '')}").replace(tzinfo=TZ)
        if start < cutoff:
            continue
        name = opp.get_text(" ", strip=True)
        if not name or re.search(r"\b(cancelled|canceled|postponed)\b", text, re.I):
            continue
        title = name if name.casefold().startswith("syracuse crunch") else "Syracuse Crunch vs. " + name
        events.extend(old.make_events(CRUNCH_URL, title, "war", [start]))
    return unique(events)


def supplement_crunch(war, cutoff):
    try:
        extras = parse_crunch_cards(old.fetch(CRUNCH_URL), cutoff)
        print(f"Crunch schedule: {len(extras)} home games parsed")
    except Exception as exc:
        print(f"WARN Crunch supplement unavailable: {exc}")
        return war
    # The venue schedule is authoritative for a game already listed that day;
    # a discrepancy is logged instead of creating a duplicate at another time.
    days = {e["start"].date(): e for e in war if "syracuse crunch" in e["title"].casefold()}
    additions = []
    for e in extras:
        existing = days.get(e["start"].date())
        if existing:
            if performance_key(existing) != performance_key(e):
                print(f"WARN Crunch source disagreement {e['start'].date()}: keeping venue listing")
            continue
        additions.append(e)
        days[e["start"].date()] = e
    print(f"Crunch supplement added {len(additions)} home games")
    return unique(war + additions)


def previous_counts(today):
    counts = {"war": 0, "crouse": 0}
    try:
        text = old.fetch(PAGES + "asm_calendar.ics")
        if "BEGIN:VCALENDAR" not in text or "END:VCALENDAR" not in text:
            raise ValueError("Previous feed is not iCalendar")
        for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
            summary = re.search(r"(?m)^SUMMARY:(.+)", block)
            start = re.search(r"(?m)^DTSTART:(\d{8}T\d{6}Z)", block)
            if not summary or not start:
                continue
            date = datetime.strptime(start.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(TZ).date()
            if date < today:
                continue
            for venue, cfg in VENUES.items():
                if summary.group(1).startswith(cfg["prefix"]):
                    counts[venue] += 1
        print(f"Previous still-upcoming performances: {counts}")
        return counts, True
    except Exception as exc:
        print(f"WARN previous deployment comparison unavailable: {exc}")
        return counts, False


def snapshot(venue, events, now, source_mode, can_compare):
    today = now.astimezone(TZ).date()
    records = []
    for e in events:
        if e["start"].date() < today:
            continue
        records.append({
            "sourceId": source_id(e),
            "title": VENUES[venue]["prefix"] + e["title"],
            "start": e["start"].isoformat(timespec="seconds"),
            "end": e["end"].isoformat(timespec="seconds"),
            "allDay": False,
            "location": e["location"],
            "url": e["url"],
            "description": "End time is an estimated three-hour planning window.",
        })
    if not records or len({r["sourceId"] for r in records}) != len(records):
        raise ValueError(f"Empty or duplicate {venue} JSON snapshot")
    return {
        "schemaVersion": 1,
        "source": "syracuse-venues",
        "venue": venue,
        "timeZone": "America/New_York",
        "generatedAt": now.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "coverageStart": today.isoformat(),
        "coverageEndExclusive": (max(e["start"].date() for e in events) + timedelta(days=1)).isoformat(),
        "sourceMode": source_mode,
        # Deletion is also separately disabled by default in Apps Script.
        "allowDeletes": source_mode == "location-table" and can_compare,
        "events": records,
    }


def main():
    now = datetime.now(timezone.utc)
    local = now.astimezone(TZ)
    cutoff = local - timedelta(days=2)
    previous, can_compare = previous_counts(local.date())
    by_venue = {}
    modes = {}
    for venue in VENUES:
        by_venue[venue], modes[venue] = venue_events(venue, cutoff)
    by_venue["war"] = supplement_crunch(by_venue["war"], cutoff)
    snapshots = {}
    for venue, events in by_venue.items():
        current = sum(e["start"].date() >= local.date() for e in events)
        if current < 1:
            raise RuntimeError(f"No upcoming events for {venue}")
        if previous[venue] >= 6 and current < math.ceil(previous[venue] * .75):
            raise RuntimeError(f"{venue} upcoming count fell from {previous[venue]} to {current}; refusing deployment")
        snapshots[venue] = snapshot(venue, events, now, modes[venue], can_compare)
        print(f"VALIDATED {venue}: {current} upcoming performances; {modes[venue]}")
    all_events = unique(by_venue["war"] + by_venue["crouse"])
    for venue, events in by_venue.items():
        old.write(VENUES[venue]["outfile"], old.build_ics(events, VENUES[venue]["name"], VENUES[venue]["prefix"]))
        old.write("public/" + JSON_FILES[venue], json.dumps(snapshots[venue], ensure_ascii=False, indent=2) + "\n")
    old.write("public/asm_calendar.ics", old.build_ics(all_events, "ASM Syracuse — Venue Feed"))
    old.write("public/asm_calendar.json", json.dumps({
        "schemaVersion": 1, "source": "syracuse-venues", "timeZone": "America/New_York",
        "generatedAt": snapshots["war"]["generatedAt"],
        "venues": snapshots,
    }, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
