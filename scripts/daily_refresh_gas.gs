/**
 * Sam's Job Command Center — Free Daily Cloud Updater (Google Apps Script)
 *
 * Runs daily at 7:00 AM Australia/Melbourne on Google's servers (no PC or VM needed):
 *   1. Reads Sam_Job_Command_Center.html from Drive (keeps all embedded PDFs & UI intact).
 *   2. Scans Gmail READ-ONLY (last 30 days) for confirmations, interviews, rejections, and closed ads.
 *   3. Enforces active-only rules (applied <= 30d, interview/screen <= 45d, live leads <= 60d) & +7d follow-ups.
 *   4. Drops expired listings and checks Careers Victoria for new direct Melbourne IT/tech ads.
 *   5. Writes the updated state JSON back into the same Drive file ID (link never changes).
 *
 * Setup (once, ~60 seconds):
 *   1. Open https://script.google.com -> New project -> paste this file -> Save.
 *   2. Run `setupDailyTrigger` once and approve read-only Gmail + Drive permissions.
 */

const DRIVE_FILE_ID = '1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7';
const TZ = 'Australia/Melbourne';
const ACTIVE_DAYS = 30;
const STAGE_DAYS = 45;
const FOLLOWUP_DAYS = 7;

const STAGE_ORDER = { saved: 0, applied: 1, screen: 2, technical: 3, final: 4, offer: 5, rejected: -1 };
const LIVE_RE = /(ACTION REQUIRED|awaiting client|interview|reschedule|offer|upcoming|next step|Call \d|technical talking points)/i;
const NOISE_RE = /(black friday|coupon|% off|newsletter|webinar|invoice|receipt|job alert|new jobs posted|strong applicant|verify (your|key)|recommended|digest|unsubscribe|\bsale\b|subscription|new activity|payment|donor|aliexpress|top tips|sapia)/i;
const JOBISH_RE = /(appl|interview|screen|assess|candidate|position|role|recruit|reference|closed)/i;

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

function dailyRefresh() {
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
  const now = new Date();
  const todayIso = Utilities.formatDate(now, TZ, 'yyyy-MM-dd');
  const todayMs = parseIsoMs(todayIso);

  const active = Array.isArray(state.active) ? state.active : [];
  const archSample = Array.isArray(state.archive_sample) ? state.archive_sample : [];
  const known = active.concat(archSample);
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
        updated_at: it.date
      };
      active.push(row);
      known.push(row);
      gmailLog.new.push(it.company + ' – ' + it.role);
      return;
    }

    if (!existing || !active.includes(existing)) return;

    if (it.kind === 'interview' && (STAGE_ORDER[existing.status] || 0) >= 0 && (STAGE_ORDER[existing.status] || 0) < 2) {
      existing.status = 'screen';
      existing.highest_stage = 'screen';
      existing.last_activity = it.date;
      existing.notes = ((existing.notes || '') + ' | Interview email ' + it.date + ': ' + it.subject.slice(0, 60)).replace(/^ \| /, '');
      gmailLog.updated.push(existing.company + ' → screen');
    } else if (it.kind === 'rejected' && existing.status !== 'rejected') {
      existing.status = 'rejected';
      gmailLog.rejected.push(existing.company);
    } else if (it.kind === 'closed') {
      existing.close_reason = 'posting closed';
      existing.closed_on = it.date;
      gmailLog.closed.push(existing.company);
    }
  });

  // 2) Active-only filter & archive rollup
  const keep = [];
  let archivedNow = 0;
  active.forEach(r => {
    const why = classifyArchive_(r, todayMs);
    if (why) {
      archivedNow += 1;
      state.archived = (state.archived || 0) + 1;
      archSample.push({ company: r.company, role: r.role, status: r.status, created_at: r.created_at, archive_reason: why });
      if (state.metrics && state.metrics.reasons) {
        state.metrics.reasons[why] = (state.metrics.reasons[why] || 0) + 1;
      }
    } else {
      keep.push(enrichRow_(r, todayMs));
    }
  });
  keep.sort((a, b) => (a.priority - b.priority) || ((STAGE_ORDER[b.status] || 0) - (STAGE_ORDER[a.status] || 0)) || (a.age_days - b.age_days));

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

  // 4) Update state and write back to Drive in-place
  state.today = todayIso;
  state.generated = Utilities.formatDate(now, TZ, 'dd MMM yyyy HH:mm') + ' (auto)';
  state.active = keep;
  state.archive_sample = archSample.slice(-400);
  state.listings = listings;
  state.last_run = {
    date: todayIso,
    active: keep.length,
    archived_now: archivedNow,
    archive_total: state.archived || archSample.length,
    gmail: gmailLog,
    new_careers_vic: extraVic.length
  };

  const jsonSafe = JSON.stringify(state).replace(/<\//g, '<\\/');
  const updatedHtml = html.slice(0, i0 + startTag.length) + jsonSafe + html.slice(i1);
  file.setContent(updatedHtml);
  Logger.log(JSON.stringify(state.last_run));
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

function enrichRow_(r, todayMs) {
  const c = parseIsoMs(r.created_at);
  const age = c ? Math.floor((todayMs - c) / 864e5) : 0;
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
