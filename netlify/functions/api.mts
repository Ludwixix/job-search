import type { Config, Context } from "@netlify/functions";
import {
  forwardToGas,
  loadPipelineState,
  nowMelbourneIso,
  runSeekScout,
  todayMelbourne
} from "./_shared.mts";
import { pruneExpiredOneDriveDocs } from "./_onedrive.mts";

// A bespoke generation normally takes ~2 minutes; anything older than this is
// dead (the background function was killed/timed out before writing terminal
// state). Sweep those on read/write so the UI never shows a phantom job.
const BESPOKE_STALE_MS = 20 * 60 * 1000;
function sweepStaleDocs(docs: Record<string, any>): number {
  const now = Date.now();
  let n = 0;
  for (const [lid, row] of Object.entries(docs || {})) {
    if (!row || typeof row !== "object") continue;
    if ((row as any).status !== "generating") continue;
    const started = Date.parse(String((row as any).started || ""));
    if (!Number.isFinite(started) || now - started > BESPOKE_STALE_MS) {
      (docs as any)[lid] = {
        ...(row as any),
        status: "failed",
        error: (row as any).error || "Previous run was interrupted before finishing (auto-healed).",
        finished: new Date().toISOString()
      };
      n++;
    }
  }
  return n;
}

export default async (req: Request, context: Context) => {
  const url = new URL(req.url);
  const route = url.pathname.replace(/^\/api/, "") || "/";

  if (req.method === "GET" && route === "/health") {
    const { gasCfg, lastRun } = await loadPipelineState(context);
    return Response.json({
      ok: true,
      mode: "netlify",
      built_at: lastRun?.date || todayMelbourne(),
      sheet_url: gasCfg?.sheet_url || "",
      doc_url: gasCfg?.doc_url || ""
    });
  }

  if (req.method === "GET" && route === "/bespoke/status") {
    const { store } = await loadPipelineState(context);
    const docs = ((await store.get("bespoke_docs", { type: "json" })) as Record<string, any>) || {};
    if (sweepStaleDocs(docs)) await store.setJSON("bespoke_docs", docs);
    return Response.json({ ok: true, docs });
  }

  if (req.method === "GET" && route === "/seek/status") {
    const { lastRun } = await loadPipelineState(context);
    const seek = lastRun?.seek || {};
    return Response.json({
      ok: true,
      running: false,
      last_run: lastRun?.date || todayMelbourne(),
      seek,
      output: seek.total != null ? `SEEK: ${seek.total} total, +${seek.added || 0} new, ${seek.pruned || 0} pruned` : ""
    });
  }

  if (req.method === "GET" && route === "/bespoke/file") {
    const lid = String(url.searchParams.get("listing_id") || "").trim();
    const kind = String(url.searchParams.get("kind") || "resume").trim();
    if (!lid || (kind !== "resume" && kind !== "cover_letter")) {
      return Response.json({ ok: false, error: "bad params" }, { status: 400 });
    }
    const { store } = await loadPipelineState(context);
    const buf = await store.get(`bespoke_pdf:${lid}:${kind}`, { type: "arrayBuffer" });
    if (!buf) {
      return Response.json({ ok: false, error: "PDF not found in Netlify Blobs" }, { status: 404 });
    }
    const fname = `Sam_Ludwig_${kind === "cover_letter" ? "Cover_Letter" : "Resume"}_${lid}.pdf`;
    return new Response(buf, {
      status: 200,
      headers: {
        "Content-Type": "application/pdf",
        "Content-Disposition": `attachment; filename="${fname}"`
      }
    });
  }

  if (req.method === "GET" && route === "/data") {
    const { active, listings, lastRun, gasCfg } = await loadPipelineState(context);
    return Response.json({
      ok: true,
      mode: "netlify",
      today: todayMelbourne(),
      generated: nowMelbourneIso(),
      active,
      listings,
      last_run: lastRun,
      sheet_url: gasCfg?.sheet_url || "",
      doc_url: gasCfg?.doc_url || ""
    });
  }

  if (req.method === "POST") {
    const body = (await req.json().catch(() => ({}))) as Record<string, any>;
    const { store, active, archive, listings, lastRun, gasCfg } = await loadPipelineState(context);
    const gasUrl = String(Netlify.env.get("GAS_URL") || gasCfg?.gas_url || "").trim();
    const today = todayMelbourne();
    const nowIso = nowMelbourneIso();

    if (route === "/bespoke" || route === "/bespoke/generate") {
      const listingId = String(body.listing_id || "").trim();
      if (!listingId) {
        return Response.json({ ok: false, error: "missing listing_id" }, { status: 400 });
      }
      const home = String(Netlify.env.get("HOME_SERVER_URL") || "").trim();
      if (home) {
        const target = `${home.replace(/\/$/, "")}/api/bespoke`;
        try {
          const upstream = await fetch(target, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
            signal: AbortSignal.timeout(30_000),
          });
          const payload = await upstream.json().catch(() => ({}));
          return Response.json(payload, { status: upstream.status });
        } catch (err: any) {
          return Response.json({ ok: false, error: `home server unreachable: ${String(err?.message || err).slice(0, 200)}` }, { status: 502 });
        }
      }
      const bespokeMap = ((await store.get("bespoke_docs", { type: "json" })) as Record<string, any>) || {};
      sweepStaleDocs(bespokeMap);
      const listing = listings.find((l) => String(l.id) === listingId);
      bespokeMap[listingId] = {
        listing_id: listingId,
        company: listing?.company || "",
        role: listing?.role || "",
        status: "generating",
        started: nowIso
      };
      await store.setJSON("bespoke_docs", bespokeMap);
      const workerUrl = `${url.origin}/.netlify/functions/bespoke-worker-background`;
      const bgResp = await fetch(workerUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(10_000)
      });
      if (!bgResp.ok && bgResp.status !== 202) {
        const txt = await bgResp.text().catch(() => "");
        return Response.json({ ok: false, error: `Worker trigger HTTP ${bgResp.status}: ${txt.slice(0, 160)}` }, { status: 502 });
      }
      return Response.json({ ok: true, status: "started", listing_id: listingId }, { status: 202 });
    }
    if (route.startsWith("/bespoke/")) {
      // Proxy bespoke file/status reads to the home server as well.
      const home = String(Netlify.env.get("HOME_SERVER_URL") || "").trim();
      if (!home) return Response.json({ ok: false, error: "HOME_SERVER_URL not configured" }, { status: 503 });
      const qs = url.search || "";
      const target = `${home.replace(/\/$/, "")}/api${route}${qs}`;
      try {
        const upstream = await fetch(target, { signal: AbortSignal.timeout(15_000) });
        if (route === "/bespoke/file") {
          const buf = await upstream.arrayBuffer();
          return new Response(buf, {
            status: upstream.status,
            headers: { "Content-Type": upstream.headers.get("content-type") || "application/pdf" },
          });
        }
        const payload = await upstream.json().catch(() => ({}));
        return Response.json(payload, { status: upstream.status });
      } catch (err: any) {
        return Response.json({ ok: false, error: `home server unreachable: ${String(err?.message || err).slice(0, 200)}` }, { status: 502 });
      }
    }
    if (route === "/applications") {
      const id = String(body.id || `n${Date.now().toString(36)}`);
      const row = {
        id,
        listing_id: body.listing_id || "",
        company: String(body.company || "").trim(),
        role: String(body.role || "").trim(),
        status: String(body.status || "applied"),
        highest_stage: String(body.status || "applied"),
        channel: String(body.channel || "direct"),
        resume_variant: String(body.resume_variant || ""),
        fit_score: body.fit_score ?? null,
        url: String(body.url || ""),
        notes: String(body.notes || ""),
        created_at: today,
        updated_at: nowIso,
        age_days: 0
      };
      active.push(row);
      await store.setJSON("active", active);
      context.waitUntil(forwardToGas(gasUrl, { action: "apply", ...row }));
      return Response.json({ ok: true, application: row });
    }

    if (route === "/applications/update") {
      const id = String(body.id || "").trim();
      if (!id) return Response.json({ ok: false, error: "missing id" }, { status: 400 });

      if (body.archived === false) {
        const aIdx = archive.findIndex((r) => r.id === id);
        let row = aIdx >= 0 ? archive.splice(aIdx, 1)[0] : active.find((r) => r.id === id);
        if (!row) return Response.json({ ok: false, error: "Application not found" }, { status: 404 });
        delete row.archived;
        delete row.archived_on;
        delete row.archive_reason;
        if (body.status) row.status = body.status;
        if (body.notes !== undefined) row.notes = body.notes;
        row.updated_at = nowIso;
        if (!active.some((r) => r.id === id)) active.push(row);
        await Promise.all([store.setJSON("active", active), store.setJSON("archive", archive)]);
        context.waitUntil(forwardToGas(gasUrl, { action: "update", ...body }));
        return Response.json({ ok: true, application: row });
      }

      const idx = active.findIndex((r) => r.id === id);
      if (idx < 0) return Response.json({ ok: false, error: "Application not found" }, { status: 404 });
      const row = { ...active[idx], ...body, updated_at: nowIso };
      if (body.archived) {
        row.archived = true;
        row.archived_on = today;
        active.splice(idx, 1);
        archive.push(row);
      } else {
        active[idx] = row;
      }
      await Promise.all([store.setJSON("active", active), store.setJSON("archive", archive)]);
      context.waitUntil(forwardToGas(gasUrl, { action: "update", ...body }));
      return Response.json({ ok: true, application: row });
    }

    if (route === "/sync-ui") {
      const ov = (body.ov || {}) as Record<string, any>;
      let created = 0;
      let updated = 0;
      for (const [k, v] of Object.entries(ov)) {
        if (!v || typeof v !== "object") continue;
        const targetId = v.server_id || k;
        const idx = active.findIndex((r) => r.id === targetId);
        if (idx >= 0) {
          if (v.status) active[idx].status = v.status;
          if (v.note !== undefined) active[idx].notes = v.note;
          if (v.followed_at) active[idx].followed_at = v.followed_at;
          active[idx].updated_at = nowIso;
          updated += 1;
        } else if (v.company && v.role && !v.archived) {
          active.push({
            id: targetId,
            company: v.company,
            role: v.role,
            status: v.status || "applied",
            highest_stage: v.status || "applied",
            channel: v.channel || "direct",
            url: v.url || "",
            notes: v.note || "",
            created_at: v.applied_at || today,
            updated_at: nowIso
          });
          created += 1;
        }
      }
      await store.setJSON("active", active);
      return Response.json({ ok: true, created, updated });
    }

    if (route === "/seek/run") {
      const scout = await runSeekScout(listings, active, 8);
      const nextRun = {
        ...lastRun,
        date: today,
        updated_at: nowIso,
        active: active.length,
        seek: { ok: scout.errors.length === 0, total: scout.listings.length, added: scout.added.length, pruned: scout.pruned }
      };
      await Promise.all([
        store.setJSON("listings", scout.listings),
        store.setJSON("last_run", nextRun)
      ]);
      return Response.json({ ok: true, running: false, total: scout.listings.length, added: scout.added.length, pruned: scout.pruned });
    }

    if (route === "/refresh") {
      const scout = await runSeekScout(listings, active, 8);
      const nextRun = {
        ...lastRun,
        date: today,
        active: active.length,
        seek: { ok: scout.errors.length === 0, total: scout.listings.length, added: scout.added.length, pruned: scout.pruned }
      };
      await Promise.all([
        store.setJSON("listings", scout.listings),
        store.setJSON("last_run", nextRun)
      ]);
      context.waitUntil(pruneExpiredOneDriveDocs(store));
      context.waitUntil(forwardToGas(gasUrl, { action: "refresh" }));
      return Response.json({ ok: true, summary: { active: active.length, listings: scout.listings.length, added: scout.added.length } });
    }
  }

  return Response.json({ ok: false, error: `Unknown route: ${route}` }, { status: 404 });
};

export const config: Config = {
  path: "/api/*"
};
