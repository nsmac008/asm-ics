#!/usr/bin/env python3
"""Compare the six public feeds with the exact validated build files."""
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.parse import quote

PAGES = "https://nsmac008.github.io/asm-ics/"
expected = json.loads(os.environ["EXPECTED_FEED_HASHES"])
run_id = os.environ["GITHUB_RUN_ID"]
files = {}
for attempt in range(6):
    try:
        files = {}
        for name, digest in expected.items():
            request = Request(PAGES + name + "?verify=" + quote(run_id) + "-" + str(attempt),
                              headers={"User-Agent": "ASM-calendar-deployment-check", "Cache-Control": "no-cache"})
            with urlopen(request, timeout=20) as response:
                content = response.read()
            if hashlib.sha256(content).hexdigest() != digest:
                raise ValueError(f"{name}: published bytes do not yet match validated build")
            files[name] = content.decode("utf-8")
        break
    except Exception as exc:
        print(f"Public feed check attempt {attempt + 1}: {exc}", flush=True)
        if attempt == 5:
            raise
        time.sleep(10)

for name in sorted(files):
    print(f"PUBLIC OK {name} sha256={expected[name]}")

combined = json.loads(files["asm_calendar.json"])
counts = {}
for name, venue, prefix in [("asm_warmemorial", "war", "War Memorial: "),
                            ("oncenter_crousehinds", "crouse", "Oncenter: ")]:
    feed = json.loads(files[name + ".json"])
    assert feed == combined["venues"][venue]
    assert feed["venue"] == venue and feed["events"]
    assert feed["generatedAt"] == combined["generatedAt"]
    generated = datetime.fromisoformat(feed["generatedAt"].replace("Z", "+00:00"))
    assert 0 <= (datetime.now(timezone.utc) - generated).total_seconds() < 3600
    events = feed["events"]
    assert len(events) == len({e["sourceId"] for e in events})
    assert len(events) == len({(e["title"], e["start"]) for e in events})
    assert all(e["title"].startswith(prefix) and e["location"] and e["start"] < e["end"] for e in events)
    print(f"PUBLIC SNAPSHOT {venue} {len(events)} generatedAt={feed['generatedAt']} sourceMode={feed['sourceMode']} allowDeletes={feed['allowDeletes']}")
    for e in events:
        print(f"PUBLIC EVENT {venue} {e['start']} {e['title']}")
    ics = files[name + ".ics"]
    counts[venue] = len(re.findall(r"(?m)^BEGIN:VEVENT\r?$", ics))
    assert counts[venue] >= len(events)
    print(f"PUBLIC ICS {name} {counts[venue]} events")
assert len(re.findall(r"(?m)^BEGIN:VEVENT\r?$", files["asm_calendar.ics"])) == sum(counts.values())
print("All public feeds match validated build.")
