import unittest
from datetime import datetime, timezone
from publish_venues import TZ, parse_location_table, source_id, snapshot, unique, parse_crunch_cards

NOW = datetime(2026, 12, 12, 0, tzinfo=TZ)

class VenueTests(unittest.TestCase):
    def test_two_matinees_and_evening_dates(self):
        html = """<table><tr><th>Name</th><th>Details</th></tr>
        <tr><td><a href="/events/2026/holiday-pops">Holiday Pops</a></td><td>
        <div>Dec 19, 2026 7:30 PM</div><div>Dec 20, 2026 2:00 PM</div>
        </td></tr><tr><td><a href="/events/2027/leannemorgan">Leanne Morgan</a></td>
        <td>Feb 25, 2027 7 PM<br>Feb 26, 2027 7:00 PM</td></tr>
        <tr><td><a href="/events/2027/canceled">CANCELLED Show</a></td>
        <td>Jan 02, 2027 8 PM</td></tr></table>"""
        events = parse_location_table(html, "crouse", NOW)
        self.assertEqual(len(events), 4)
        self.assertEqual([e["start"].hour for e in events], [19,14,19,19])
        d = snapshot("crouse", events, NOW, "location-table", True)
        self.assertEqual(len(d["events"]), 4)
        self.assertTrue(d["allowDeletes"])
        self.assertEqual(d["coverageEndExclusive"], "2027-02-27")
        self.assertTrue(all(e["title"].startswith("Oncenter: ") for e in d["events"]))

    def test_multiple_shows_same_day_and_stable_ids(self):
        html = """<table><tr><td><a href="/events/2026/disney">Disney On Ice</a></td><td>
        Dec 19, 2026 11:00 AM<br>Dec 19, 2026 3:00 PM<br>Dec 19, 2026 7:00 PM
        </td></tr></table>"""
        e = parse_location_table(html, "war", NOW)
        self.assertEqual(len(e), 3)
        self.assertEqual(len({source_id(x) for x in e}), 3)
        self.assertEqual(source_id(e[0]), source_id({**e[0], "url": "https://www.syrvenues.com/events/2026/changed"}))
        self.assertEqual(len(unique(e + e)), 3)
        self.assertFalse(snapshot("war", e, NOW, "detail-fallback", True)["allowDeletes"])

    def test_unreadable_date_rejected(self):
        html = """<table><tr><td><a href="/events/2027/event">Example</a></td>
        <td>Jan 22, 2027 7:00 PM<br>Jan 23, 2027 TBD</td></tr></table>"""
        with self.assertRaises(ValueError):
            parse_location_table(html, "war", NOW)

    def test_crunch_season_and_away_exclusion(self):
        html = """<h1>2026-27 Syracuse Crunch Schedule</h1>
        <li class="sidearm-schedule-game">Jan 2 (Sat) 5 p.m. vs
        <span class="sidearm-schedule-game-opponent-name">Lehigh Valley Phantoms</span>
        Upstate Medical University Arena</li>
        <li class="sidearm-schedule-game">Jan 3 (Sun) 5 p.m. at
        <span class="sidearm-schedule-game-opponent-name">Other</span>Other Arena</li>"""
        e = parse_crunch_cards(html, NOW)
        self.assertEqual(len(e), 1)
        self.assertEqual(e[0]["start"].year, 2027)

if __name__ == "__main__":
    unittest.main()
