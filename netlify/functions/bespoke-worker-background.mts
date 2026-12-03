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
const MODEL = "anthropic/claude-sonnet-4.5";
const FALLBACK_MODEL = "openai/gpt-4o-mini";

const BANNED_RE = /\b(AZ-104|RSA|WWCC|Working with Children|MS-102|MD-102|SC-300|CompTIA|CCNA)\b/gi;
const SLOP_RE = /\b(leverage|synerg(?:y|ies|istic)|spearhead(?:ed|ing)?|dynamic self-starter|results-driven professional|proven track record of excellence|hit the ground running|passionate about|highly motivated|tailored for this role|ATS[- ]friendly)\b/i;

function readMasterProfile(): string {
  for (const rel of ["profile/master_profile.md", "profile/fact_inventory.json"]) {
    const full = path.join(process.cwd(), rel);
    if (fs.existsSync(full)) return fs.readFileSync(full, "utf-8");
  }
  return "";
}

async function renderTextToA4Pdf(title: string, markdown: string, maxPages = 2): Promise<Uint8Array> {
  const doc = await PDFDocument.create();
  const fontReg = await doc.embedFont(StandardFonts.Helvetica);
  const fontBold = await doc.embedFont(StandardFonts.HelveticaBold);

  const pageW = 595.28; // A4 width pt
  const pageH = 841.89; // A4 height pt
  const marginX = 46;
  const marginTop = 44;
  const marginBottom = 42;
  const maxW = pageW - marginX * 2;

  let page = doc.addPage([pageW, pageH]);
  let y = pageH - marginTop;

  const ensureSpace = (needed: number) => {
    if (y - needed < marginBottom) {
      if (doc.getPageCount() >= maxPages) return false;
      page = doc.addPage([pageW, pageH]);
      y = pageH - marginTop;
    }
    return true;
  };

  const wrapAndDraw = (text: string, size: number, bold: boolean, color = rgb(0.1, 0.12, 0.16), indent = 0) => {
    const f = bold ? fontBold : fontReg;
    const words = text.replace(/\s+/g, " ").trim().split(" ");
    let line = "";
    const avail = maxW - indent;
    const lineH = size * 1.35;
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
    if (line && ensureSpace(lineH)) {
      page.drawText(line, { x: marginX + indent, y, size, font: f, color });
      y -= lineH;
    }
  };

  const lines = markdown.replace(/\r/g, "").split("\n");
  for (const raw of lines) {
    const clean = raw.replace(/\*\*(.+?)\*\*/g, "$1").replace(/`(.+?)`/g, "$1").trim();
    if (!clean) {
      y -= 5;
      continue;
    }
    if (clean.startsWith("# ")) {
      wrapAndDraw(clean.slice(2), 16, true, rgb(0.05, 0.15, 0.32));
      y -= 2;
    } else if (clean.startsWith("## ")) {
      y -= 5;
      if (ensureSpace(20)) {
        wrapAndDraw(clean.slice(3).toUpperCase(), 10.5, true, rgb(0.08, 0.28, 0.55));
        page.drawLine({ start: { x: marginX, y: y + 3 }, end: { x: pageW - marginX, y: y + 3 }, thickness: 0.7, color: rgb(0.75, 0.8, 0.88) });
        y -= 3;
      }
    } else if (clean.startsWith("### ")) {
      y -= 2;
      wrapAndDraw(clean.slice(4), 10, true, rgb(0.1, 0.12, 0.16));
    } else if (clean.startsWith("- ") || clean.startsWith("* ")) {
      wrapAndDraw("• " + clean.slice(2), 9.5, false, rgb(0.14, 0.16, 0.2), 10);
    } else {
      wrapAndDraw(clean, 9.5, false, rgb(0.14, 0.16, 0.2));
    }
  }

  doc.setTitle(title);
  return await doc.save();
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
      temperature: 0.25,
      response_format: { type: "json_object" },
      messages: [
        { role: "system", content: systemPrompt },
        { role: "user", content: userPrompt }
      ]
    })
  });
  if (!res.ok) {
    const txt = await res.text().catch(() => "");
    throw new Error(`OpenRouter HTTP ${res.status}: ${txt.slice(0, 180)}`);
  }
  const data = (await res.json()) as any;
  const content = data?.choices?.[0]?.message?.content;
  if (!content) throw new Error("Empty OpenRouter response");
  return { parsed: JSON.parse(content), model: data?.model || model };
}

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
    const systemPrompt =
      "You are an expert Australian IT/Infrastructure CV & Cover Letter writer. " +
      "Output valid JSON with keys: resume_md (<=750 words, single-column markdown, Australian English, year-only dates, XYZ impact bullets, verified facts ONLY), " +
      "cover_letter_md (250-350 words, 1 page, sharp opening + 2 proof stories + clean close), and tailoring_notes (short summary). " +
      "NEVER include banned tokens (AZ-104, RSA, WWCC, MS-102, MD-102, SC-300, CompTIA, CCNA), [CONFIRM] tags, or AI buzzwords (leverage, synergy, spearheaded, highly motivated, tailored for this role).";
    const userPrompt =
      `TARGET ROLE:\nCompany: ${listing.company}\nRole: ${listing.role}\nLocation: ${listing.location || "Melbourne VIC"}\nPay: ${listing.pay || ""}\nNotes: ${listing.notes || ""}\n\n` +
      `SAM LUDWIG VERIFIED PROFILE:\n${profileText.slice(0, 12000)}`;

    let out: { parsed: any; model: string };
    try {
      out = await callOpenRouter(apiKey, MODEL, systemPrompt, userPrompt);
    } catch {
      out = await callOpenRouter(apiKey, FALLBACK_MODEL, systemPrompt, userPrompt);
    }

    const resumeMd = String(out.parsed?.resume_md || "").trim();
    const coverMd = String(out.parsed?.cover_letter_md || "").trim();
    if (!resumeMd || !coverMd) throw new Error("Missing resume_md or cover_letter_md from model");
    if (BANNED_RE.test(resumeMd + " " + coverMd)) {
      throw new Error("Draft failed banned-credential guardrail check");
    }
    if (SLOP_RE.test(resumeMd + " " + coverMd)) {
      throw new Error("Draft failed anti-AI-slop guardrail check");
    }

    const resPdfBytes = await renderTextToA4Pdf(`Sam Ludwig Resume - ${listing.company}`, resumeMd, 2);
    const covPdfBytes = await renderTextToA4Pdf(`Sam Ludwig Cover Letter - ${listing.company}`, coverMd, 1);

    await Promise.all([
      store.set(`bespoke_pdf:${listingId}:resume`, new Blob([resPdfBytes], { type: "application/pdf" })),
      store.set(`bespoke_pdf:${listingId}:cover_letter`, new Blob([covPdfBytes], { type: "application/pdf" }))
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
          uploadPdfToOneDrive(`Sam_Ludwig_Resume_${safeSlug}_${listingId}.pdf`, resPdfBytes),
          uploadPdfToOneDrive(`Sam_Ludwig_Cover_Letter_${safeSlug}_${listingId}.pdf`, covPdfBytes)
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
      model: out.model,
      finished: nowMelbourneIso(),
      resume_pdf: `netlify-blobs:${listingId}:resume`,
      cover_pdf: `netlify-blobs:${listingId}:cover_letter`,
      tailoring_notes: String(out.parsed?.tailoring_notes || ""),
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

// Served automatically by Netlify as a background function at
// /.netlify/functions/bespoke-worker-background (returns 202 immediately).
