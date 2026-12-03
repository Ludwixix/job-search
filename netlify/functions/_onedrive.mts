const SEVEN_DAYS_MS = 7 * 24 * 60 * 60 * 1000;

export interface OneDriveUploadResult {
  id: string;
  name: string;
  webUrl?: string;
  uploadedAt: string;
  expiresAt: string;
}

export function isOneDriveConfigured(): boolean {
  const token = String(Netlify.env.get("ONEDRIVE_ACCESS_TOKEN") || "").trim();
  const refresh = String(Netlify.env.get("ONEDRIVE_REFRESH_TOKEN") || "").trim();
  const clientId = String(Netlify.env.get("ONEDRIVE_CLIENT_ID") || "").trim();
  const webhook = String(Netlify.env.get("ONEDRIVE_WEBHOOK_URL") || "").trim();
  return Boolean(token || (refresh && clientId) || webhook);
}

async function getGraphAccessToken(): Promise<string> {
  const direct = String(Netlify.env.get("ONEDRIVE_ACCESS_TOKEN") || "").trim();
  if (direct) return direct;

  const refresh = String(Netlify.env.get("ONEDRIVE_REFRESH_TOKEN") || "").trim();
  const clientId = String(Netlify.env.get("ONEDRIVE_CLIENT_ID") || "").trim();
  const clientSecret = String(Netlify.env.get("ONEDRIVE_CLIENT_SECRET") || "").trim();
  const tenant = String(Netlify.env.get("ONEDRIVE_TENANT_ID") || "common").trim();
  if (!refresh || !clientId) {
    throw new Error("OneDrive not configured (missing ONEDRIVE_ACCESS_TOKEN or ONEDRIVE_REFRESH_TOKEN + ONEDRIVE_CLIENT_ID)");
  }

  const form = new URLSearchParams({
    client_id: clientId,
    grant_type: "refresh_token",
    refresh_token: refresh,
    scope: "Files.ReadWrite offline_access"
  });
  if (clientSecret) form.set("client_secret", clientSecret);

  const resp = await fetch(`https://login.microsoftonline.com/${encodeURIComponent(tenant)}/oauth2/v2.0/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: form.toString(),
    signal: AbortSignal.timeout(15_000)
  });
  const data = (await resp.json().catch(() => ({}))) as Record<string, any>;
  if (!resp.ok || !data.access_token) {
    throw new Error(`OneDrive token refresh failed (${resp.status}): ${data.error_description || data.error || "unknown"}`);
  }
  return String(data.access_token);
}

export async function uploadPdfToOneDrive(filename: string, pdfBytes: Uint8Array): Promise<OneDriveUploadResult> {
  const now = new Date();
  const uploadedAt = now.toISOString();
  const expiresAt = new Date(now.getTime() + SEVEN_DAYS_MS).toISOString();
  const webhook = String(Netlify.env.get("ONEDRIVE_WEBHOOK_URL") || "").trim();

  if (webhook) {
    const b64 = Buffer.from(pdfBytes).toString("base64");
    const resp = await fetch(webhook, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "upload", filename, content_base64: b64, uploaded_at: uploadedAt, expires_at: expiresAt }),
      signal: AbortSignal.timeout(20_000)
    });
    const data = (await resp.json().catch(() => ({}))) as Record<string, any>;
    if (!resp.ok) throw new Error(`OneDrive webhook upload failed (${resp.status})`);
    return {
      id: String(data.id || filename),
      name: filename,
      webUrl: data.webUrl ? String(data.webUrl) : undefined,
      uploadedAt,
      expiresAt
    };
  }

  const token = await getGraphAccessToken();
  const folder = String(Netlify.env.get("ONEDRIVE_FOLDER") || "JobSearch/CustomizedDocs")
    .replace(/^\/+|\/+$/g, "");
  const encodedPath = folder
    .split("/")
    .filter(Boolean)
    .map(encodeURIComponent)
    .concat(encodeURIComponent(filename))
    .join("/");

  const resp = await fetch(`https://graph.microsoft.com/v1.0/me/drive/root:/${encodedPath}:/content`, {
    method: "PUT",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/pdf"
    },
    body: pdfBytes,
    signal: AbortSignal.timeout(25_000)
  });
  const data = (await resp.json().catch(() => ({}))) as Record<string, any>;
  if (!resp.ok) {
    throw new Error(`OneDrive Graph upload failed (${resp.status}): ${data?.error?.message || "unknown"}`);
  }
  return {
    id: String(data.id || ""),
    name: String(data.name || filename),
    webUrl: data.webUrl ? String(data.webUrl) : undefined,
    uploadedAt,
    expiresAt
  };
}

export async function deleteOneDriveItem(itemId: string): Promise<void> {
  if (!itemId) return;
  const webhook = String(Netlify.env.get("ONEDRIVE_WEBHOOK_URL") || "").trim();
  if (webhook) {
    await fetch(webhook, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "delete", item_id: itemId }),
      signal: AbortSignal.timeout(15_000)
    }).catch(() => {});
    return;
  }

  const token = await getGraphAccessToken();
  const resp = await fetch(`https://graph.microsoft.com/v1.0/me/drive/items/${encodeURIComponent(itemId)}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}` },
    signal: AbortSignal.timeout(15_000)
  });
  if (!resp.ok && resp.status !== 404) {
    throw new Error(`OneDrive delete failed (${resp.status})`);
  }
}

export async function pruneExpiredOneDriveDocs(store: any): Promise<number> {
  if (!isOneDriveConfigured()) return 0;
  const bespokeMap = ((await store.get("bespoke_docs", { type: "json" })) as Record<string, any>) || {};
  const nowMs = Date.now();
  let deleted = 0;
  let dirty = false;

  for (const [lid, entry] of Object.entries(bespokeMap)) {
    if (!entry || typeof entry !== "object") continue;
    const files = entry.onedrive_files as Record<string, OneDriveUploadResult> | undefined;
    if (!files) continue;
    for (const [kind, info] of Object.entries(files)) {
      if (!info || !info.expiresAt) continue;
      if (Date.parse(info.expiresAt) <= nowMs) {
        try {
          await deleteOneDriveItem(info.id);
          delete files[kind];
          deleted += 1;
          dirty = true;
        } catch (err) {
          console.error(`OneDrive prune failed for ${lid}/${kind}:`, err);
        }
      }
    }
    if (dirty && Object.keys(files).length === 0) {
      entry.onedrive_status = "expired_deleted";
      entry.onedrive_deleted_at = new Date().toISOString();
    }
  }

  if (dirty) {
    await store.setJSON("bespoke_docs", bespokeMap);
  }
  return deleted;
}
