import type { Context } from "@netlify/functions";
import { PDFDocument, StandardFonts, rgb } from "pdf-lib";
import fs from "node:fs";
import path from "node:path";
import { getPipelineStore, loadPipelineState, nowMelbourneIso } from "./_shared.mts";
import { isOneDriveConfigured, uploadPdfToOneDrive } from "./_onedrive.mts";

async function upsertBespokeDoc(store: any, listingId: string, record: Record<string, any>) {
  const latest = ((await store.get("bespoke_docs", { type: "json" })) as Record<string, any>) || {};
  latest[listingId] = record;
  await store.setJSON("bespoke_docs", latest);
}

const OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions";
const WRITER_MODEL = "anthropic/claude-sonnet-4.5";
const REVIEWER_MODEL = "anthropic/claude-sonnet-4.5";
const FALLBACK_MODEL = "openai/gpt-4o-mini";

const BANNED_RE = /\b(RSA|WWCC|Working with Children|MS-102|MD-102|SC-300|CompTIA|CCNA)\b/gi;
const SLOP_RE = /\b(leverage|synerg(?:y|ies|istic)|spearhead(?:ed|ing)?|dynamic self-starter|results-driven professional|proven track record of excellence|hit the ground running|passionate about|highly motivated|tailored for this role|ATS[- ]friendly|bespoke)\b/i;

function readMasterProfile(): string {
  // Prefer the Sam-designated full master resume (single source of truth,
  // includes CSM/ISO-27001 training + timeline rules). Fall back to the thin
  // profile, then the fact inventory.
  for (const rel of [
    "resumes/Sam_Ludwig_Master_Resume_LLM_Source_2026-12.md",
    "profile/master_profile.md",
    "profile/fact_inventory.json",
  ]) {
    const full = path.join(process.cwd(), rel);
    if (fs.existsSync(full)) return fs.readFileSync(full, "utf-8");
  }
  return "";
}

// Authoritative certifications (from profile/fact_inventory.json). Appended
// to the recruiter prompt verbatim so the reviewer never flags these as
// fabrications - they ARE verified.
const AUTHORITATIVE_CERTS = [
  "Microsoft Certified: Azure Fundamentals (AZ-900)",
  "Microsoft Certified: Azure Administrator Associate (AZ-104)",
  "ITIL 4 Foundation",
  "Certified ScrumMaster (CSM)",
  "ISO 27001 Compliance Training",
  "ACMA Open Cabler Registration (TITAB T63375, valid through 05/11/2029)",
  "White Card (CPCCWHS101)",
  "Full Victorian Driver's Licence (Manual & Automatic) + own reliable vehicle",
];

function cleanMarkdownInline(raw: string): string {
  return raw
    // Convert [label](url) -> label (strip raw markdown link syntax)
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$1")
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/__(.+?)__/g, "$1")
    .replace(/`(.+?)`/g, "$1")
    .replace(/\*([^*]+)\*/g, "$1")
    .trim();
}

