import path from "node:path";
import { joinUnderRoot, isPathUnderAllowlist, type ValidateResult } from "./validatePath.js";
import { atReferenceToWorkspaceDir, cleanAtPathSegment } from "./atPath.js";
import { readFileSync, existsSync } from "node:fs";

export type WorkspacesMap = Record<string, string>;

export type ParseOptions = {
  /** When the message has no @path, use this absolute workspace (must pass allowlist). */
  defaultWorkspace?: string;
};

export function loadWorkspacesMap(configPath: string | undefined): WorkspacesMap {
  if (!configPath || !existsSync(configPath)) {
    return {};
  }
  const raw = readFileSync(configPath, "utf8");
  const data = JSON.parse(raw) as WorkspacesMap;
  if (data && typeof data === "object" && !Array.isArray(data)) {
    return data;
  }
  return {};
}

/**
 * Strips <@U...> only; keeps literal `@C:\` path markers and newlines.
 */
export function stripSlackMentions(text: string): string {
  return text
    .replace(/<@[^>]+>/g, " ")
    .replace(/[ \t]+/g, " ")
    .replace(/\n[ \t]+/g, "\n")
    .replace(/[ \t]+\n/g, "\n")
    .trim();
}

export type ParseResult =
  | {
      ok: true;
      mode: "alias" | "path" | "at" | "default";
      workspaceValue: string;
      prompt: string;
      /** Original @-reference (file or dir) when `mode === "at"`. */
      atReference?: string;
    }
  | { ok: false; error: string };

/**
 * `WORKSPACE_…` + `PROMPT:` (legacy) when those appear in the form below.
 * Otherwise, **natural** form: optional `@<abs path>`, the rest is the prompt.
 * If there is no `@` path, `options.defaultWorkspace` (env `BRIDGE_DEFAULT_WORKSPACE`) is used.
 */
function looksLikeLegacyWithPrompt(text: string): boolean {
  const t = text.replace(/\r\n/g, "\n");
  const hasWs =
    /^\s*WORKSPACE_ALIAS:/im.test(t) || /^\s*WORKSPACE:/im.test(t);
  const hasPrompt = /^\s*PROMPT:/im.test(t) || /\bPROMPT:\s*[\s\S]+/i.test(t);
  return hasWs && hasPrompt;
}

function parseLegacyMessage(text: string): ParseResult {
  const t = text.replace(/\r\n/g, "\n").trim();
  if (!t) {
    return { ok: false, error: "Empty message" };
  }

  const hasAlias = /^\s*WORKSPACE_ALIAS:/im.test(t);
  const hasWorkspace = /^\s*WORKSPACE:/im.test(t);
  if (hasAlias && hasWorkspace) {
    return { ok: false, error: "Use only one of WORKSPACE_ALIAS or WORKSPACE" };
  }
  if (!hasAlias && !hasWorkspace) {
    return { ok: false, error: "Invalid legacy block" };
  }
  const mode = hasAlias ? "alias" : "path";
  const firstLineRe =
    mode === "alias" ? /^\s*WORKSPACE_ALIAS:\s*(.*)$/im : /^\s*WORKSPACE:\s*(.*)$/im;
  const wm = t.match(firstLineRe);
  const workspaceValue = (wm?.[1] ?? "").trim();
  if (!workspaceValue) {
    return { ok: false, error: "WORKSPACE / WORKSPACE_ALIAS value is empty" };
  }
  const pm =
    /^\s*PROMPT:\s*([\s\S]+)/im.exec(t) ?? /\bPROMPT:\s*([\s\S]+)/i.exec(t);
  if (!pm) {
    return { ok: false, error: "Missing PROMPT: section" };
  }
  const prompt = (pm[1] ?? "").trim();
  if (!prompt) {
    return { ok: false, error: "PROMPT body is empty" };
  }
  return { ok: true, mode, workspaceValue, prompt };
}

/**
 * First `@` path: Windows `C:\...` or `/...` (Unix) after a lone `@` (not `<@`).
 * The rest of the string becomes the prompt.
 */
