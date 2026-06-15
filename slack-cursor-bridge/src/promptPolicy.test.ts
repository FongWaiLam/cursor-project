import { describe, expect, it } from "vitest";
import { applyAgentPromptPolicies, isAmbiguousUserPrompt } from "./promptPolicy.js";

describe("isAmbiguousUserPrompt", () => {
  it("treats empty as ambiguous", () => {
    expect(isAmbiguousUserPrompt("")).toBe(true);
  });
  it("treats very short prompts as ambiguous", () => {
    expect(isAmbiguousUserPrompt("fix the bug")).toBe(true);
  });
  it("treats longer specific prompts as not ambiguous", () => {
    expect(
      isAmbiguousUserPrompt(
        "Refactor the auth module in src/auth to use async/await and add tests for token refresh."
      )
    ).toBe(false);
  });
});

describe("applyAgentPromptPolicies", () => {
  const base = "User question here";

  it("appends context-missing policy when context was wanted but not attached", () => {
    const out = applyAgentPromptPolicies({
      userPrompt: "continue from earlier",
      finalPrompt: base,
      wantsContext: true,
      contextAttached: false,
      contextReadFailedReason: "missing_scope",
      surface: "channel_mention",
    });
    expect(out).toContain("Provisional");
    expect(out).toContain("follow-up");
    expect(out).toContain("missing_scope");
  });

  it("uses dm_plain surface to add provisional + follow-up policy even without context", () => {
    const out = applyAgentPromptPolicies({
      userPrompt: "Refactor the auth module in src/auth to use async/await and add tests for token refresh.",
      finalPrompt: base,
      wantsContext: false,
      contextAttached: false,
      contextReadFailedReason: null,
      surface: "dm_plain",
    });
    expect(out).toContain("Provisional");
    expect(out).toContain("follow-up");
  });

  it("uses channel_plain surface like dm_plain for provisional + follow-up policy", () => {
    const out = applyAgentPromptPolicies({
      userPrompt: "Refactor the auth module in src/auth to use async/await and add tests for token refresh.",
      finalPrompt: base,
      wantsContext: false,
      contextAttached: false,
      contextReadFailedReason: null,
      surface: "channel_plain",
    });
    expect(out).toContain("Provisional");
    expect(out).toContain("follow-up");
  });

  it("does not add extra policy for channel_mention when not ambiguous and context not required", () => {
    const out = applyAgentPromptPolicies({
      userPrompt: "Refactor the auth module in src/auth to use async/await and add tests for token refresh.",
      finalPrompt: base,
      wantsContext: false,
      contextAttached: false,
      contextReadFailedReason: null,
      surface: "channel_mention",
    });
    expect(out).toBe(base);
  });

  it("adds provisional policy for ambiguous prompts on channel_mention", () => {
    const out = applyAgentPromptPolicies({
      userPrompt: "help",
      finalPrompt: base,
      wantsContext: false,
      contextAttached: false,
      contextReadFailedReason: null,
      surface: "channel_mention",
    });
    expect(out).toContain("Provisional");
  });
});
