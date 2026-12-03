import { getDeployStore, getStore } from "@netlify/blobs";
import type { Context } from "@netlify/functions";
import fs from "node:fs";
import path from "node:path";

const TZ = "Australia/Melbourne";
const SEEK_API = "https://www.seek.com.au/api/jobsearch/v5/search";
const HOSPITALITY_RE = /\b(hospitality|barista|bartender|bartending|chef|sous chef|kitchen hand|waiter|waitress|waitstaff|cafe|café|restaurant|bistro|pub|tavern|nightclub|food & beverage|f&b|dishhand|sommelier|rsa)\b/i;
const DISALLOWED_RE = /\b(wwcc|working with children|rsa|az-104|forklift licence required|hr licence|mc licence|hc licence|nv1|nv2|negative vetting|baseline clearance)\b/i;
const NEAR_SUBURBS = [
  "balaclava", "st kilda", "elwood", "caulfield", "prahran", "windsor", "south yarra",
  "port melbourne", "south melbourne", "southbank", "malvern", "armadale", "toorak",
  "brighton", "elsternwick", "ripponlea", "cremorne", "richmond", "collingwood",
  "melbourne cbd", "docklands", "moorabbin", "bentleigh", "carnegie", "oakleigh",
  "chadstone", "hawthorn", "kew", "albert park", "middle park"
];

const SCOUT_QUERIES: Array<[string, string, string, string]> = [
  ["A", "Microsoft 365 Intune Systems Engineer", "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf", "Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf"],
  ["A", "Level 2 Level 3 Service Desk IT Support", "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf", "Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf"],
  ["A", "Field Technician Cabling Telecommunications", "Sam_Ludwig_Resume_Telecoms_Field.pdf", "Sam_Ludwig_Cover_Letter_Telecoms_Field.pdf"],
  ["B", "Storeperson Warehouse Melbourne", "Sam_Ludwig_Resume_Logistics_Storeperson.pdf", "Sam_Ludwig_Cover_Letter_Logistics_Storeperson.pdf"]
];

export function todayMelbourne(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(new Date());
}

export function nowMelbourneIso(): string {
  return new Date().toLocaleString("sv-SE", { timeZone: TZ }).replace(" ", "T") + "+11:00";
}

export function getPipelineStore(context?: Context) {
  const isProd = !context?.deploy?.context || context.deploy.context === "production";
  return isProd ? getStore("jcc-pipeline") : getDeployStore("jcc-pipeline");
}

function readSeedJsonl(relPath: string): any[] {
  try {
    const full = path.join(process.cwd(), relPath);
    if (!fs.existsSync(full)) return [];
    return fs.readFileSync(full, "utf-8")
      .split("\n")
      .filter((l) => l.trim().length > 0)
      .map((l) => JSON.parse(l));
  } catch {
    return [];
  }
}

function readSeedJson(relPath: string, fallback: any): any {
  try {
    const full = path.join(process.cwd(), relPath);
    if (!fs.existsSync(full)) return fallback;
    return JSON.parse(fs.readFileSync(full, "utf-8"));
  } catch {
    return fallback;
  }
}

export async function loadPipelineState(context?: Context) {
  const store = getPipelineStore(context);
  let active = await store.get("active", { type: "json" }) as any[] | null;
  let archive = await store.get("archive", { type: "json" }) as any[] | null;
  let listings = await store.get("listings", { type: "json" }) as any[] | null;
  let lastRun = await store.get("last_run", { type: "json" }) as Record<string, any> | null;
  const gasCfg = readSeedJson("data/gas_config.json", {});

  let seeded = false;
  if (!Array.isArray(active)) {
    active = readSeedJsonl("data/applications.jsonl");
    await store.setJSON("active", active);
    seeded = true;
  }
  if (!Array.isArray(archive)) {
    archive = [];
    await store.setJSON("archive", archive);
  }
  if (!Array.isArray(listings)) {
    listings = readSeedJson("data/listings.json", []);
    await store.setJSON("listings", listings);
    seeded = true;
  }
  if (!lastRun || typeof lastRun !== "object") {
    lastRun = readSeedJson("data/last_run.json", { date: todayMelbourne() });
    await store.setJSON("last_run", lastRun);
  }

  return { store, active, archive, listings, lastRun, gasCfg, seeded };
}

function normStr(s: string): string {
  return (s || "").toLowerCase().replace(/[^a-z0-9 ]/g, "").trim();
}

function isNearLoc(loc: string): boolean {
  const low = (loc || "").toLowerCase();
  if (low === "melbourne vic" || low === "melbourne, vic") return true;
  return NEAR_SUBURBS.some((sub) => low.includes(sub));
}

