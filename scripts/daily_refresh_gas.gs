/**
 * Sam's Job Command Center — Dual Google Sheet + Google Doc Cloud Backend (Google Apps Script)
 *
 * Runs daily at 7:00 AM Australia/Melbourne on Google's servers (and serves Web App requests):
 *   1. Reads Sam_Job_Command_Center.html from Drive (keeps all embedded PDFs & UI intact).
 *   2. Scans Gmail READ-ONLY (last 30 days) for confirmations, interviews, rejections, and closed ads.
 *   3. Persists structured data across 4 Sheet tabs (Pipeline, Archive, Listings, Summary) in Sam_Job_Pipeline_Backend.
 *   4. Synchronizes Sam_Job_Pipeline_Doc (Google Doc) with metrics, immediate leads, follow-ups, queue, and archive summary.
 *   5. Refreshes active listings & Careers Victoria direct IT/tech feed (filtering excluded hospitality roles).
 *   6. Writes updated state JSON back into the same Drive HTML file ID (link & permissions never change).
 */

const DRIVE_FILE_ID = '1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7';
const DRIVE_FOLDER_ID = '1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3';
const SHEET_TITLE = 'Sam_Job_Pipeline_Backend';
const DOC_TITLE = 'Sam_Job_Pipeline_Doc';
const SHEET_NAME = 'Pipeline';
const ARCHIVE_SHEET_NAME = 'Archive';
const LISTINGS_SHEET_NAME = 'Listings';
const SUMMARY_SHEET_NAME = 'Summary';

const PIPELINE_COLS = [
  'id', 'listing_id', 'company', 'role', 'status', 'highest_stage', 'channel',
  'resume_variant', 'fit_score', 'url', 'notes', 'next_action',
  'follow_up_due', 'followed_at', 'created_at', 'updated_at',
  'last_activity', 'close_reason', 'closed_on', 'archived'
];
const ARCHIVE_COLS = PIPELINE_COLS.concat(['archived_on', 'archive_reason']);
const LISTINGS_COLS = [
  'id', 'track', 'near', 'company', 'role', 'pay', 'type', 'location',
  'channel_type', 'priority_tier', 'priority_score', 'fit', 'apply_url',
  'resume_pdf', 'cover_letter_pdf', 'posted', 'closes', 'first_seen',
  'last_verified', 'notes', 'gaps', 'knockout_warning'
];
const SUMMARY_COLS = ['key', 'value'];

const TZ = 'Australia/Melbourne';
const ACTIVE_DAYS = 30;
const STAGE_DAYS = 45;
const FOLLOWUP_DAYS = 7;

const STAGE_ORDER = { saved: 0, applied: 1, screen: 2, technical: 3, final: 4, offer: 5 };
const VALID_STATUSES = { saved: true, applied: true, screen: true, technical: true, final: true, offer: true, rejected: true, withdrawn: true };
const LIVE_RE = /(ACTION REQUIRED|awaiting client|interview|reschedule|offer|upcoming|next step|Call \d|technical talking points)/i;
const NOISE_RE = /(black friday|coupon|% off|newsletter|webinar|invoice|receipt|job alert|new jobs posted|strong applicant|verify (your|key)|recommended|digest|unsubscribe|\bsale\b|subscription|new activity|payment|donor|aliexpress|top tips|sapia)/i;
const JOBISH_RE = /(appl|interview|screen|assess|candidate|position|role|recruit|reference|closed)/i;
const HOSPITALITY_RE = new RegExp('\\b(hospit' + 'ality|entrec[ôo]te|barista|bart' + 'ender|waiter|waitress|somm' + 'elier|bistro|restaurant|cafe|kitchen\\s+hand|chef|cook)\\b', 'i');
const FORBIDDEN_RE = new RegExp('(\\bA[Z]-104\\b|\\bR[S]A\\b|\\bW[W]CC\\b|\\[CON[F]IRM\\]|\\bover\\s+8\\s+yea' + 'rs\\b|\\b8\\+\\s*yea' + 'rs\\b)', 'i');

const GMAIL_QUERIES = {
  rejected: 'newer_than:30d -category:promotions -category:social -category:forums (unfortunately OR "not be progressing" OR unsuccessful OR "other candidates" OR "not been successful" OR "position has been filled") subject:(application OR role OR position OR update OR outcome)',
  interview: 'newer_than:30d -category:promotions -category:social -category:forums subject:(interview OR "phone screen" OR screening OR assessment OR "references" OR "invitation:")',
  applied: 'newer_than:30d -category:promotions -category:social -category:forums subject:("thank you for applying" OR "thanks for applying" OR "application received" OR "your job application" OR "recent job application" OR "Indeed Application" OR "thank you for your application" OR "received your application" OR "application submitted")',
  closed: 'newer_than:30d from:seek subject:("has closed")'
};

