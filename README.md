# Syracuse venue calendars

Publishes current War Memorial and Oncenter Crouse Hinds Theater schedules to GitHub Pages.

## Public feeds (existing subscriptions preserved)

- [Combined iCalendar](https://nsmac008.github.io/asm-ics/asm_calendar.ics)
- [War Memorial iCalendar](https://nsmac008.github.io/asm-ics/asm_warmemorial.ics)
- [Oncenter iCalendar](https://nsmac008.github.io/asm-ics/oncenter_crousehinds.ics)
- [War Memorial JSON](https://nsmac008.github.io/asm-ics/asm_warmemorial.json)
- [Oncenter JSON](https://nsmac008.github.io/asm-ics/oncenter_crousehinds.json)
- [Combined JSON](https://nsmac008.github.io/asm-ics/asm_calendar.json)

The official venue location tables are preferred because each row lists individual performances. Detail pages are a fallback: their explicit ticket calendar links take precedence over free-text parsing so door times are not mistaken for extra shows. The official Syracuse Crunch schedule is a supplemental check. After deploying, the workflow downloads all six public feeds, matches their bytes to the validated build and logs the published performance start times. The build runs every six hours and includes a monthly keepalive commit. GitHub schedules can be delayed. Empty feeds and significant drops in future counts relative to the previous deployment block publishing. The source mode and freshness are included in the JSON. End times are estimates, using the existing three-hour planning window. Existing ICS UID calculation and prefixes are preserved. JSON IDs are based on venue, normalized title and UTC start; a rescheduled show gets a new ID, not an in-place time update.

## Direct Google Calendar sync (one-time account setup)

1. In Google Calendar, create two empty secondary calendars named exactly **War Memorial (Synced)** and **Oncenter (Synced)**, in America/New_York. In each calendar's Settings and sharing > Integrate calendar, copy the Calendar ID. Do not reuse a primary calendar or a manually populated calendar.
2. Open [Google Apps Script](https://script.google.com/) while signed into the account that owns both calendars. Create a standalone project named Syracuse Venue Direct Sync. Copy [Code.gs](apps-script/Code.gs) and [appsscript.json](apps-script/appsscript.json) into the project (enable the manifest in Project Settings). For a standard Google Cloud project, enable the Google Calendar API as needed.
3. Add script properties WAR_MEMORIAL_CALENDAR_ID and ONCENTER_CALENDAR_ID with the two IDs.
4. Run previewAsmSync and authorize access. Review both venues' create/update/delete counts. Run syncAsm, check Google Calendar against the venue sites, and run previewAsmSync again; an unchanged snapshot should produce zero creates or updates.
5. Add one time-driven trigger for syncAsm every six hours. Keep the old combined subscription unchecked to avoid duplicate displays. Keep the Landmark sync unchanged.

The script only manages events it tags as its own, verifies secondary-calendar ownership and names, validates timestamps and venue, refuses stale/empty snapshots, and uses deterministic Google event IDs and a script lock. Deletions are **off by default**. After verifying multiple good source snapshots, set ASM_ENABLE_DELETIONS to true only if you want removed/rescheduled future shows cleaned up automatically. Deletion then requires two distinct snapshots at least an hour apart, a successfully parsed location table and prior deployment comparison, and a conservative deletion cap. Past events and manually added events are retained. A fallback parse never authorizes deletion. If a date changes while deletion is disabled, review the stale event in the dedicated calendar manually. Do not enable deletion until the scraper is validated against current schedules.

## Development

Run python -m pip install -r requirements.txt, then python -m unittest discover -s tests -v and python publish_venues.py. The existing GitHub Pages workflow publishes the entire public directory only after validation.
