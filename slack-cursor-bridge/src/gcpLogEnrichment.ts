/**
 * Optional enrichment: when the assembled prompt looks like a Google Cloud Monitoring / Error
 * Reporting thread, query Cloud Logging (ADC / GOOGLE_APPLICATION_CREDENTIALS) and append a
 * short summary + Logs Explorer link before the agent runs.
 */

import type { Entry } from "@google-cloud/logging";

export type GcpLogEnrichmentLogger = {
  warn: (msg: string) => void;
  debug?: (e: unknown) => void;
};

function truthyEnv(name: string): boolean {
  const v = process.env[name]?.trim().toLowerCase();
  return v === "1" || v === "true" || v === "yes";
}

function parseIntEnv(name: string, fallback: number): number {
  const raw = process.env[name]?.trim();
  if (!raw) {
    return fallback;
  }
  const n = parseInt(raw, 10);
  return Number.isFinite(n) && n > 0 ? n : fallback;
}

function parseAllowedProjects(): string[] {
  const raw = process.env.BRIDGE_GCP_LOGGING_ALLOWED_PROJECTS?.trim();
  if (!raw) {
    return [];
  }
  return raw
    .split(/[,;\s]+/)
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
}

/** Decode common Slack HTML entities so `project=…` survives. */
export function decodeSlackHtmlEntities(text: string): string {
  return text
    .replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, '"');
}

export function extractProjectIdsFromText(text: string): string[] {
  const decoded = decodeSlackHtmlEntities(text);
  const ids: string[] = [];
  const seen = new Set<string>();
  const re = /[?&]project=([a-z0-9_-]+)/gi;
  let m: RegExpExecArray | null;
  while ((m = re.exec(decoded)) !== null) {
    const id = m[1]!.toLowerCase();
    if (!seen.has(id)) {
      seen.add(id);
      ids.push(id);
    }
  }
  return ids;
}

export function slackMessageTsToDate(ts: string): Date {
  const [secRaw, fracRaw = "0"] = ts.split(".");
  const sec = Number.parseInt(secRaw ?? "0", 10) || 0;
  const micro = Number.parseInt((fracRaw + "000000").slice(0, 6), 10) || 0;
  return new Date(sec * 1000 + micro / 1000);
}

/** Latest ISO timestamp on a context line that mentions Google Cloud Monitoring. */
export function extractLatestMonitoringLineIso(text: string): string | null {
  const re = /\[(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z)\][^\n]*Google Cloud Monitoring/gi;
  let last: string | null = null;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    last = m[1]!;
  }
  return last;
}

export function isLikelyGoogleCloudMonitoringPrompt(text: string): boolean {
  const t = text.toLowerCase();
  return (
    t.includes("google cloud monitoring") ||
    t.includes("console.cloud.google.com/errors") ||
    t.includes("error-reporting-notification") ||
    /\bnew error in\b/i.test(text)
  );
}