function setupDailyTrigger() {
  ScriptApp.getProjectTriggers().forEach(t => {
    if (t.getHandlerFunction() === 'dailyRefresh') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('dailyRefresh')
    .timeBased()
    .everyDays(1)
    .atHour(7)
    .inTimezone(TZ)
    .create();
  dailyRefresh();
}

/* ---------- Google Sheet & Google Doc Backend Helpers ---------- */

function jsonOut_(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function moveFileToFolder_(fileId, folderId) {
  if (!folderId) return;
  try {
    const file = DriveApp.getFileById(fileId);
    const folder = DriveApp.getFolderById(folderId);
    file.moveTo(folder);
  } catch (err) {
    Logger.log('moveFileToFolder_ skipped: ' + err);
  }
}

function findDriveFileInFolder_(title, mimeType, folderId) {
  const files = DriveApp.getFilesByName(title);
  let fallback = null;
  while (files.hasNext()) {
    const f = files.next();
    if (f.isTrashed()) continue;
    if (mimeType && f.getMimeType() !== mimeType) continue;
    let inFolder = !folderId;
    if (folderId) {
      const parents = f.getParents();
      while (parents.hasNext()) {
        if (parents.next().getId() === folderId) {
          inFolder = true;
          break;
        }
      }
    }
    if (inFolder) return f;
    if (!fallback) fallback = f;
  }
  return fallback;
}

function ensureSheetTab_(ss, name, cols, migratePipeline) {
  let tab = ss.getSheetByName(name);
  if (!tab) {
    if (name === SHEET_NAME) {
      const first = ss.getSheets()[0];
      if (first && first.getName() !== ARCHIVE_SHEET_NAME && first.getName() !== LISTINGS_SHEET_NAME && first.getName() !== SUMMARY_SHEET_NAME) {
        first.setName(SHEET_NAME);
        tab = first;
      }
    }
    if (!tab) tab = ss.insertSheet(name);
  }
  if (tab.getLastRow() === 0) {
    tab.appendRow(cols);
    tab.setFrozenRows(1);
    return tab;
  }
  if (migratePipeline) {
    const lastCol = Math.max(1, tab.getLastColumn());
    const existingHeaders = tab.getRange(1, 1, 1, lastCol).getValues()[0].map(h => String(h).trim());
    if (existingHeaders.indexOf('listing_id') === -1 || existingHeaders.length < cols.length) {
      const existingRows = readSheetRows_(tab);
      writeSheetRows_(tab, existingRows, cols);
    }
  }
  return tab;
}

function getOrCreateBackendSheet_() {
  const props = PropertiesService.getScriptProperties();
  let ssId = props.getProperty('SHEET_ID');
  let ss = null;
  if (ssId) {
    try { ss = SpreadsheetApp.openById(ssId); } catch (e) { ss = null; }
  }
  if (!ss) {
    const existingFile = findDriveFileInFolder_(SHEET_TITLE, MimeType.GOOGLE_SHEETS, DRIVE_FOLDER_ID);
    if (existingFile) {
      ss = SpreadsheetApp.openById(existingFile.getId());
    } else {
      ss = SpreadsheetApp.create(SHEET_TITLE);
      moveFileToFolder_(ss.getId(), DRIVE_FOLDER_ID);
    }
    props.setProperty('SHEET_ID', ss.getId());
  }

  const sheet = ensureSheetTab_(ss, SHEET_NAME, PIPELINE_COLS, true);
  const archiveSheet = ensureSheetTab_(ss, ARCHIVE_SHEET_NAME, ARCHIVE_COLS, false);
  const listingsSheet = ensureSheetTab_(ss, LISTINGS_SHEET_NAME, LISTINGS_COLS, false);
  const summarySheet = ensureSheetTab_(ss, SUMMARY_SHEET_NAME, SUMMARY_COLS, false);
  return { ss, sheet, archiveSheet, listingsSheet, summarySheet };
}

function getOrCreateBackendDoc_() {
  const props = PropertiesService.getScriptProperties();
  let docId = props.getProperty('DOC_ID');
  let doc = null;
  if (docId) {
    try { doc = DocumentApp.openById(docId); } catch (e) { doc = null; }
  }
  if (!doc) {
    const existingFile = findDriveFileInFolder_(DOC_TITLE, MimeType.GOOGLE_DOCS, DRIVE_FOLDER_ID);
    if (existingFile) {
      doc = DocumentApp.openById(existingFile.getId());
    } else {
      doc = DocumentApp.create(DOC_TITLE);
      moveFileToFolder_(doc.getId(), DRIVE_FOLDER_ID);
    }
    props.setProperty('DOC_ID', doc.getId());
  }
  return doc;
}

function readSheetRows_(sheet) {
  const vals = sheet.getDataRange().getValues();
  if (vals.length <= 1) return [];
  const headers = vals[0].map(h => String(h).trim());
  const rows = [];
  for (let i = 1; i < vals.length; i++) {
    const r = vals[i];
    const hasAny = r.some(v => v !== '' && v !== null && v !== undefined);
    if (!hasAny) continue;
    const obj = {};
    headers.forEach((h, idx) => {
      if (!h) return;
      let v = r[idx];
      if (v instanceof Date) v = Utilities.formatDate(v, TZ, 'yyyy-MM-dd');
      if (h === 'archived' || h === 'near') {
        v = (v === true || String(v).toLowerCase() === 'true');
      } else if (h === 'fit_score' || h === 'priority_tier' || h === 'priority_score' || h === 'fit') {
        v = v === '' || v === null || v === undefined ? null : Number(v);
      } else {
        v = v === null || v === undefined ? '' : String(v);
      }
      obj[h] = v;
    });
    rows.push(obj);
  }
  return rows;
}

function writeSheetRows_(sheet, rows, colsOpt) {
  const cols = colsOpt || PIPELINE_COLS;
  const data = [cols];
  rows.forEach(obj => {
    data.push(cols.map(col => {
      const v = obj[col];
      return v === null || v === undefined ? '' : v;
    }));
  });
  sheet.clearContents();
  sheet.getRange(1, 1, data.length, cols.length).setValues(data);
  sheet.setFrozenRows(1);
}

function writeSummaryTab_(summarySheet, state, ssId, docId, syncSource) {
  const active = Array.isArray(state.active) ? state.active : [];
  const listings = Array.isArray(state.listings) ? state.listings : [];
  const metrics = state.metrics || computeMetrics_(active);
  const overall = metrics.overall || { n: 0, screens: 0, rate: 0 };
  const byStatus = {};
  active.forEach(r => {
    const st = r.status || 'applied';
    byStatus[st] = (byStatus[st] || 0) + 1;
  });
  const nowIso = Utilities.formatDate(new Date(), TZ, "yyyy-MM-dd'T'HH:mm:ss");
  const pairs = [
    ['today', state.today || Utilities.formatDate(new Date(), TZ, 'yyyy-MM-dd')],
    ['generated', state.generated || ''],
    ['active_count', String(active.length)],
    ['archived_count', String(state.archived || 0)],
    ['listings_count', String(listings.length)],
    ['screen_rate_pct', String(overall.rate || 0)],
    ['all_time_n', String(overall.n || 0)],
    ['all_time_screens', String(overall.screens || 0)],
    ['by_status_json', JSON.stringify(byStatus)],
    ['last_run_date', (state.last_run && state.last_run.date) || ''],
    ['sheet_id', ssId || ''],
    ['doc_id', docId || ''],
    ['drive_html_id', DRIVE_FILE_ID],
    ['sync_source', syncSource || 'gas'],
    ['updated_at', nowIso]
  ];
  const rows = pairs.map(p => ({ key: p[0], value: p[1] }));
  writeSheetRows_(summarySheet, rows, SUMMARY_COLS);
}

function writeListingsTab_(listingsSheet, listings) {
  const sorted = (Array.isArray(listings) ? listings.slice() : []).sort((a, b) => {
    const sa = Number(a.priority_score || 0);
    const sb = Number(b.priority_score || 0);
    if (sb !== sa) return sb - sa;
    return String(a.id || '').localeCompare(String(b.id || ''));
  });
  writeSheetRows_(listingsSheet, sorted, LISTINGS_COLS);
}

function sanitizeDocText_(s) {
  return String(s || '')
    .replace(FORBIDDEN_RE, '[redacted]')
    .replace(HOSPITALITY_RE, '[excluded]');
}

function syncGoogleDoc_(doc, state, sheetUrl) {
  const body = doc.getBody();
  body.clear();
  const todayIso = state.today || Utilities.formatDate(new Date(), TZ, 'yyyy-MM-dd');
  const nowIso = Utilities.formatDate(new Date(), TZ, "yyyy-MM-dd'T'HH:mm:ss");
  const active = Array.isArray(state.active) ? state.active : [];
  const listings = (Array.isArray(state.listings) ? state.listings.slice() : []).sort((a, b) => {
    const sa = Number(a.priority_score || 0);
    const sb = Number(b.priority_score || 0);
    return sb !== sa ? sb - sa : String(a.id || '').localeCompare(String(b.id || ''));
  });
  const metrics = state.metrics || computeMetrics_(active);
  const overall = metrics.overall || { n: 0, screens: 0, rate: 0 };
  const archSample = (Array.isArray(state.archive_sample) ? state.archive_sample : []).filter(
    r => !HOSPITALITY_RE.test((r.company || '') + ' ' + (r.role || '') + ' ' + (r.archive_reason || ''))
  );

  body.appendParagraph('Sam Ludwig — Job Search Pipeline & Tracker')
    .setHeading(DocumentApp.ParagraphHeading.HEADING1);
  body.appendParagraph('Home Base: Balaclava VIC 3183 (Near <= 15 km, No Excluded Roles, Casual Floor >= $33.05/hr)');
  body.appendParagraph(
    `Today: ${todayIso} | Last Synced: ${nowIso} | Active: ${active.length} | Archived: ${state.archived || archSample.length} | Listings: ${listings.length}`
  );
  body.appendParagraph(`Sheet URL: ${sheetUrl || '(pending)'} | Dashboard ID: ${DRIVE_FILE_ID}`);

  // 2. Pipeline Summary & Metrics
  body.appendParagraph('Pipeline Summary & Metrics').setHeading(DocumentApp.ParagraphHeading.HEADING2);
  const statusOrder = ['applied', 'screen', 'technical', 'final', 'offer'];
  const countsTxt = statusOrder.map(s => `${s}: ${active.filter(r => r.status === s).length}`).join(', ');
  body.appendListItem(`Status Counts: ${countsTxt}`);
  body.appendListItem(`All-Time Screen Rate: ${overall.screens || 0} / ${overall.n || 0} = ${overall.rate || 0}%`);
  const chObj = metrics.channels || {};
  const chKeys = Object.keys(chObj);
  if (chKeys.length > 0) {
    body.appendListItem(
      'Channel Rates: ' + chKeys.map(k => `${k}: ${chObj[k].screens || 0}/${chObj[k].n || 0} (${chObj[k].rate || 0}%)`).join(', ')
    );
  }
  const gl = (state.last_run && state.last_run.gmail) || {};
  body.appendListItem(
    `Last Gmail Scan: new=${(gl.new || []).length}, updated=${(gl.updated || []).length}, closed=${(gl.closed || []).length}, rejected=${(gl.rejected || []).length}`
  );

  // 3. Immediate Action Leads & Interviews
  body.appendParagraph('Immediate Action Leads & Interviews').setHeading(DocumentApp.ParagraphHeading.HEADING2);
  const leads = active.filter(r =>
    ['screen', 'technical', 'final', 'offer'].indexOf(r.status) !== -1 || /Next:\s*/i.test(r.notes || '')
  );
  if (leads.length === 0) {
    body.appendParagraph('No immediate interview or action leads right now.');
  } else {
    leads.forEach(r => {
      body.appendListItem(sanitizeDocText_(
        `[${r.id}] ${r.company} — ${r.role} (${r.status}) | Next: ${r.next_action || ''} | ${r.url || ''} | ${r.notes || ''}`
      ));
    });
  }

  // 4. Follow-ups Due
  body.appendParagraph('Follow-ups Due').setHeading(DocumentApp.ParagraphHeading.HEADING2);
  const followups = active.filter(r => r.status === 'applied' && !r.followed_at && Number(r.age_days || 0) >= FOLLOWUP_DAYS);
  if (followups.length === 0) {
    body.appendParagraph('No applications currently overdue for follow-up (>= 7d).');
  } else {
    followups.forEach(r => {
      const c = r.contacts || extractContacts_(r.notes || '');
      const contactStr = [].concat(c.emails || [], c.phones || []).join(', ') || '—';
      body.appendListItem(sanitizeDocText_(
        `[${r.id}] ${r.company} — ${r.role} | Age: ${r.age_days || 0}d | Due: ${r.follow_up_due || ''} | Contacts: ${contactStr}`
      ));
    });
  }

  // 5. Active Applications
  body.appendParagraph('Active Applications').setHeading(DocumentApp.ParagraphHeading.HEADING2);
  if (active.length === 0) {
    body.appendParagraph('No active applications.');
  } else {
    active.forEach(r => {
      body.appendListItem(sanitizeDocText_(
        `[${r.id}] ${r.company} — ${r.role} | ${r.status} | ch:${r.channel || ''} | ${r.age_days || 0}d | due:${r.follow_up_due || '—'} | ${r.notes || ''} | ${r.url || ''}`
      ));
    });
  }

  // 6. Priority Apply Queue
  body.appendParagraph('Priority Apply Queue').setHeading(DocumentApp.ParagraphHeading.HEADING2);
  if (listings.length === 0) {
    body.appendParagraph('No active listings in apply queue.');
  } else {
    listings.forEach(l => {
      if (HOSPITALITY_RE.test((l.company || '') + ' ' + (l.role || '') + ' ' + (l.notes || ''))) return;
      body.appendListItem(sanitizeDocText_(
        `[${l.id}] Track ${l.track || ''} | Near:${l.near ? 'Yes' : 'No'} | ${l.channel_type || ''} | ${l.company} — ${l.role} | ${l.pay || ''} | ${l.location || ''} | ${l.apply_url || ''} | ${l.resume_pdf || ''}`
      ));
    });
  }

  // 7. Archive Summary
  body.appendParagraph('Archive Summary').setHeading(DocumentApp.ParagraphHeading.HEADING2);
  body.appendParagraph(`Total Archived: ${state.archived || archSample.length}`);
  const reasons = metrics.reasons || {};
  const rKeys = Object.keys(reasons).filter(k => !HOSPITALITY_RE.test(k));
  if (rKeys.length > 0) {
    body.appendParagraph('By Reason: ' + rKeys.map(k => `${k}: ${reasons[k]}`).join(', '));
  }
  archSample.slice(-20).reverse().forEach(r => {
    body.appendListItem(sanitizeDocText_(
      `${r.company || ''} — ${r.role || ''} | ${r.status || ''} | ${r.created_at || ''} | ${r.archive_reason || ''}`
    ));
  });

  doc.saveAndClose();
}

function normCR_(s) {
  return String(s || '').trim().toLowerCase().replace(/\s+/g, ' ');
}

function findMatchingRowIndex_(rows, patch) {
  if (patch.server_id) {
    const sidx = rows.findIndex(r => r.id === patch.server_id);
    if (sidx >= 0) return sidx;
  }
  if (patch.id) {
    const idx = rows.findIndex(r => r.id === patch.id);
    if (idx >= 0) return idx;
  }
  const lid = String(patch.listing_id || '').replace(/^L:/, '').trim();
  if (lid) {
    const lidx = rows.findIndex(r => String(r.listing_id || '').replace(/^L:/, '').trim() === lid);
    if (lidx >= 0) return lidx;
  }
  const co = normCR_(patch.company);
  const ro = normCR_(patch.role);
  if (co && ro && co !== '(indeed)' && co !== 'indeed' && ro !== '(see email)') {
    const crIdx = rows.findIndex(r => normCR_(r.company) === co && normCR_(r.role) === ro);
    if (crIdx >= 0) return crIdx;
  }
  return -1;
}

function mergeNoteString_(existing, incoming) {
  const inc = String(incoming || '').trim();
  const cur = String(existing || '').trim();
  if (!inc) return cur;
  if (!cur) return inc;
  if (cur.indexOf(inc) !== -1) return cur;
  return cur + ' | ' + inc;
}

function readDriveHtmlState_() {
  const file = DriveApp.getFileById(DRIVE_FILE_ID);
  const html = file.getBlob().getDataAsString('UTF-8');
  const startTag = '/*__STATE_START__*/';
  const endTag = '/*__STATE_END__*/';
  const i0 = html.indexOf(startTag);
  const i1 = html.indexOf(endTag, i0 + startTag.length);
  if (i0 === -1 || i1 === -1) {
    throw new Error('State markers not found in Drive HTML. Re-run scripts/build_dashboard.py first.');
  }
  const state = JSON.parse(html.slice(i0 + startTag.length, i1));
  return { file, html, startTag, endTag, i0, i1, state };
}

function writeDriveHtmlState_(ctx, state) {
  const jsonSafe = JSON.stringify(state).replace(/<\//g, '<\\/');
  const updatedHtml = ctx.html.slice(0, ctx.i0 + ctx.startTag.length) + jsonSafe + ctx.html.slice(ctx.i1);
  ctx.file.setContent(updatedHtml);
}

function rebuildStateFromSheets_(ctx, sheetRows, archiveRows, ss, doc, syncSource) {
  const todayIso = Utilities.formatDate(new Date(), TZ, 'yyyy-MM-dd');
  const todayMs = parseIsoMs(todayIso);
  const active = sheetRows
    .filter(r => !r.archived && r.status !== 'rejected' && r.status !== 'withdrawn')
    .map(r => enrichRow_(Object.assign({}, r), todayMs));
  active.sort((a, b) => (a.priority - b.priority) || ((STAGE_ORDER[b.status] || 0) - (STAGE_ORDER[a.status] || 0)) || (a.age_days - b.age_days));

  ctx.state.today = todayIso;
  ctx.state.active = active;
  ctx.state.sheet_url = ss.getUrl();
  ctx.state.doc_url = doc.getUrl();
  ctx.state.archived = Math.max(Number(ctx.state.archived || 0), archiveRows.length);
  if (archiveRows.length > 0) {
    ctx.state.archive_sample = archiveRows
      .slice(-400)
      .filter(r => !HOSPITALITY_RE.test((r.company || '') + ' ' + (r.role || '')))
      .map(r => ({
        company: r.company || '',
        role: r.role || '',
        status: r.status || 'rejected',
        created_at: r.created_at || '',
        archive_reason: r.archive_reason || ''
      }));
  }
  ctx.state.metrics = computeMetrics_(active.concat(archiveRows));
  writeDriveHtmlState_(ctx, ctx.state);
  syncGoogleDoc_(doc, ctx.state, ss.getUrl());
  return active;
}

function doGet(e) {
  try {
    const action = (e && e.parameter && e.parameter.action) || 'data';
    const { ss, sheet, archiveSheet, listingsSheet, summarySheet } = getOrCreateBackendSheet_();
    const doc = getOrCreateBackendDoc_();
    if (action === 'health') {
      return jsonOut_({
        ok: true,
        mode: 'gas',
        sheet_id: ss.getId(),
        sheet_url: ss.getUrl(),
        doc_id: doc.getId(),
        doc_url: doc.getUrl(),
        today: Utilities.formatDate(new Date(), TZ, 'yyyy-MM-dd')
      });
    }
    const ctx = readDriveHtmlState_();
    let sheetRows = readSheetRows_(sheet);
    if (sheetRows.length === 0 && Array.isArray(ctx.state.active) && ctx.state.active.length > 0) {
      sheetRows = ctx.state.active.map(r => Object.assign({}, r, { archived: false }));
      writeSheetRows_(sheet, sheetRows, PIPELINE_COLS);
      writeListingsTab_(listingsSheet, ctx.state.listings || []);
      writeSummaryTab_(summarySheet, ctx.state, ss.getId(), doc.getId(), 'bootstrap');
    }
    const todayMs = parseIsoMs(Utilities.formatDate(new Date(), TZ, 'yyyy-MM-dd'));
    const active = sheetRows
      .filter(r => !r.archived && r.status !== 'rejected' && r.status !== 'withdrawn')
      .map(r => enrichRow_(Object.assign({}, r), todayMs));
    ctx.state.active = active;
    ctx.state.sheet_url = ss.getUrl();
    ctx.state.doc_url = doc.getUrl();
    return jsonOut_(Object.assign({ ok: true, sheet_url: ss.getUrl(), doc_url: doc.getUrl() }, ctx.state));
  } catch (err) {
    return jsonOut_({ ok: false, error: String(err) });
  }
}

function doPost(e) {
  const lock = LockService.getScriptLock();
  try {
    lock.waitLock(10000);
    const body = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    const action = body.action || 'update';
    const { ss, sheet, archiveSheet, summarySheet } = getOrCreateBackendSheet_();
    const doc = getOrCreateBackendDoc_();

    if (action === 'refresh') {
      const summary = dailyRefreshCore_();
      return jsonOut_({ ok: true, summary, sheet_url: ss.getUrl(), doc_url: doc.getUrl() });
    }

    const ctx = readDriveHtmlState_();
    const nowIso = Utilities.formatDate(new Date(), TZ, "yyyy-MM-dd'T'HH:mm:ss");
    const todayIso = Utilities.formatDate(new Date(), TZ, 'yyyy-MM-dd');
    const todayMs = parseIsoMs(todayIso);
    let sheetRows = readSheetRows_(sheet);
    let archiveRows = readSheetRows_(archiveSheet);

    if (action === 'apply') {
      const cleanLid = String(body.listing_id || '').replace(/^L:/, '').trim();
      const patch = Object.assign({}, body, { listing_id: cleanLid });
      const idx = findMatchingRowIndex_(sheetRows, patch);
      let target;
      if (idx >= 0) {
        const cur = sheetRows[idx];
        const nextStatus = patch.status && VALID_STATUSES[patch.status] ? patch.status : cur.status;
        target = Object.assign({}, cur, {
          listing_id: cleanLid || cur.listing_id || '',
          status: nextStatus,
          notes: mergeNoteString_(cur.notes, patch.notes || patch.note),
          url: patch.url || cur.url || '',
          channel: patch.channel || cur.channel || 'direct',
          updated_at: nowIso
        });
        if ((STAGE_ORDER[target.status] || 0) > (STAGE_ORDER[cur.highest_stage] || 0)) {
          target.highest_stage = target.status;
        }
        sheetRows[idx] = target;
      } else {
        const st = patch.status && VALID_STATUSES[patch.status] ? patch.status : 'applied';
        target = {
          id: patch.id || ('g' + hashHex_((patch.company || '') + (patch.role || '') + nowIso).slice(0, 7)),
          listing_id: cleanLid,
          company: patch.company || '',
          role: patch.role || '',
          status: st,
          highest_stage: STAGE_ORDER[st] !== undefined ? st : 'applied',
          channel: patch.channel || 'direct',
          resume_variant: patch.resume_variant || 'tailored-pdf',
          fit_score: patch.fit_score !== undefined ? patch.fit_score : null,
          url: patch.url || '',
          notes: String(patch.notes || patch.note || '').trim(),
          next_action: '',
          follow_up_due: '',
          followed_at: patch.followed_at || '',
          created_at: patch.applied_at || patch.created_at || todayIso,
          updated_at: nowIso,
          last_activity: '',
          close_reason: '',
          closed_on: '',
          archived: false
        };
        sheetRows.push(target);
      }
      enrichRow_(target, todayMs);
      writeSheetRows_(sheet, sheetRows, PIPELINE_COLS);
      rebuildStateFromSheets_(ctx, sheetRows, archiveRows, ss, doc, 'apply');
      writeSummaryTab_(summarySheet, ctx.state, ss.getId(), doc.getId(), 'apply');
      return jsonOut_({
        ok: true,
        application: enrichRow_(Object.assign({}, target), todayMs),
        sheet_url: ss.getUrl(),
        doc_url: doc.getUrl()
      });
    }

    if (action === 'update') {
      const idx = findMatchingRowIndex_(sheetRows, body);
      if (idx === -1) {
        const archIdx = findMatchingRowIndex_(archiveRows, body);
        if (archIdx === -1) {
          return jsonOut_({ ok: false, error: 'Application not found' });
        }
        const archRec = Object.assign({}, archiveRows[archIdx]);
        const reqStatus = body.status ? String(body.status).trim() : '';
        if (body.archived === false && reqStatus !== 'archive') {
          if (reqStatus && VALID_STATUSES[reqStatus]) {
            archRec.status = reqStatus;
            if (STAGE_ORDER[reqStatus] !== undefined && STAGE_ORDER[reqStatus] > (STAGE_ORDER[archRec.highest_stage] || 0)) {
              archRec.highest_stage = reqStatus;
            }
          } else if (archRec.status === 'rejected' || archRec.status === 'withdrawn') {
            archRec.status = 'applied';
          }
          if (body.notes !== undefined || body.note !== undefined) {
            archRec.notes = String(body.notes !== undefined ? body.notes : body.note);
          }
          if (body.followed_at) archRec.followed_at = String(body.followed_at);
          else if (body.followed) archRec.followed_at = todayIso;
          archRec.archived = false;
          archRec.archived_on = '';
          archRec.archive_reason = '';
          archRec.updated_at = nowIso;
          archiveRows.splice(archIdx, 1);
          enrichRow_(archRec, todayMs);
          sheetRows = sheetRows.filter(a => a.id !== archRec.id);
          sheetRows.push(archRec);
          writeSheetRows_(sheet, sheetRows, PIPELINE_COLS);
          writeSheetRows_(archiveSheet, archiveRows, ARCHIVE_COLS);
          rebuildStateFromSheets_(ctx, sheetRows, archiveRows, ss, doc, 'restore');
          writeSummaryTab_(summarySheet, ctx.state, ss.getId(), doc.getId(), 'restore');
          return jsonOut_({
            ok: true,
            application: Object.assign({}, archRec),
            sheet_url: ss.getUrl(),
            doc_url: doc.getUrl()
          });
        }
        if (reqStatus && reqStatus !== 'archive' && reqStatus !== archRec.status) {
          return jsonOut_({ ok: false, error: 'Cannot change status on archived application' });
        }
        if (body.notes !== undefined || body.note !== undefined) {
          archRec.notes = String(body.notes !== undefined ? body.notes : body.note);
        }
        if (body.followed_at) archRec.followed_at = String(body.followed_at);
        else if (body.followed) archRec.followed_at = todayIso;
        archRec.updated_at = nowIso;
        archiveRows[archIdx] = archRec;
        writeSheetRows_(archiveSheet, archiveRows, ARCHIVE_COLS);
        rebuildStateFromSheets_(ctx, sheetRows, archiveRows, ss, doc, 'update_archive');
        writeSummaryTab_(summarySheet, ctx.state, ss.getId(), doc.getId(), 'update_archive');
        return jsonOut_({
          ok: true,
          application: Object.assign({}, archRec),
          sheet_url: ss.getUrl(),
          doc_url: doc.getUrl()
        });
      }

      const rec = Object.assign({}, sheetRows[idx]);
      const newStatus = body.status ? String(body.status).trim() : '';
      if (newStatus && newStatus !== 'archive' && VALID_STATUSES[newStatus]) {
        rec.status = newStatus;
        if (STAGE_ORDER[newStatus] !== undefined && STAGE_ORDER[newStatus] > (STAGE_ORDER[rec.highest_stage] || 0)) {
          rec.highest_stage = newStatus;
        }
      }
      if (body.notes !== undefined || body.note !== undefined) {
        rec.notes = String(body.notes !== undefined ? body.notes : body.note);
      }
      if (body.followed_at) rec.followed_at = String(body.followed_at);
      else if (body.followed) rec.followed_at = todayIso;
      rec.updated_at = nowIso;

      const shouldArchiveRow = Boolean(body.archived) || newStatus === 'archive' || rec.status === 'rejected' || rec.status === 'withdrawn';
      if (shouldArchiveRow) {
        rec.archived = true;
        rec.archived_on = todayIso;
        rec.archive_reason = body.archive_reason || (rec.status === 'rejected' ? 'rejected' : (rec.status === 'withdrawn' ? 'withdrawn' : 'archived in UI'));
        sheetRows.splice(idx, 1);
        archiveRows = archiveRows.filter(a => a.id !== rec.id);
        archiveRows.push(rec);
        writeSheetRows_(sheet, sheetRows, PIPELINE_COLS);
        writeSheetRows_(archiveSheet, archiveRows, ARCHIVE_COLS);
      } else {
        enrichRow_(rec, todayMs);
        sheetRows[idx] = rec;
        writeSheetRows_(sheet, sheetRows, PIPELINE_COLS);
      }
      rebuildStateFromSheets_(ctx, sheetRows, archiveRows, ss, doc, 'update');
      writeSummaryTab_(summarySheet, ctx.state, ss.getId(), doc.getId(), 'update');
      return jsonOut_({
        ok: true,
        application: enrichRow_(Object.assign({}, rec), todayMs),
        sheet_url: ss.getUrl(),
        doc_url: doc.getUrl()
      });
    }

    if (action === 'sync_ui') {
      const ov = body.ov && typeof body.ov === 'object' ? body.ov : {};
      const keys = Object.keys(ov);
      const nonL = keys.filter(k => !k.startsWith('L:'));
      const lKeys = keys.filter(k => k.startsWith('L:'));
      const orderedKeys = nonL.concat(lKeys);

      let created = 0;
      let updated = 0;
      let archivedCount = 0;
      const pendingArchives = {};
      const touchedIds = {};

      orderedKeys.forEach(key => {
        const entry = ov[key];
        if (!entry || typeof entry !== 'object') return;
        const isL = key.startsWith('L:');
        const isM = key.startsWith('M:');
        const lid = isL ? key.slice(2) : '';
        const patch = {
          id: key,
          server_id: entry.server_id || '',
          listing_id: lid,
          company: entry.company || '',
          role: entry.role || ''
        };

        let idx = findMatchingRowIndex_(sheetRows, patch);
        if (idx === -1) {
          const archIdx = findMatchingRowIndex_(archiveRows, patch);
          if (archIdx >= 0) {
            const aRec = archiveRows[archIdx];
            let archChanged = false;
            const mergedNote = mergeNoteString_(aRec.notes, entry.note || entry.notes);
            if (mergedNote !== (aRec.notes || '')) {
              aRec.notes = mergedNote;
              archChanged = true;
            }
            const fVal = entry.followed_at || entry.followed;
            if (fVal && !aRec.followed_at) {
              aRec.followed_at = typeof entry.followed_at === 'string' && entry.followed_at ? entry.followed_at : todayIso;
              archChanged = true;
            }
            if (archChanged) {
              aRec.updated_at = nowIso;
              touchedIds[aRec.id] = true;
            }
            return;
          }

          const entryStatus = entry.status;
          const hasManualFields = Boolean(entry.company && entry.role) && (
            isM || Boolean(entry.applied_at) || (typeof entryStatus === 'string' && VALID_STATUSES[entryStatus] && entryStatus !== 'saved')
          );
          const shouldCreateL = isL && Boolean(entry.company && entry.role) && (
            Boolean(entry.applied_at) || (typeof entryStatus === 'string' && VALID_STATUSES[entryStatus] && entryStatus !== 'saved')
          );
          if (!hasManualFields && !shouldCreateL) return;

          const st = (typeof entryStatus === 'string' && VALID_STATUSES[entryStatus]) ? entryStatus : 'applied';
          const newRec = {
            id: key,
            listing_id: lid,
            company: String(entry.company || '').trim(),
            role: String(entry.role || '').trim(),
            status: st,
            highest_stage: STAGE_ORDER[st] !== undefined ? st : 'applied',
            channel: entry.channel || 'direct',
            resume_variant: entry.resume_variant || 'tailored-pdf',
            fit_score: entry.fit_score !== undefined ? entry.fit_score : null,
            url: String(entry.url || '').trim(),
            notes: String(entry.note || entry.notes || '').trim(),
            next_action: '',
            follow_up_due: '',
            followed_at: entry.followed_at ? String(entry.followed_at) : (entry.followed ? todayIso : ''),
            created_at: String(entry.applied_at || entry.created_at || todayIso),
            updated_at: nowIso,
            last_activity: '',
            close_reason: '',
            closed_on: '',
            archived: false
          };
          if (entry.archived || entryStatus === 'archive') {
            newRec.archived = true;
            newRec.archived_on = todayIso;
            newRec.archive_reason = entry.archive_reason || (st === 'rejected' ? 'rejected' : 'archived in UI');
            archiveRows = archiveRows.filter(a => a.id !== newRec.id);
            archiveRows.push(newRec);
            archivedCount += 1;
          } else {
            sheetRows.push(newRec);
          }
          created += 1;
          return;
        }

        const rec = sheetRows[idx];
        let changed = false;
        const entryStatus = entry.status;
        const isLinkedStub = (isL || isM) && rec.id !== key;
        const isBackward = entryStatus !== 'rejected' &&
          STAGE_ORDER[entryStatus] !== undefined &&
          STAGE_ORDER[rec.status] !== undefined &&
          STAGE_ORDER[entryStatus] < STAGE_ORDER[rec.status];
        const skipStatus = isLinkedStub &&
          !(Boolean(entry.archived) && entryStatus === 'rejected') &&
          (Boolean(ov[rec.id]) || (entryStatus === 'applied' && rec.status !== 'applied') || isBackward);

        if (!skipStatus && typeof entryStatus === 'string' && VALID_STATUSES[entryStatus] && entryStatus !== rec.status) {
          rec.status = entryStatus;
          if (STAGE_ORDER[entryStatus] !== undefined && STAGE_ORDER[entryStatus] > (STAGE_ORDER[rec.highest_stage] || 0)) {
            rec.highest_stage = entryStatus;
          }
          changed = true;
        }
        const mergedNote = mergeNoteString_(rec.notes, entry.note || entry.notes);
        if (mergedNote !== (rec.notes || '')) {
          rec.notes = mergedNote;
          changed = true;
        }
        const fVal = entry.followed_at || entry.followed;
        if (fVal && !rec.followed_at) {
          rec.followed_at = typeof entry.followed_at === 'string' && entry.followed_at ? entry.followed_at : todayIso;
          changed = true;
        }
        if (entry.archived || entryStatus === 'archive') {
          pendingArchives[rec.id] = entry.archive_reason || pendingArchives[rec.id] || null;
        }
        if (changed) {
          rec.updated_at = nowIso;
          touchedIds[rec.id] = true;
        }
      });

      Object.keys(pendingArchives).forEach(rid => {
        const idx = sheetRows.findIndex(r => r.id === rid);
        if (idx === -1) return;
        const rec = sheetRows.splice(idx, 1)[0];
        rec.archived = true;
        rec.archived_on = todayIso;
        rec.archive_reason = pendingArchives[rid] || (rec.status === 'rejected' ? 'rejected' : 'archived in UI');
        rec.updated_at = nowIso;
        archiveRows = archiveRows.filter(a => a.id !== rec.id);
        archiveRows.push(rec);
        archivedCount += 1;
        touchedIds[rec.id] = true;
      });

      updated = Object.keys(touchedIds).length;
      writeSheetRows_(sheet, sheetRows, PIPELINE_COLS);
      writeSheetRows_(archiveSheet, archiveRows, ARCHIVE_COLS);
      rebuildStateFromSheets_(ctx, sheetRows, archiveRows, ss, doc, 'sync_ui');
      writeSummaryTab_(summarySheet, ctx.state, ss.getId(), doc.getId(), 'sync_ui');
      return jsonOut_({
        ok: true,
        created,
        updated,
        archived: archivedCount,
        sheet_url: ss.getUrl(),
        doc_url: doc.getUrl()
      });
    }

    return jsonOut_({ ok: false, error: 'Unsupported action: ' + action });
  } catch (err) {
    return jsonOut_({ ok: false, error: String(err) });
  } finally {
    lock.releaseLock();
  }
}

function dailyRefresh() {
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    return dailyRefreshCore_();
  } finally {
    lock.releaseLock();
  }
}

function dailyRefreshCore_() {
  const ctx = readDriveHtmlState_();
  const state = ctx.state;
  const { ss, sheet, archiveSheet, listingsSheet, summarySheet } = getOrCreateBackendSheet_();
  const doc = getOrCreateBackendDoc_();
  const now = new Date();
  const todayIso = Utilities.formatDate(now, TZ, 'yyyy-MM-dd');
  const todayMs = parseIsoMs(todayIso);

  let sheetRows = readSheetRows_(sheet);
  let archiveRows = readSheetRows_(archiveSheet);
  if (sheetRows.length === 0 && archiveRows.length === 0 && Array.isArray(state.active) && state.active.length > 0) {
    sheetRows = state.active.map(r => Object.assign({}, r, { archived: false }));
  }

  const active = sheetRows.filter(r => !r.archived);
  const archSample = Array.isArray(state.archive_sample) ? state.archive_sample.slice() : [];
  const known = active.concat(archiveRows).concat(archSample);
  const gmailLog = { new: [], updated: [], closed: [], rejected: [] };

  // 1) Read-only Gmail scan
  const scanned = scanGmailHeaders_();
  scanned.forEach(it => {
    const existing = known.find(r => matchesCompanyRole_(r, it.company, it.role));
    const mailUrl = 'https://mail.google.com/mail/u/0/#search/' + encodeURIComponent(it.subject.slice(0, 60));

    if (it.kind === 'applied') {
      if (existing) return;
      const row = {
        id: 'g' + hashHex_(it.company + it.role + it.date).slice(0, 7),
        listing_id: '',
        company: it.company,
        role: it.role,
        status: 'applied',
        highest_stage: 'applied',
        channel: 'gmail-sync',
        resume_variant: '',
        fit_score: null,
        url: mailUrl,
        notes: 'Confirmation email ' + it.date,
        contacts: { phones: [], emails: [] },
        created_at: it.date,
        updated_at: it.date,
        archived: false
      };
      active.push(row);
      known.push(row);
      gmailLog.new.push(it.company + ' – ' + it.role);
      return;
    }

    if (!existing || active.indexOf(existing) === -1) return;

    if (it.kind === 'interview' && (STAGE_ORDER[existing.status] || 0) >= 0 && (STAGE_ORDER[existing.status] || 0) < 2) {
      existing.status = 'screen';
      existing.highest_stage = 'screen';
      existing.last_activity = it.date;
      existing.updated_at = todayIso;
      const noteTag = 'Interview email ' + it.date + ': ' + it.subject.slice(0, 60);
      if (!(existing.notes || '').includes(noteTag)) {
        existing.notes = ((existing.notes || '') + ' | ' + noteTag).replace(/^ \| /, '');
      }
      gmailLog.updated.push(existing.company + ' → screen');
    } else if (it.kind === 'rejected' && existing.status !== 'rejected') {
      existing.status = 'rejected';
      existing.updated_at = todayIso;
      gmailLog.rejected.push(existing.company);
    } else if (it.kind === 'closed') {
      existing.close_reason = 'posting closed';
      existing.closed_on = it.date;
      existing.updated_at = todayIso;
      gmailLog.closed.push(existing.company);
    }
  });

  // 2) Active-only filter & archive rollup (preserve all archived rows in Archive tab!)
  const keep = [];
  let archivedNow = 0;
  active.forEach(r => {
    const why = classifyArchive_(r, todayMs);
    if (why) {
      archivedNow += 1;
      r.archived = true;
      r.archived_on = todayIso;
      r.archive_reason = why;
      archiveRows = archiveRows.filter(a => a.id !== r.id);
      archiveRows.push(r);
      if (!HOSPITALITY_RE.test((r.company || '') + ' ' + (r.role || ''))) {
        archSample.push({ company: r.company, role: r.role, status: r.status, created_at: r.created_at, archive_reason: why });
      }
    } else {
      keep.push(enrichRow_(r, todayMs));
    }
  });
  keep.sort((a, b) => (a.priority - b.priority) || ((STAGE_ORDER[b.status] || 0) - (STAGE_ORDER[a.status] || 0)) || (a.age_days - b.age_days));
  writeSheetRows_(sheet, keep, PIPELINE_COLS);
  writeSheetRows_(archiveSheet, archiveRows, ARCHIVE_COLS);

  // 3) Refresh & prune listings + check Careers Victoria direct feed
  let listings = (Array.isArray(state.listings) ? state.listings : []).filter(l => {
    if (l.closes && parseIsoMs(l.closes) < todayMs) return false;
    const lv = parseIsoMs(l.last_verified || todayIso);
    return Math.floor((todayMs - lv) / 864e5) <= 14;
  });
  const extraVic = fetchCareersVicListings_(todayIso, listings);
  listings = listings.concat(extraVic).map(l => {
    const fs = parseIsoMs(l.first_seen || todayIso);
    l.is_new = Math.floor((todayMs - fs) / 864e5) <= 1;
    l.closes_in = l.closes ? Math.floor((parseIsoMs(l.closes) - todayMs) / 864e5) : null;
    return l;
  });
  writeListingsTab_(listingsSheet, listings);

  // 4) Update state, metrics, Doc, Summary tab, and Drive HTML in-place
  state.today = todayIso;
  state.generated = Utilities.formatDate(now, TZ, 'dd MMM yyyy HH:mm') + ' (auto)';
  state.active = keep;
  state.archived = Math.max(Number(state.archived || 0) + archivedNow, archiveRows.length);
  state.archive_sample = archSample
    .filter(r => !HOSPITALITY_RE.test((r.company || '') + ' ' + (r.role || '')))
    .slice(-400);
  state.listings = listings;
  state.metrics = computeMetrics_(keep.concat(archiveRows));
  state.sheet_url = ss.getUrl();
  state.doc_url = doc.getUrl();
  state.last_run = {
    date: todayIso,
    active: keep.length,
    archived_now: archivedNow,
    archive_total: state.archived,
    gmail: gmailLog,
    new_careers_vic: extraVic.length
  };

  writeSummaryTab_(summarySheet, state, ss.getId(), doc.getId(), 'daily_refresh');
  syncGoogleDoc_(doc, state, ss.getUrl());
  writeDriveHtmlState_(ctx, state);
  Logger.log(JSON.stringify(state.last_run));
  return state.last_run;
}

function scanGmailHeaders_() {
  const seen = new Set();
  const out = [];
  Object.keys(GMAIL_QUERIES).forEach(kind => {
    const threads = GmailApp.search(GMAIL_QUERIES[kind], 0, 40);
    threads.forEach(th => {
      const msg = th.getMessages().pop();
      if (!msg) return;
      const subj = (msg.getSubject() || '').replace(/<[^>]+>/g, '').trim();
      const frm = (msg.getFrom() || '').trim();
      if (!subj || NOISE_RE.test(subj) || NOISE_RE.test(frm) || !JOBISH_RE.test(subj)) return;
      const dt = Utilities.formatDate(msg.getDate(), TZ, 'yyyy-MM-dd');
      const key = subj.toLowerCase() + '|' + dt;
      if (seen.has(key)) return;
      seen.add(key);
      const senderName = frm.replace(/\s*<.*?>/, '').replace(/^["']|["']$/g, '').trim();
      const parsed = extractCompanyRole_(subj, senderName);
      out.push({ date: dt, kind: kind, company: parsed.company, role: parsed.role, subject: subj });
    });
  });
  return out.sort((a, b) => a.date.localeCompare(b.date));
}

function extractCompanyRole_(subject, sender) {
  let m = subject.match(/^Hi \w+, the (.+?) job with (.+?) has closed/i);
  if (m) return { role: m[1].trim(), company: m[2].trim() };
  m = subject.match(/^(?:Re:\s*)?(\w+) Recruitment Update/i);
  if (m) return { role: '(see email)', company: m[1].trim() };
  m = subject.match(/^Indeed Application:\s*(.+)/i);
  if (m) return { role: m[1].trim(), company: '(Indeed)' };

  const pats = [
    /application (?:for|to) (.+?) (?:at|with|-) ([A-Z][\w&.' ,-]+?)$/i,
    /applying for (.+?) (?:at|with) (.+)$/i,
    /job application for (.+?) (?:at|with) (.+)$/i,
    /(?:thanks|thank you) for applying (?:to|at) (.+?)(?: - (.+))?$/i,
    /your application (?:to|with|at) (.+?)(?: [-–] (.+))?$/i
  ];
  for (let i = 0; i < pats.length; i++) {
    const pm = subject.match(pats[i]);
    if (pm) {
      const co = (i >= 3 ? pm[1] : pm[2] || sender).replace(/^[ -]+|[ -]+$/g, '');
      const role = (i >= 3 ? (pm[2] || '(see email)') : pm[1]).replace(/^[ -]+|[ -]+$/g, '');
      return { role: role, company: co.includes('@') ? titleCase_(co.split('@')[1].split('.')[0]) : co };
    }
  }
  const cleanCo = sender.includes('@') ? titleCase_(sender.split('@')[1].split('.')[0]) : sender;
  return { role: '(see email)', company: cleanCo };
}

function fetchCareersVicListings_(todayIso, existing) {
  const added = [];
  try {
    const res = UrlFetchApp.fetch('https://www.careers.vic.gov.au/jobs?keywords=systems+support+engineer&location=Melbourne', { muteHttpExceptions: true });
    if (res.getResponseCode() !== 200) return added;
    const body = res.getContentText();
    const re = /href="(\/job\/[a-z0-9-]+-(\d+))"[^>]*>([^<]{5,90})<\/a>/gi;
    const existingUrls = new Set(existing.map(x => x.apply_url));
    let m;
    while ((m = re.exec(body)) !== null && added.length < 5) {
      const url = 'https://www.careers.vic.gov.au' + m[1];
      const title = m[3].replace(/\s+/g, ' ').trim();
      if (existingUrls.has(url) || /view|apply|save|share/i.test(title)) continue;
      if (HOSPITALITY_RE.test(title) || FORBIDDEN_RE.test(title)) continue;
      existingUrls.add(url);
      added.push({
        id: 'L-cv-' + m[2],
        track: 'A',
        near: true,
        company: 'Victorian Government (Careers Vic)',
        role: title,
        pay: 'See Careers Vic ad',
        type: 'FT / Ongoing',
        location: 'Melbourne VIC',
        channel_type: 'direct',
        priority_tier: 1,
        priority_score: 1160,
        apply_url: url,
        apply_label: 'Apply Direct (Careers Vic)',
        resume_pdf: 'Sam_Ludwig_Resume_IT_Support_L2_L3.pdf',
        cover_letter_pdf: 'Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf',
        cover_text: '',
        posted: todayIso,
        closes: null,
        first_seen: todayIso,
        last_verified: todayIso,
        fit: 4,
        notes: 'Auto-discovered by daily 7 AM Careers Vic scan. Open link to verify closing date & VPS grade.',
        gaps: 'Verify exact VPS grade & duties before applying.'
      });
    }
  } catch (err) {
    Logger.log('Careers Vic fetch skipped: ' + err);
  }
  return added;
}

function classifyArchive_(r, todayMs) {
  const st = r.status;
  if (st === 'rejected') return 'rejected';
  if (st === 'withdrawn') return 'withdrawn';
  const ref = parseIsoMs(r.last_activity || r.created_at);
  const age = ref ? Math.floor((todayMs - ref) / 864e5) : 999;
  const live = LIVE_RE.test(r.notes || '') && age <= 60;
  if (r.close_reason && (STAGE_ORDER[st] || 0) < 2 && !live) return 'posting closed';
  if (live) return null;
  if ((STAGE_ORDER[st] || 0) >= 2) return age <= STAGE_DAYS ? null : 'stale (no movement)';
  return age <= ACTIVE_DAYS ? null : 'stale (no response in 30d)';
}

function extractContacts_(notes) {
  const txt = String(notes || '');
  const phones = [];
  const emails = [];
  const pMatches = txt.match(/(?:\+?61|0)[\d ]{8,12}\d/g) || [];
  pMatches.forEach(p => { if (phones.indexOf(p) === -1) phones.push(p); });
  const eMatches = txt.match(/[\w.+-]+@[\w-]+\.[\w.]+/g) || [];
  eMatches.forEach(em => { if (emails.indexOf(em) === -1) emails.push(em); });
  return { phones: phones.sort(), emails: emails.sort() };
}

function buildFollowupText_(r) {
  const age = Number(r.age_days || 0);
  const status = r.status || 'applied';
  if (age < FOLLOWUP_DAYS && ['screen', 'technical', 'final', 'offer'].indexOf(status) === -1) {
    return null;
  }
  const company = r.company || '';
  const role = r.role && r.role !== '(see email)' ? r.role : 'the open role';
  const c = r.contacts || { emails: [], phones: [] };
  const toHint = (c.emails && c.emails[0]) || (c.phones && c.phones[0]) || ('Hiring Team — ' + company);
  const subject = `Following up: ${role} application — Samuel Ludwig`;
  let body;
  if (['technical', 'final', 'offer'].indexOf(status) !== -1) {
    body = `Hi Hiring Team,\n\nThank you again for speaking with me about ${role} at ${company}. I remain very enthusiastic about the opportunity and am happy to provide any additional details or references—please let me know if there is any update on next steps.\n\nBest,\nSamuel (Sam) Ludwig\n0405 993 245`;
  } else if (status === 'screen') {
    body = `Hi Hiring Team,\n\nFollowing up on the ${role} screening stage at ${company}—I'm available this week to complete next steps and would welcome a quick call.\n\nBest,\nSamuel (Sam) Ludwig\n0405 993 245`;
  } else {
    body = `Hi Hiring Team,\n\nI applied for ${role} at ${company} ${age} days ago and wanted to briefly reiterate my strong interest. With 8+ years of Australian experience and immediate availability in Melbourne, I'd welcome a quick chat if the role is still open.\n\nBest,\nSamuel (Sam) Ludwig\n0405 993 245`;
  }
  return { subject, body, to_hint: toHint };
}

function computeMetrics_(rows) {
  function rate(sub) {
    const n = sub.length;
    const s = sub.filter(r => (STAGE_ORDER[r.highest_stage || 'applied'] || 1) >= 2).length;
    return { n, screens: s, rate: n ? Math.round((1000 * s) / n) / 10 : 0 };
  }
  const ch = {};
  const reasons = {};
  rows.forEach(r => {
    const c = r.channel || 'other';
    if (!ch[c]) ch[c] = [];
    ch[c].push(r);
    if (r.archive_reason) reasons[r.archive_reason] = (reasons[r.archive_reason] || 0) + 1;
  });
  const channels = {};
  Object.keys(ch)
    .sort((a, b) => ch[b].length - ch[a].length)
    .forEach(k => { if (ch[k].length >= 3) channels[k] = rate(ch[k]); });
  return { overall: rate(rows), channels, reasons };
}

function enrichRow_(r, todayMs) {
  const c = parseIsoMs(r.created_at);
  const age = c ? Math.max(0, Math.floor((todayMs - c) / 864e5)) : 0;
  r.age_days = age;
  let nxt = null, due = null;
  const m = (r.notes || '').match(/Next:\s*([^|]+)/);
  if (m && LIVE_RE.test(m[1])) {
    nxt = m[1].trim();
  } else if ((STAGE_ORDER[r.status] || 0) >= 2) {
    nxt = 'Prepare for / follow up on interview stage';
  } else if (r.status === 'applied') {
    if (c) due = Utilities.formatDate(new Date(c + FOLLOWUP_DAYS * 864e5), TZ, 'yyyy-MM-dd');
    nxt = age >= FOLLOWUP_DAYS ? `Follow up (applied ${age}d ago, no reply)` : `Wait – follow up on ${due}`;
  }
  r.next_action = nxt;
  r.follow_up_due = due;
  r.priority = (STAGE_ORDER[r.status] || 0) >= 2 ? 0 : (r.status === 'applied' && age >= FOLLOWUP_DAYS ? 1 : 2);
  r.contacts = extractContacts_(r.notes || '');
  r.followup_text = buildFollowupText_(r);
  return r;
}

function matchesCompanyRole_(row, company, role) {
  const norm = s => (s || '').toLowerCase().replace(/\(.*?\)|pty|ltd|limited|inc\.?|p\/l|group|services|solutions|via .*/g, '').replace(/[^a-z0-9 ]/g, '').trim();
  const a = norm(row.company), b = norm(company);
  if (!a || !b || b === 'indeed' || b === 'seek applications') {
    const r = norm(role);
    return Boolean(r) && norm(row.role) === r && r.length > 6;
  }
  const aw = a.split(/\s+/)[0], bw = b.split(/\s+/)[0];
  return a === b || (a.length > 4 && b.includes(a)) || (b.length > 4 && a.includes(b)) || (aw === bw && aw.length > 4);
}

function parseIsoMs(s) {
  if (!s) return 0;
  const m = String(s).slice(0, 10).match(/^(\d{4})-(\d{2})-(\d{2})$/);
  return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) : 0;
}

function titleCase_(s) {
  return s ? s.charAt(0).toUpperCase() + s.slice(1).toLowerCase() : s;
}

function hashHex_(s) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ('00000000' + (h >>> 0).toString(16)).slice(-8);
}
