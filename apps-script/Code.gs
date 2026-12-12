const ASM_CONFIGS = [
  {venue: 'war', name: 'War Memorial (Synced)', prefix: 'War Memorial: ', property: 'WAR_MEMORIAL_CALENDAR_ID',
   feed: 'https://nsmac008.github.io/asm-ics/asm_warmemorial.json'},
  {venue: 'crouse', name: 'Oncenter (Synced)', prefix: 'Oncenter: ', property: 'ONCENTER_CALENDAR_ID',
   feed: 'https://nsmac008.github.io/asm-ics/oncenter_crousehinds.json'},
];
const ASM_ZONE = 'America/New_York';
const ASM_SOURCE = 'syracuse-venues';
const HOUR_MS = 60 * 60 * 1000;

function previewAsmSync() {
  return runAsmSync_(true);
}

function syncAsm() {
  return runAsmSync_(false);
}

function runAsmSync_(preview) {
  const properties = PropertiesService.getScriptProperties();
  const ids = ASM_CONFIGS.map(c => (properties.getProperty(c.property) || '').trim());
  if (ids.some(id => !id || id === 'primary') || ids[0] === ids[1]) {
    throw new Error('Set two distinct dedicated secondary calendar IDs before syncing.');
  }
  return ASM_CONFIGS.map(cfg => runVenueSync_(cfg, preview));
}

function runVenueSync_(cfg, preview) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) throw new Error('A ASM sync is already running.');
  try {
    const properties = PropertiesService.getScriptProperties();
    const calendarId = (properties.getProperty(cfg.property) || '').trim();
    if (!calendarId || calendarId === 'primary') {
      throw new Error('Set the dedicated ASM venue calendar ID.');
    }

    const now = Date.now();
    const response = UrlFetchApp.fetch(cfg.feed, {muteHttpExceptions: true});
    if (response.getResponseCode() !== 200) {
      throw new Error('ASM feed returned HTTP ' + response.getResponseCode());
    }
    const feed = JSON.parse(response.getContentText());
    const generated = validateFeed_(feed, now, cfg);
    const stateKey = 'ASM_STATE_' + digest_(calendarId);
    const state = JSON.parse(properties.getProperty(stateKey) || '{"lastGenerated":0,"missing":{}}');
    if (generated < state.lastGenerated) throw new Error('ASM feed predates the last applied snapshot.');

    const encodedId = encodeURIComponent(calendarId);
    const token = ScriptApp.getOAuthToken();
    const calendar = calendarRequest_(token, 'GET', '/users/me/calendarList/' + encodedId).data;
    if (calendar.accessRole !== 'owner' || calendar.primary || calendar.summary !== cfg.name) {
      throw new Error('Choose the correctly named secondary calendar owned by this Google account.');
    }

    const eventsPath = '/calendars/' + encodedId + '/events';
    const existing = managedEvents_(token, eventsPath);
    const desired = new Map(feed.events.map(event => [event.sourceId, event]));
    const today = Utilities.formatDate(new Date(now), ASM_ZONE, 'yyyy-MM-dd');
    const inScope = [...existing.values()].filter(event => {
      const start = event.start.date || Utilities.formatDate(new Date(event.start.dateTime), ASM_ZONE, 'yyyy-MM-dd');
      return start >= today && start >= feed.coverageStart && start < feed.coverageEndExclusive;
    });
    const absent = inScope.filter(event => !desired.has(sourceId_(event)));
    const deletionLimit = Math.max(3, Math.floor(inScope.length / 4));
    const pending = {};
    const removals = [];
    const deletionsEnabled = properties.getProperty('ASM_ENABLE_DELETIONS') === 'true' && feed.allowDeletes === true;
    if (deletionsEnabled && absent.length <= deletionLimit) {
      for (const event of absent) {
        const id = sourceId_(event);
        const firstMissing = state.missing[id] || generated;
        if (generated - firstMissing >= HOUR_MS) {
          removals.push(event);
        } else {
          pending[id] = firstMissing;
        }
      }
    }

    const totals = {
      venue: cfg.venue, preview, create: 0, update: 0, unchanged: 0,
      delete: removals.length, awaitingSecondSnapshot: Object.keys(pending).length,
      blockedDeletions: !deletionsEnabled || absent.length > deletionLimit ? absent.length : 0,
    };
    for (const [id, event] of desired) {
      const resource = eventResource_(event);
      const old = existing.get(id);
      if (!old) {
        totals.create++;
        if (!preview) insertEvent_(token, eventsPath, id, resource);
      } else if (matches_(old, resource)) {
        totals.unchanged++;
      } else {
        totals.update++;
        if (!preview) patchEvent_(token, eventsPath, old, resource);
      }
    }

    if (!preview) {
      for (const event of removals) {
        calendarRequest_(token, 'DELETE', eventsPath + '/' + encodeURIComponent(event.id) + '?sendUpdates=none',
                         null, event.etag, [404, 410]);
      }
      properties.setProperty(stateKey, JSON.stringify({lastGenerated: generated, missing: pending}));
    }
    console.log(JSON.stringify(totals));
    return totals;
  } finally {
    lock.releaseLock();
  }
}

