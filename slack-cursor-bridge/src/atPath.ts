import fs from "node:fs";
import path from "node:path";

/**
 * Strips common trailing junk from a pasted file path.
 */
export function cleanAtPathSegment(raw: string): string {
  return raw.replace(/[)\],;]+$/g, "").trim();
}

/**
 * Maps a @-referenced file or directory to the workspace directory for `agent --workspace`.
 * - Existing file → parent directory
 * - Existing directory → itself
 * - Missing path: if it has a file extension, use parent; else treat as a directory path
 */
export function atReferenceToWorkspaceDir(absNormalized: string): string {
  const n = path.normalize(cleanAtPathSegment(absNormalized));
  try {
    if (fs.existsSync(n)) {
      const st = fs.statSync(n);
      if (st.isFile()) {
        return path.dirname(n);
      }
      if (st.isDirectory()) {
        return n;
      }
    }
  } catch {
    // fall through
  }
  if (path.extname(n) !== "") {
    return path.dirname(n);
  }
  return n;
}