export function extractAtPathAndPrompt(text: string): { atRef: string; prompt: string } | null {
  const t = text.replace(/\r\n/g, "\n");
  const winRe = /@\s*([A-Za-z]:[\\/][^\n@]+)/;
  const unixRe = /@\s*(\/[^\n@]+)/;
  let m = winRe.exec(t);
  if (!m) {
    m = unixRe.exec(t);
  }
  if (!m) {
    return null;
  }
  const atRef = cleanAtPathSegment(m[1] ?? "");
  if (!atRef) {
    return null;
  }
  const fullMatch = m[0];
  const i = m.index ?? 0;
  const newPrompt = (t.slice(0, i) + " " + t.slice(i + fullMatch.length))
    .replace(/[ \t]+/g, " ")
    .replace(/\n+/g, " ")
    .trim();
  return {
    atRef,
    prompt:
      newPrompt || `Please use the following path as context: ${atRef}`,
  };
}

export function parseSlackMessage(body: string, options: ParseOptions = {}): ParseResult {
  const text = body.replace(/\r\n/g, "\n").trim();
  if (!text) {
    return { ok: false, error: "Empty message" };
  }

  if (looksLikeLegacyWithPrompt(text)) {
    return parseLegacyMessage(text);
  }

  const at = extractAtPathAndPrompt(text);
  if (at) {
    const aref = path.normalize(cleanAtPathSegment(at.atRef));
    return {
      ok: true,
      mode: "at",
      workspaceValue: aref,
      prompt: at.prompt,
      atReference: aref,
    };
  }

  const def = options.defaultWorkspace?.trim();
  if (def) {
    return {
      ok: true,
      mode: "default",
      workspaceValue: def,
      prompt: text,
    };
  }

  return {
    ok: false,
    error:
      "Add an absolute path with @ (e.g. @C:\\\\...\\\\file.java) or set BRIDGE_DEFAULT_WORKSPACE in the bridge .env, or use the legacy WORKSPACE: and PROMPT: format.",
  };
}

/**
 * Resolves parsed message to a filesystem directory under the allowlist.
 */
export function resolveWorkspacePath(
  parse: Extract<ParseResult, { ok: true }>,
  allowlistRoots: string[],
  workspaces: WorkspacesMap
): { result: ValidateResult; resolution: "alias" | "relative" | "absolute" | "at" | "default" } {
  if (parse.mode === "at") {
    const raw = path.normalize(cleanAtPathSegment(parse.atReference ?? parse.workspaceValue));
    const dir = atReferenceToWorkspaceDir(raw);
    return { result: isPathUnderAllowlist(allowlistRoots, dir), resolution: "at" };
  }
  if (parse.mode === "default") {
    return {
      result: isPathUnderAllowlist(allowlistRoots, path.normalize(parse.workspaceValue)),
      resolution: "default",
    };
  }
  if (parse.mode === "alias") {
    const key = parse.workspaceValue;
    const sub = workspaces[key];
    if (!sub) {
      return {
        result: { ok: false, error: `Unknown WORKSPACE_ALIAS "${key}" in workspaces.json` },
        resolution: "alias",
      };
    }
    if (path.isAbsolute(sub)) {
      return {
        result: isPathUnderAllowlist(allowlistRoots, sub),
        resolution: "absolute",
      };
    }
    if (allowlistRoots.length === 0) {
      return { result: { ok: false, error: "ALLOWLIST_ROOTS not set" }, resolution: "alias" };
    }
    let joined: string;
    try {
      joined = joinUnderRoot(allowlistRoots[0]!, sub);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Invalid path";
      return { result: { ok: false, error: msg }, resolution: "alias" };
    }
    return { result: isPathUnderAllowlist(allowlistRoots, joined), resolution: "alias" };
  }

  const ws = parse.workspaceValue;
  if (path.isAbsolute(ws)) {
    return { result: isPathUnderAllowlist(allowlistRoots, ws), resolution: "absolute" };
  }
  if (allowlistRoots.length === 0) {
    return { result: { ok: false, error: "ALLOWLIST_ROOTS not set" }, resolution: "relative" };
  }
  let joined: string;
  try {
    joined = joinUnderRoot(allowlistRoots[0]!, ws);
  } catch (e) {
    const msg = e instanceof Error ? e.message : "Invalid path";
    return { result: { ok: false, error: msg }, resolution: "relative" };
  }
  return { result: isPathUnderAllowlist(allowlistRoots, joined), resolution: "relative" };
}

/**
 * Enriches the user prompt for the `agent` when a file/dir was @-mentioned.
 */
export function buildAgentPrompt(
  parse: Extract<ParseResult, { ok: true }>,
  finalPrompt: string
): string {
  if (parse.mode === "at" && parse.atReference) {
    return `Referenced file or directory:\n${parse.atReference}\n\nUser request:\n${finalPrompt}`;
  }
  return finalPrompt;
}