function validateFeed_(feed, now, cfg) {
  if (!feed || feed.schemaVersion !== 1 || feed.source !== ASM_SOURCE ||
      feed.venue !== cfg.venue || feed.timeZone !== ASM_ZONE || !Array.isArray(feed.events) || !feed.events.length ||
      !validDate_(feed.coverageStart) || !validDate_(feed.coverageEndExclusive) ||
      feed.coverageStart >= feed.coverageEndExclusive) {
    throw new Error('Invalid or empty ASM snapshot.');
  }
  const generated = Date.parse(feed.generatedAt);
  if (!Number.isFinite(generated) || generated > now + 10 * 60 * 1000 ||
      now - generated > 36 * HOUR_MS) {
    throw new Error('ASM snapshot is stale or has an invalid generation time.');
  }

  const ids = new Set();
  for (const event of feed.events) {
    if (!event || typeof event.sourceId !== 'string' ||
        !/^asm-[a-f0-9]{64}$/.test(event.sourceId) ||
        ids.has(event.sourceId) || typeof event.title !== 'string' || !event.title.startsWith(cfg.prefix) ||
        typeof event.location !== 'string' || typeof event.description !== 'string' ||
        typeof event.url !== 'string' || (event.url && !/^https:\/\/(?:www\.)?(?:syrvenues\.com|syracusecrunch\.com)\//.test(event.url)) ||
        typeof event.allDay !== 'boolean') {
      throw new Error('ASM snapshot has invalid or duplicate event records.');
    }
    const validTime = event.allDay ? validDate_ : validTimestamp_;
    if (!validTime(event.start) || !validTime(event.end) || Date.parse(event.start) >= Date.parse(event.end)) {
      throw new Error('Invalid performance dates for ' + event.sourceId);
    }
    ids.add(event.sourceId);
  }
  return generated;
}

function validDate_(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const time = Date.parse(value);
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value;
}

function validTimestamp_(value) {
  return typeof value === 'string' &&
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    Utilities.formatDate(new Date(value), ASM_ZONE, "yyyy-MM-dd'T'HH:mm:ssXXX") === value;
}

function eventResource_(event) {
  const dateValue = value => event.allDay ? {date: value} : {dateTime: value, timeZone: ASM_ZONE};
  return {
    summary: event.title,
    location: event.location,
    description: [event.description, event.url && 'Venue source: ' + event.url].filter(Boolean).join('\n\n'),
    start: dateValue(event.start),
    end: dateValue(event.end),
    extendedProperties: {private: {asmSync: ASM_SOURCE, asmSourceId: event.sourceId}},
  };
}

function sourceId_(event) {
  return event.extendedProperties?.private?.asmSourceId;
}

function matches_(existing, desired) {
  const sameTime = (old, value) => value.date ? old.date === value.date :
    Date.parse(old.dateTime) === Date.parse(value.dateTime) &&
      (!old.timeZone || old.timeZone === value.timeZone);
  return existing.summary === desired.summary &&
    (existing.location || '') === desired.location &&
    (existing.description || '') === desired.description &&
    sameTime(existing.start, desired.start) && sameTime(existing.end, desired.end);
}

function managedEvents_(token, path) {
  const events = new Map();
  const filter = '?maxResults=2500&privateExtendedProperty=' +
    encodeURIComponent('asmSync=' + ASM_SOURCE);
  let pageToken;
  do {
    const page = calendarRequest_(token, 'GET', path + filter +
      (pageToken ? '&pageToken=' + encodeURIComponent(pageToken) : '')).data;
    for (const event of page.items || []) {
      if (event.status === 'cancelled') continue;
      const id = sourceId_(event);
      if (!id || events.has(id)) {
        throw new Error('Duplicate or invalid managed Calendar event. Review source ID ' + id);
      }
      if (event.extendedProperties.private.asmSync !== ASM_SOURCE || !event.etag ||
          !event.start || !event.end || event.recurringEventId || event.recurrence) {
        throw new Error('Invalid managed Calendar event for source ID ' + id);
      }
      events.set(id, event);
    }
    pageToken = page.nextPageToken;
  } while (pageToken);
  return events;
}

function insertEvent_(token, path, sourceId, resource) {
  const baseId = 'asm' + digest_(ASM_SOURCE + '/' + sourceId);
  // Google may retain deleted event IDs. Only advance after observing a tombstone.
  for (let revision = 0; revision < 10; revision++) {
    const id = revision ? baseId + 'r' + revision : baseId;
    const inserted = calendarRequest_(token, 'POST', path + '?sendUpdates=none',
                                      {...resource, id, reminders: {useDefault: false}}, null, [409]);
    if (inserted.status !== 409) return;
    const lookup = calendarRequest_(token, 'GET', path + '/' + id, null, null, [410]);
    if (lookup.status === 410 || lookup.data.status === 'cancelled') continue;
    const current = lookup.data;
    if (sourceId_(current) !== sourceId || current.extendedProperties?.private?.asmSync !== ASM_SOURCE) {
      throw new Error('Google Calendar ID collision for ' + sourceId);
    }
    if (!matches_(current, resource)) patchEvent_(token, path, current, resource);
    return;
  }
  throw new Error('Unable to restore a previously deleted ASM event ' + sourceId);
}

function patchEvent_(token, path, existing, resource) {
  if (!existing.etag) throw new Error('Missing version for managed Calendar event.');
  calendarRequest_(token, 'PATCH', path + '/' + encodeURIComponent(existing.id) + '?sendUpdates=none',
                   resource, existing.etag);
}

function digest_(value) {
  return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, value)
    .map(byte => (byte & 255).toString(16).padStart(2, '0')).join('');
}

function calendarRequest_(token, method, path, body, etag, expectedErrors = []) {
  const headers = {Authorization: 'Bearer ' + token};
  if (etag) headers['If-Match'] = etag;
  const options = {method: method.toLowerCase(), headers, muteHttpExceptions: true};
  if (body) {
    options.contentType = 'application/json';
    options.payload = JSON.stringify(body);
  }
  const response = UrlFetchApp.fetch('https://www.googleapis.com/calendar/v3' + path, options);
  const status = response.getResponseCode();
  if (expectedErrors.includes(status)) return {status};
  if (status < 200 || status >= 300) {
    throw new Error('Google Calendar ' + method + ' returned HTTP ' + status + ': ' +
                    response.getContentText().slice(0, 500));
  }
  return {status, data: status === 204 ? null : JSON.parse(response.getContentText())};
}