function parseHourlyRate(pay: string): number | null {
  const m = (pay || "").toLowerCase().match(/\$\s*(\d+(?:\.\d+)?)\s*(?:[-–]\s*\$?\s*(\d+(?:\.\d+)?))?\s*(?:\/|\s*per\s*)?(?:hr|hour|p\.?h\.?)/);
  if (!m) return null;
  return Number(m[2] || m[1]);
}

export async function runSeekScout(listings: any[], active: any[], maxNew = 6) {
  const today = todayMelbourne();
  const kept: any[] = [];
  const seenIds = new Set<string>();
  const seenPairs = new Set<string>(
    active.map((a) => `${normStr(a.company)}|${normStr(a.role)}`)
  );
  let pruned = 0;

  for (const l of listings) {
    if (l.closes && String(l.closes).slice(0, 10) < today) {
      pruned += 1;
      continue;
    }
    const m = String(l.apply_url || "").match(/seek\.com(?:\.au)?\/job\/(\d+)/i);
    if (m) seenIds.add(m[1]);
    seenPairs.add(`${normStr(l.company)}|${normStr(l.role)}`);
    kept.push(l);
  }

  const added: any[] = [];
  const errors: string[] = [];

  for (const [track, keywords, resumePdf, coverPdf] of SCOUT_QUERIES) {
    if (added.length >= maxNew) break;
    try {
      const qs = new URLSearchParams({
        siteKey: "AU-Main",
        sourcesystem: "houston",
        where: "Melbourne VIC",
        pageSize: "10",
        keywords
      });
      const res = await fetch(`${SEEK_API}?${qs.toString()}`, {
        headers: { "User-Agent": "Mozilla/5.0", Accept: "application/json" }
      });
      if (!res.ok) {
        errors.push(`${keywords}: HTTP ${res.status}`);
        continue;
      }
      const payload = await res.json() as { data?: any[] };
      for (const j of payload.data || []) {
        if (added.length >= maxNew) break;
        const jid = String(j.id || "").trim();
        if (!/^\d+$/.test(jid) || seenIds.has(jid)) continue;
        const company = String(j.advertiser?.description || "").trim();
        const role = String(j.title || "").trim();
        if (!company || !role) continue;
        const pair = `${normStr(company)}|${normStr(role)}`;
        if (seenPairs.has(pair)) continue;

        const teaser = String(j.teaser || "").trim();
        const pay = String(j.salaryLabel || "").trim();
        const wtype = Array.isArray(j.workTypes) && j.workTypes.length ? j.workTypes.join(", ") : "Full Time";
        const loc = String(j.locations?.[0]?.label || "Melbourne VIC");
        const blob = `${company} ${role} ${teaser}`;
        if (HOSPITALITY_RE.test(blob) || DISALLOWED_RE.test(blob)) continue;
        if (wtype.toLowerCase().includes("casual")) {
          const hr = parseHourlyRate(pay);
          if (hr !== null && hr < 33.05) continue;
        }
        const near = isNearLoc(loc);
        if (track === "B" && !near) continue;

        seenIds.add(jid);
        seenPairs.add(pair);
        const row = {
          id: `L-seek-${jid}`,
          track,
          near,
          company,
          role,
          pay: pay || (wtype.toLowerCase().includes("full") ? "Market FT" : "Confirm >= $33.05/hr"),
          type: wtype,
          location: loc,
          apply_url: `https://www.seek.com.au/job/${jid}`,
          apply_label: "Apply on SEEK",
          channel_type: "seek_direct",
          resume_pdf: resumePdf,
          cover_letter_pdf: coverPdf,
          posted: String(j.listingDate || today).slice(0, 10),
          closes: null,
          first_seen: today,
          last_verified: today,
          fit: track === "A" ? 4 : 3,
          notes: teaser.slice(0, 220) || `Auto-scouted live SEEK ad (${loc}).`,
          gaps: "Verify exact duties & salary band on SEEK ad before submitting."
        };
        kept.push(row);
        added.push(row);
      }
    } catch (err) {
      errors.push(`${keywords}: ${String(err)}`);
    }
  }

  return { listings: kept, added, pruned, errors };
}

export async function forwardToGas(gasUrl: string, payload: Record<string, any>) {
  if (!gasUrl) return;
  try {
    await fetch(gasUrl, {
      method: "POST",
      headers: { "Content-Type": "text/plain;charset=utf-8" },
      body: JSON.stringify(payload)
    });
  } catch {
    // Non-fatal: Netlify Blobs remains authoritative if GAS times out
  }
}
