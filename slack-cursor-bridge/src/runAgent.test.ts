import { describe, expect, it } from "vitest";
import { formatSlackChatMessage } from "./runAgent.js";

describe("formatSlackChatMessage", () => {
  it("success: returns trimmed stdout only", () => {
    expect(
      formatSlackChatMessage({ stdout: "  Hello\n", stderr: "" }, true)
    ).toBe("Hello");
  });

  it("success: no stdout but stderr shows stderr (unusual)", () => {
    expect(
      formatSlackChatMessage({ stdout: "  \n", stderr: "warn" }, true)
    ).toBe("warn");
  });

  it("failure: joins stderr and stdout without headers", () => {
    const s = formatSlackChatMessage({ stdout: "out", stderr: "err" }, false);
    expect(s).toBe("err\n\nout");
    expect(s).not.toContain("exit code");
    expect(s).not.toContain("--- stdout");
  });
});
