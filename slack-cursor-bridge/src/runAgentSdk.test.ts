import { describe, expect, it } from "vitest";
import { mapAgentModelForSdk } from "./runAgentSdk.js";

describe("mapAgentModelForSdk", () => {
  it("maps auto and empty to default", () => {
    expect(mapAgentModelForSdk(undefined)).toBe("default");
    expect(mapAgentModelForSdk("")).toBe("default");
    expect(mapAgentModelForSdk("   ")).toBe("default");
    expect(mapAgentModelForSdk("auto")).toBe("default");
    expect(mapAgentModelForSdk("AUTO")).toBe("default");
  });

  it("passes through concrete ids", () => {
    expect(mapAgentModelForSdk("composer-2")).toBe("composer-2");
    expect(mapAgentModelForSdk("gpt-5.4-mini")).toBe("gpt-5.4-mini");
  });
});