export function escapeRegexMeta(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Tokens from alert-ish text for `=~` clauses (RE2). */
export function extractKeywordsForLogFilter(alertText: string): string[] {
  let s = decodeSlackHtmlEntities(alertText);
  s = s.replace(/https?:\/\/\S+/g, " ");
  s = s.replace(/<[^|>]+\|[^>]+>/g, " ");
  const tokens = s.split(/[^\w./-]+/).filter((w) => w.length >= 4);
  const out: string[] = [];
  const seen = new Set<string>();
  for (const w of tokens) {
    const k = w.slice(0, 80);
    const low = k.toLowerCase();
    if (seen.has(low)) {
      continue;
    }
    if (/^(true|false|null|http|https|www)$/i.test(low)) {
      continue;
    }
    seen.add(low);
    out.push(k);
    if (out.length >= 8) {
      break;
    }
  }
  return out;
}

export function buildLoggingFilter(center: Date, lookbackMinutes: number, alertSnippet: string): string {
  const ms = lookbackMinutes * 60 * 1000;
  const start = new Date(center.getTime() - ms);
  const end = new Date(center.getTime() + ms);
  const startIso = start.toISOString();
  const endIso = end.toISOString();
  const timePart = `timestamp>="${startIso}" AND timestamp<="${endIso}"`;
  const keywords = extractKeywordsForLogFilter(alertSnippet);
  if (keywords.length === 0) {
    return timePart;
  }
  const ors = keywords.map((k) => {
    const pattern = escapeRegexMeta(k);
    return `(textPayload=~"${pattern}" OR jsonPayload.message=~"${pattern}" OR protoPayload.status.message=~"${pattern}")`;
  });
  return `${timePart} AND (${ors.join(" OR ")})`;
}

export function buildLogsExplorerUrl(projectId: string, queryFilter: string): string {
  const encoded = encodeURIComponent(queryFilter);
  return `https://console.cloud.google.com/logs/query;query=${encoded}?project=${encodeURIComponent(projectId)}`;
}

function pickProjectId(candidates: string[], allowed: string[]): string | null {
  if (candidates.length === 0) {
    return null;
  }
  if (allowed.length === 0) {
    return candidates[0]!;
  }
  const allow = new Set(allowed);
  for (const c of candidates) {
    if (allow.has(c.toLowerCase())) {
      return c;
    }
  }
  return null;
}

function extractAlertSnippet(fullPrompt: string): string {
  const lower = fullPrompt.toLowerCase();
  const idxMon = lower.indexOf("google cloud monitoring");
  const idxErr = lower.indexOf("console.cloud.google.com/errors");
  let idx = -1;
  if (idxMon >= 0 && idxErr >= 0) {
    idx = Math.min(idxMon, idxErr);
  } else if (idxMon >= 0) {
    idx = idxMon;
  } else if (idxErr >= 0) {
    idx = idxErr;
  } else {
    const m = /\bnew error in\b/i.exec(fullPrompt);
    idx = m ? m.index! : 0;
  }
  const start = Math.max(0, idx - 200);
  return fullPrompt.slice(start, start + 2000);
}

function resolveCenterTime(promptMessageTs: string, fullPrompt: string): Date {
  const iso = extractLatestMonitoringLineIso(fullPrompt);
  if (iso) {
    const d = new Date(iso);
    if (!Number.isNaN(d.getTime())) {
      return d;
    }
  }
  return slackMessageTsToDate(promptMessageTs);
}

function formatEntryLine(e: Entry, idx: number): string {
  const tsRaw = e.metadata.timestamp;
  let iso = "unknown-time";
  if (tsRaw instanceof Date) {
    iso = tsRaw.toISOString();
  } else if (typeof tsRaw === "string") {
    iso = tsRaw;
  } else if (tsRaw && typeof tsRaw === "object" && "seconds" in tsRaw) {
    const sec = Number((tsRaw as { seconds?: number | string }).seconds ?? 0);
    const nanos = Number((tsRaw as { nanos?: number }).nanos ?? 0);
    iso = new Date(sec * 1000 + nanos / 1e6).toISOString();
  }
  const sev = String(e.metadata.severity ?? "DEFAULT");
  let body = "";
  if (typeof e.data === "string") {
    body = e.data;
  } else if (e.data && typeof e.data === "object") {
    const m = (e.data as { message?: unknown }).message;
    if (m !== undefined) {
      body = typeof m === "string" ? m : JSON.stringify(m);
    } else {
      body = JSON.stringify(e.data);
    }
  }
  const one = body.replace(/\s+/g, " ").trim().slice(0, 480);
  return `${idx + 1}. \`${iso}\` **${sev}** — ${one || "_(no payload)_"}`;
}

function withTimeout<T>(p: Promise<T>, ms: number, label: string): Promise<T> {
  return new Promise((resolve, reject) => {
    const t = setTimeout(() => reject(new Error(`${label} timed out after ${ms}ms`)), ms);
    p.then(
      (v) => {
        clearTimeout(t);
        resolve(v);
      },
      (e) => {
        clearTimeout(t);
        reject(e);
      }
    );
  });
}

/**
 * When enabled and the prompt looks like GCP Monitoring, runs Logging `entries.list` and
 * returns a markdown section to append to the agent prompt. Otherwise returns `null`.
 */
export async function maybeBuildGcpMonitoringLogSummary(
  fullPrompt: string,
  promptMessageTs: string,
  log: GcpLogEnrichmentLogger
): Promise<string | null> {
  if (!truthyEnv("BRIDGE_GCP_LOGGING_ENABLED")) {
    return null;
  }
  if (!isLikelyGoogleCloudMonitoringPrompt(fullPrompt)) {
    return null;
  }

  const fromUrls = extractProjectIdsFromText(fullPrompt);
  const defaultProj = process.env.BRIDGE_GCP_LOGGING_DEFAULT_PROJECT?.trim().toLowerCase();
  const candidates = [...fromUrls];
  if (defaultProj && !candidates.includes(defaultProj)) {
    candidates.push(defaultProj);
  }
  const allowed = parseAllowedProjects();
  const projectId = pickProjectId(candidates, allowed);
  if (!projectId) {
    log.warn(
      "[gcp-log-enrichment] No usable GCP project id: add `project=` in Slack URLs, or set BRIDGE_GCP_LOGGING_DEFAULT_PROJECT, and/or BRIDGE_GCP_LOGGING_ALLOWED_PROJECTS."
    );
    return null;
  }

  const lookback = parseIntEnv("BRIDGE_GCP_LOGGING_LOOKBACK_MINUTES", 30);
  const maxEntries = parseIntEnv("BRIDGE_GCP_LOGGING_MAX_ENTRIES", 80);
  const timeoutMs = parseIntEnv("BRIDGE_GCP_LOGGING_TIMEOUT_MS", 25_000);
  const center = resolveCenterTime(promptMessageTs, fullPrompt);
  const snippet = extractAlertSnippet(fullPrompt);
  const filter = buildLoggingFilter(center, lookback, snippet);
  const explorerUrl = buildLogsExplorerUrl(projectId, filter);

  try {
    const { Logging } = await import("@google-cloud/logging");
    const logging = new Logging({ projectId });
    const apiCall = logging.getEntries({
      filter,
      orderBy: "timestamp desc",
      pageSize: maxEntries,
      maxResults: maxEntries,
      autoPaginate: false,
    });
    const [entries] = await withTimeout(apiCall, timeoutMs, "Cloud Logging listEntries");

    const lines = (entries ?? []).slice(0, maxEntries).map((e, i) => formatEntryLine(e, i));
    const filterPreview = filter.length > 900 ? `${filter.slice(0, 900)}…` : filter;
    const summaryHeader = `### Google Cloud Logging (bridge enrichment, read-only)
- **Project:** \`${projectId}\`
- **Time window:** ±${lookback} minutes around **${center.toISOString()}** (from Slack message / Monitoring line timestamps)
- **Filter:** \`${filterPreview.replace(/`/g, "'")}\`
- **Logs Explorer (same filter):** ${explorerUrl}
`;

    if (lines.length === 0) {
      return `${summaryHeader}
- **Matching entries:** _none in this window for the built filter._`;
    }

    return `${summaryHeader}
- **Matching log entries (newest first, up to ${lines.length}):**
${lines.map((l) => `  ${l}`).join("\n")}`;
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    log.warn(`[gcp-log-enrichment] Cloud Logging query failed: ${msg}`);
    return `### Google Cloud Logging (bridge enrichment)
- **Project:** \`${projectId}\`
- **Logs Explorer (intended filter):** ${explorerUrl}
- **Note:** _Could not fetch entries (\`${msg.replace(/`/g, "'")}\`). Check credentials (\`GOOGLE_APPLICATION_CREDENTIALS\` / ADC), IAM (\`roles/logging.viewer\` or broader), and API access._`;
  }
}

export async function maybeAppendGcpMonitoringLogSummary(
  finalPrompt: string,
  promptMessageTs: string,
  log: GcpLogEnrichmentLogger
): Promise<string> {
  const block = await maybeBuildGcpMonitoringLogSummary(finalPrompt, promptMessageTs, log);
  if (!block) {
    return finalPrompt;
  }
  return `${finalPrompt}\n\n---\n${block}\n`;
}