async function renderTextToA4Pdf(
  title: string,
  markdown: string,
  maxPages = 2
): Promise<{ bytes: Uint8Array; overflowed: boolean; pageCount: number }> {
  const tryRender = async (baseSize: number) => {
    const doc = await PDFDocument.create();
    const fontReg = await doc.embedFont(StandardFonts.Helvetica);
    const fontBold = await doc.embedFont(StandardFonts.HelveticaBold);

    const pageW = 595.28; // A4 width pt
    const pageH = 841.89; // A4 height pt
    const marginX = 44;
    const marginTop = 40;
    const marginBottom = 38;
    const maxW = pageW - marginX * 2;

    let page = doc.addPage([pageW, pageH]);
    let y = pageH - marginTop;
    let overflowed = false;

    const ensureSpace = (needed: number) => {
      if (y - needed < marginBottom) {
        if (doc.getPageCount() >= maxPages) {
          overflowed = true;
          return false;
        }
        page = doc.addPage([pageW, pageH]);
        y = pageH - marginTop;
      }
      return true;
    };

    const wrapAndDraw = (
      text: string,
      size: number,
      bold: boolean,
      color = rgb(0.1, 0.12, 0.16),
      indent = 0
    ) => {
      const f = bold ? fontBold : fontReg;
      const words = text.replace(/\s+/g, " ").trim().split(" ");
      let line = "";
      const avail = maxW - indent;
      const lineH = size * 1.32;
      for (const w of words) {
        const test = line ? `${line} ${w}` : w;
        if (f.widthOfTextAtSize(test, size) > avail && line) {
          if (!ensureSpace(lineH)) return;
          page.drawText(line, { x: marginX + indent, y, size, font: f, color });
          y -= lineH;
          line = w;
        } else {
          line = test;
        }
      }
      if (line) {
        if (!ensureSpace(lineH)) return;
        page.drawText(line, { x: marginX + indent, y, size, font: f, color });
        y -= lineH;
      }
    };

    const lines = markdown.replace(/\r/g, "").split("\n");
    for (const raw of lines) {
      const trimmed = raw.trim();
      // Skip markdown horizontal rules (---, ***, ___) so they never print literally
      if (/^([-*_])\1{2,}$/.test(trimmed)) {
        y -= 3;
        continue;
      }
      const clean = cleanMarkdownInline(trimmed);
      if (!clean) {
        y -= 4;
        continue;
      }
      if (clean.startsWith("# ")) {
        wrapAndDraw(clean.slice(2), baseSize + 6.5, true, rgb(0.05, 0.15, 0.32));
        y -= 2;
      } else if (clean.startsWith("## ")) {
        y -= 4;
        // Require at least 42pt so a section heading is never orphaned at the bottom of a page
        if (ensureSpace(42)) {
          wrapAndDraw(clean.slice(3).toUpperCase(), baseSize + 1, true, rgb(0.08, 0.28, 0.55));
          page.drawLine({
            start: { x: marginX, y: y + 3 },
            end: { x: pageW - marginX, y: y + 3 },
            thickness: 0.7,
            color: rgb(0.75, 0.8, 0.88)
          });
          y -= 3;
        }
      } else if (clean.startsWith("### ")) {
        y -= 2;
        if (ensureSpace(30)) {
          wrapAndDraw(clean.slice(4), baseSize + 0.5, true, rgb(0.1, 0.12, 0.16));
        }
      } else if (clean.startsWith("- ") || clean.startsWith("* ") || clean.startsWith("• ")) {
        const body = clean.replace(/^[-*•]\s+/, "");
        wrapAndDraw("• " + body, baseSize, false, rgb(0.14, 0.16, 0.2), 10);
      } else {
        wrapAndDraw(clean, baseSize, false, rgb(0.14, 0.16, 0.2));
      }
    }

    doc.setTitle(title);
    return { bytes: await doc.save(), overflowed, pageCount: doc.getPageCount() };
  };

  // Try comfortable 9.5pt first; if it overflows maxPages, step down to 8.8pt then 8.3pt
  for (const sz of [9.5, 8.8, 8.3]) {
    const res = await tryRender(sz);
    if (!res.overflowed) return res;
  }
  return await tryRender(8.3);
}

