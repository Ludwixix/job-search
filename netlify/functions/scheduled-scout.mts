import type { Config, Context } from "@netlify/functions";
import {
  forwardToGas,
  loadPipelineState,
  nowMelbourneIso,
  runSeekScout,
  todayMelbourne
} from "./_shared.mts";
import { pruneExpiredOneDriveDocs } from "./_onedrive.mts";

export default async (req: Request, context: Context) => {
  const { store, active, listings, lastRun, gasCfg } = await loadPipelineState(context);
  const scout = await runSeekScout(listings, active, 10);
  const today = todayMelbourne();
  const nextRun = {
    ...lastRun,
    date: today,
    updated_at: nowMelbourneIso(),
    active: active.length,
    seek: {
      ok: scout.errors.length === 0,
      total: scout.listings.length,
      added: scout.added.length,
      pruned: scout.pruned,
      errors: scout.errors
    }
  };
  await Promise.all([
    store.setJSON("listings", scout.listings),
    store.setJSON("last_run", nextRun)
  ]);

  const prunedOneDrive = await pruneExpiredOneDriveDocs(store);
  if (prunedOneDrive > 0) {
    console.log(`Pruned ${prunedOneDrive} expired OneDrive doc(s) (>7 days).`);
  }

  const gasUrl = String(Netlify.env.get("GAS_URL") || gasCfg?.gas_url || "").trim();
  if (gasUrl) {
    await forwardToGas(gasUrl, { action: "refresh" });
  }
  console.log("Scheduled scout complete:", JSON.stringify(nextRun.seek));
};

export const config: Config = {
  // 7:00 AM AEDT (20:00 UTC) and 2:00 PM AEDT (03:00 UTC) daily
  schedule: "0 20,3 * * *"
};
