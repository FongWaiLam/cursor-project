import { describe, it, expect } from "vitest";
import { atReferenceToWorkspaceDir, cleanAtPathSegment } from "./atPath.js";
import path from "node:path";
import os from "node:os";
import fs from "node:fs";

describe("cleanAtPathSegment", () => {
  it("strips trailing punctuation from paste errors", () => {
    expect(cleanAtPathSegment("C:\\a\\b.java)")).toBe("C:\\a\\b.java");
  });
});

describe("atReferenceToWorkspaceDir", () => {
  it("uses parent of a file", () => {
    const f = path.join(os.tmpdir(), "atpath-test-f-" + Date.now() + ".txt");
    fs.writeFileSync(f, "x", "utf8");
    const d = atReferenceToWorkspaceDir(f);
    expect(d).toBe(path.dirname(f));
    fs.unlinkSync(f);
  });
  it("keeps a directory as-is", () => {
    const d = path.join(os.tmpdir(), "atpath-test-d-" + Date.now());
    fs.mkdirSync(d, { recursive: true });
    expect(atReferenceToWorkspaceDir(d)).toBe(d);
    fs.rmdirSync(d);
  });
});