async function callOpenRouter(apiKey: string, model: string, systemPrompt: string, userPrompt: string) {
  const res = await fetch(OPENROUTER_URL, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey}`,
      "HTTP-Referer": "https://job-dashboard-sam.netlify.app",
      "X-Title": "Sam Job Command Center"
    },
    body: JSON.stringify({
      model,
      temperature: 0.2,
      response_format: { type: "json_object" },
      messages: [
        { role: "system", content: systemPrompt },
        { role: "user", content: userPrompt }
      ]
    })
  });
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(`OpenRouter ${res.status}: ${errText.slice(0, 300)}`);
  }
  const data = (await res.json()) as any;
  const content = data?.choices?.[0]?.message?.content;
  if (!content) throw new Error("Empty OpenRouter response");
  return { parsed: JSON.parse(content), model: data?.model || model };
}

function deterministicCheck(resumeMd: string, coverMd: string): string[] {
  const issues: string[] = [];
  const combined = resumeMd + "\n" + coverMd;
  const banned = combined.match(BANNED_RE);
  if (banned) issues.push(`Banned/unheld token(s): ${[...new Set(banned)].join(", ")}`);
  const slop = combined.match(SLOP_RE);
  if (slop) issues.push(`AI buzzword(s) found: ${[...new Set(slop)].join(", ")}`);
  if (/\[[^\]]+\]\([^)]+\)/.test(combined)) {
    issues.push("Contains raw Markdown link syntax [label](url) — use plain domain text like linkedin.com/in/sam-ludwig");
  }
  if (/^\s*([-*_])\1{2,}\s*$/m.test(combined)) {
    issues.push("Contains raw '---' horizontal rule lines — omit '---' dividers");
  }
  if (/\b(withdraw|withdrawal|withdrawing|not proceed with my application)\b/i.test(combined)) {
    issues.push("Do not produce a withdrawal/refusal letter — produce a normal application (resume + cover letter). If the role is a stretch, emphasise honestly transferable skills.");
  }
  const resWords = resumeMd.trim().split(/\s+/).length;
  const covWords = coverMd.trim().split(/\s+/).length;
  // The real constraint is 2 A4 pages (enforced by the render overflow check).
  // The word cap is a guardrail only; Sonnet lands ~640-760 words, so cap at 780
  // instead of rejecting legitimate 2-page resumes at 680.
  if (resWords > 780) issues.push(`Resume too long (${resWords} words; trim to <= 760 words — the renderer keeps it to 2 A4 pages)`);
  if (covWords > 400) issues.push(`Cover letter too long (${covWords} words; trim to <= 360 words to fit on 1 A4 page)`);
  return issues;
}

// Strip reviewer false positives (plain URLs misread as markdown, an ad-derived
// headline title read as a held title, year-only end dates read as December,
// and held credentials flagged as fabrication). Mirrors the Python filter.
function filterFalsePositiveBlockers(
  blockers: string[],
  resumeMd: string,
  coverMd: string,
  listing: any
): { kept: string[]; dropped: string[] } {
  const text = resumeMd + "\n" + coverMd;
  const hasMdLink = /\[[^\]]+\]\([^)]+\)/.test(text);
  const role = String((listing && (listing.role || listing.title)) || "").toLowerCase();
  const yearOnly = /\b20\d{2}\s*[-\u2013]\s*20\d{2}\b/.test(resumeMd);
  const gap = /career\s+transition|availability\s*(?:&|and)\s*transition/i.test(resumeMd);
  const heldCues = ["acma", "cabler", "white card", "cpccwhs101", "az-900", "az-104",
    "itil", "csm", "iso 27001", "driver", "vehicle", "licence", "license"];
  const kept: string[] = [];
  const dropped: string[] = [];
  for (const b of blockers) {
    const bl = b.toLowerCase();
    let fp = false;
    if ((bl.includes("markdown link") || bl.includes("raw markdown") || bl.includes("[text](url)")) && !hasMdLink) {
      fp = true;
    } else if (role && bl.includes(role) && (bl.includes("invented job title") || bl.includes("never held") || bl.includes("claimed job title") || bl.includes("job title"))) {
      fp = true;
    } else if (yearOnly && gap && bl.includes("2026") && (bl.includes("december 2026") || bl.includes("through dec") || bl.includes("through december") || bl.includes("current date") || bl.includes("extends into") || bl.includes("continuing employment"))) {
      fp = true;
    } else if ((bl.includes("fabrication") || bl.includes("not held") || bl.includes("not verified") || bl.includes("unverified")) && heldCues.some((t) => bl.includes(t))) {
      fp = true;
    }
    if (fp) dropped.push(b); else kept.push(b);
  }
  return { kept, dropped };
}

const WRITER_SYSTEM =
  "You are an expert Australian IT/Infrastructure & Operations CV and Cover Letter writer. " +
  "Output valid JSON with keys: resume_md, cover_letter_md, tailoring_notes.\n" +
  "CRITICAL RULES FOR resume_md:\n" +
  "- TAILOR DIRECTLY TO THE TARGET ROLE & EMPLOYER: Rewrite the Professional Summary specifically for the target role/company/industry, and prioritise/reframe the 4-5 most relevant roles' XYZ impact bullets to match the target role's responsibilities and notes. Keep older/less relevant roles to 1 line or omit.\n" +
  "- Word budget: 480-680 words total (hard cap 760); the renderer keeps it to 2 A4 pages. Count the words before returning — if over 760, cut the least-relevant bullets/roles.\n" +
  "- NEVER produce a withdrawal/refusal letter or tell the employer you are unqualified — always output a real resume and cover letter that honestly emphasise transferable skills.\n" +
  "- Australian English, year-only dates, verified facts ONLY from the master profile. Exact role dates (copy verbatim, NEVER change years): Australia Post (2026); St John of God Health Care (2025 - 2026); Empired / Capgemini Australia (2021 - 2026); Knosys (2020 - 2021); Engage Squared (2018 - 2020); NBN HFC Project (2016 - 2017); PolaAir Commercial HVAC (2016 - 2018).\n" +
  "- Clean formatting: use '# Samuel Ludwig', '## SECTION', '### Role — Company (Years)', and '- bullet'.\n" +
  "- NEVER use raw Markdown links like [text](url) — write plain text: 'linkedin.com/in/sam-ludwig | github.com/Ludwixix'.\n" +
  "- NEVER use '---', '***', or '___' horizontal rule dividers anywhere.\n" +
  "- NEVER include banned tokens (RSA, WWCC, MS-102, MD-102, SC-300, CompTIA, CCNA), [CONFIRM] tags, or AI buzzwords (leverage, synergy, spearheaded, bespoke, highly motivated, tailored for this role).\n" +
  "CRITICAL RULES FOR cover_letter_md:\n" +
  "- 230-320 words (1 A4 page), sharp opening naming the target company and role, 2 concrete proof stories from Sam's verified history, clean sign-off, NO '---' dividers.";

const RECRUITER_SYSTEM =
  "You are a skeptical Australian technical recruiter with 15 years of experience. " +
  "Review the candidate's tailored resume and cover letter against the target job ad and verified master profile. " +
  "Your job is to catch defects and reject poor-quality drafts BEFORE they are shown to the candidate.\n" +
  "Check strictly:\n" +
  "1. FABRICATION: any employer, date, title, certification, metric, or skill not in the master profile -> BLOCKER.\n" +
  "2. FORMATTING & LENGTH: any raw markdown links [text](url), literal '---' dividers, or orphaned section headings -> BLOCKER.\n" +
  "3. TAILORING: is the Professional Summary and experience reframed for the target role/company (within what the job ad notes provide)? -> BLOCKER only if completely untailored.\n" +
  "4. QUALITY: strong XYZ impact bullets, Australian English, zero AI slop, sharp 1-page cover letter.\n" +
  "Output valid JSON ONLY: {\"verdict\":\"approved\"|\"rejected\",\"score\":0-100,\"blockers\":[...],\"warnings\":[...],\"fix_instructions\":\"...\"}. " +
  "ALLOWED FORMS that are NOT blockers: (1) a bold headline mirroring the target job title is positioning, not a claimed held title; (2) plain URLs like linkedin.com/in/sam-ludwig | github.com/Ludwixix are fine - only [text](url) markdown is a formatting issue; (3) year-only end dates like '2021 - 2026' are correct (the role ended at the May 2026 career-transition start - do NOT read 2026 as December); (4) anything listed in the AUTHORITATIVE CERTS HELD block is genuine and must never be flagged as fabrication regardless of section placement. " +
  "Approve if score >= 72 and blockers is empty.";

export default async (req: Request, context: Context) => {
  if (req.method !== "POST") {
    return Response.json({ ok: false, error: "POST required" }, { status: 405 });
  }

  const body = (await req.json().catch(() => ({}))) as Record<string, any>;
  const listingId = String(body.listing_id || "").trim();
  if (!listingId) {
    return Response.json({ ok: false, error: "missing listing_id" }, { status: 400 });
  }

  const store = getPipelineStore(context);
  const apiKey = String(Netlify.env.get("OPENROUTER_API_KEY") || "").trim();

  if (!apiKey) {
    await upsertBespokeDoc(store, listingId, {
      listing_id: listingId,
      status: "failed",
      error: "Set OPENROUTER_API_KEY in Netlify Site configuration -> Environment variables (Functions scope), then retry."
    });
    return;
  }

  const { listings } = await loadPipelineState(context);
  const listing = listings.find((l) => String(l.id) === listingId);
  if (!listing) {
    await upsertBespokeDoc(store, listingId, { listing_id: listingId, status: "failed", error: `Listing ${listingId} not found` });
    return;
  }

  await upsertBespokeDoc(store, listingId, {
    listing_id: listingId,
    company: listing.company,
    role: listing.role,
    status: "generating",
    started: nowMelbourneIso()
  });

  try {
    const profileText = readMasterProfile();
    const baseUserPrompt =
      `TODAY'S DATE: ${nowMelbourneIso().slice(0, 10)}\n` +
      `TARGET ROLE:\nCompany: ${listing.company}\nRole: ${listing.role}\nLocation: ${listing.location || "Melbourne VIC"}\nPay: ${listing.pay || ""}\nNotes: ${listing.notes || ""}\n\n` +
      `SAM LUDWIG VERIFIED PROFILE (single source of truth):\n${profileText.slice(0, 30000)}\n\n` +
      `AUTHORITATIVE CERTIFICATIONS HELD (verified, may be claimed): ${AUTHORITATIVE_CERTS.join(", ")}`;

    let resumeMd = "";
    let coverMd = "";
    let tailoringNotes = "";
    let writerModel = WRITER_MODEL;
    let review: { verdict: string; score: number; blockers: string[]; warnings: string[]; fix_instructions?: string } = {
      verdict: "rejected",
      score: 0,
      blockers: ["Not reviewed yet"],
      warnings: []
    };
    let resRender = { bytes: new Uint8Array(), overflowed: true, pageCount: 0 };
    let covRender = { bytes: new Uint8Array(), overflowed: true, pageCount: 0 };
    let repairFeedback = "";

    for (let attempt = 1; attempt <= 4; attempt++) {
      const prompt = repairFeedback
        ? `${baseUserPrompt}\n\nPREVIOUS DRAFT FAILED RECRUITER REVIEW / QUALITY GATE (Attempt ${attempt - 1}). FIX ALL OF THESE ISSUES IN THE DRAFT BELOW AND RETURN THE FIXED JSON:\n${repairFeedback}\n\nPREVIOUS RESUME:\n${resumeMd}\n\nPREVIOUS COVER LETTER:\n${coverMd}`
        : baseUserPrompt;

      let out: { parsed: any; model: string };
      try {
        out = await callOpenRouter(apiKey, WRITER_MODEL, WRITER_SYSTEM, prompt);
      } catch {
        out = await callOpenRouter(apiKey, FALLBACK_MODEL, WRITER_SYSTEM, prompt);
      }
      writerModel = out.model;
      resumeMd = String(out.parsed?.resume_md || "")
        .replace(/^\s*([-*_])\1{2,}\s*$/gm, "")
        .replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$1")
        .trim();
      coverMd = String(out.parsed?.cover_letter_md || "")
        .replace(/^\s*([-*_])\1{2,}\s*$/gm, "")
        .replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$1")
        .trim();
      tailoringNotes = String(out.parsed?.tailoring_notes || "").trim();

      if (!resumeMd || !coverMd) {
        repairFeedback = "Missing resume_md or cover_letter_md in JSON output.";
        continue;
      }

      const detIssues = deterministicCheck(resumeMd, coverMd);
      resRender = await renderTextToA4Pdf(`Sam Ludwig Resume - ${listing.company}`, resumeMd, 2);
      covRender = await renderTextToA4Pdf(`Sam Ludwig Cover Letter - ${listing.company}`, coverMd, 1);

      if (resRender.overflowed) detIssues.push("Resume overflowed 2 A4 pages and got truncated — shorten bullets/roles to <= 540 words.");
      if (covRender.overflowed) detIssues.push("Cover letter overflowed 1 A4 page and got truncated — shorten to <= 300 words.");

      if (detIssues.length > 0) {
        repairFeedback = detIssues.join("\n");
        review = { verdict: "rejected", score: 45, blockers: detIssues, warnings: [] };
        continue;
      }

      // Independent Recruiter Reviewer LLM gate
      const reviewPrompt =
        `TODAY'S DATE: ${nowMelbourneIso().slice(0, 10)}\n` +
        `TARGET JOB:\nCompany: ${listing.company}\nRole: ${listing.role}\nNotes: ${listing.notes || ""}\n\n` +
        `CANDIDATE RESUME:\n${resumeMd}\n\nCANDIDATE COVER LETTER:\n${coverMd}\n\n` +
        `VERIFIED MASTER PROFILE (ground truth):\n${profileText.slice(0, 12000)}\n\n` +
        `AUTHORITATIVE CERTIFICATIONS HELD (these ARE genuine - NEVER flag them as fabrications): ${AUTHORITATIVE_CERTS.join(", ")}`;

      const revOut = await callOpenRouter(apiKey, REVIEWER_MODEL, RECRUITER_SYSTEM, reviewPrompt);
      const rp = revOut.parsed || {};
      const rawBlockers = Array.isArray(rp.blockers) ? rp.blockers.map(String) : [];
      const warnings = Array.isArray(rp.warnings) ? rp.warnings.map(String) : [];
      const score = Number(rp.score ?? 0);
      const verdict = String(rp.verdict || "rejected").toLowerCase();
      const { kept: blockers, dropped } = filterFalsePositiveBlockers(rawBlockers, resumeMd, coverMd, listing);
      if (dropped.length) warnings.push(...dropped.map((d) => `ignored false-positive: ${d}`));

      review = {
        verdict: verdict === "approved" && score >= 72 && blockers.length === 0 ? "approved" : "rejected",
        score,
        blockers,
        warnings,
        fix_instructions: String(rp.fix_instructions || "")
      };

      if (review.verdict === "approved") {
        break;
      }
      repairFeedback =
        `Recruiter score: ${score}/100\nBlockers: ${blockers.join("; ")}\n` +
        (review.fix_instructions ? `Fix instructions: ${review.fix_instructions}` : "");
    }

    if (review.verdict !== "approved") {
      // Keep the rejected drafts downloadable so a pending_approval job is
      // inspectable (approve manually, or see exactly what was rejected).
      const haveDrafts = resRender.pageCount > 0 && covRender.pageCount > 0;
      if (haveDrafts) {
        try {
          await Promise.all([
            store.set(`bespoke_pdf:${listingId}:resume`, new Blob([resRender.bytes], { type: "application/pdf" })),
            store.set(`bespoke_pdf:${listingId}:cover_letter`, new Blob([covRender.bytes], { type: "application/pdf" }))
          ]);
        } catch {
          /* draft blobs are best-effort */
        }
      }
      await upsertBespokeDoc(store, listingId, {
        listing_id: listingId,
        company: listing.company,
        role: listing.role,
        status: "pending_approval",
        model: writerModel,
        finished: nowMelbourneIso(),
        recruiter_verdict: "rejected",
        recruiter_score: review.score,
        recruiter_blockers: review.blockers,
        recruiter_warnings: review.warnings,
        resume_pdf: haveDrafts ? `netlify-blobs:${listingId}:resume` : undefined,
        cover_pdf: haveDrafts ? `netlify-blobs:${listingId}:cover_letter` : undefined,
        draft: true,
        error: `Recruiter reviewer rejected after auto-fix (${review.score}/100): ${review.blockers.slice(0, 2).join("; ")}`
      });
      return;
    }

    await Promise.all([
      store.set(`bespoke_pdf:${listingId}:resume`, new Blob([resRender.bytes], { type: "application/pdf" })),
      store.set(`bespoke_pdf:${listingId}:cover_letter`, new Blob([covRender.bytes], { type: "application/pdf" }))
    ]);

    const safeSlug = `${listing.company || "Company"}_${listing.role || listingId}`
      .replace(/[^a-zA-Z0-9_-]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 60);
    let onedriveStatus = "not_configured";
    let onedriveError = "";
    const onedriveFiles: Record<string, any> = {};
    if (isOneDriveConfigured()) {
      try {
        const [resOd, covOd] = await Promise.all([
          uploadPdfToOneDrive(`Sam_Ludwig_Resume_${safeSlug}_${listingId}.pdf`, resRender.bytes),
          uploadPdfToOneDrive(`Sam_Ludwig_Cover_Letter_${safeSlug}_${listingId}.pdf`, covRender.bytes)
        ]);
        onedriveFiles.resume = resOd;
        onedriveFiles.cover_letter = covOd;
        onedriveStatus = "saved";
      } catch (odErr) {
        onedriveStatus = "failed";
        onedriveError = String(odErr);
      }
    }

    await upsertBespokeDoc(store, listingId, {
      listing_id: listingId,
      company: listing.company,
      role: listing.role,
      status: "ready",
      model: writerModel,
      finished: nowMelbourneIso(),
      resume_pdf: `netlify-blobs:${listingId}:resume`,
      cover_pdf: `netlify-blobs:${listingId}:cover_letter`,
      tailoring_notes: tailoringNotes,
      recruiter_verdict: "approved",
      recruiter_score: review.score,
      recruiter_warnings: review.warnings,
      drive_file_ids: {},
      onedrive_status: onedriveStatus,
      onedrive_error: onedriveError || undefined,
      onedrive_files: onedriveFiles,
      onedrive_expires_at: onedriveFiles.resume?.expiresAt || undefined
    });
  } catch (err) {
    await upsertBespokeDoc(store, listingId, {
      listing_id: listingId,
      company: listing.company,
      role: listing.role,
      status: "failed",
      finished: nowMelbourneIso(),
      error: String(err)
    });
  }
};
