import { describe, expect, it } from "vitest";
import {
  attachSlackContextToUserPrompt,
  compareSlackTs,
  extractRequestedLookbackMs,
  historyScopeHintForChannel,
  inferConversationSurface,
  maybeBuildContextBlock,
  shouldCollectContext,
} from "./slackContext.js";

describe("inferConversationSurface", () => {
  it("uses channel_type when present", () => {
    expect(inferConversationSurface("G111", "mpim")).toBe("mpim");
    expect(inferConversationSurface("G111", "group")).toBe("private_channel");
    expect(inferConversationSurface("C111", "channel")).toBe("public_channel");
    expect(inferConversationSurface("D111", "im")).toBe("im");
  });
  it("falls back to ID prefix when channel_type is missing", () => {
    expect(inferConversationSurface("D123", undefined)).toBe("im");
    expect(inferConversationSurface("C123", undefined)).toBe("public_channel");
    expect(inferConversationSurface("G123", undefined)).toBe("private_channel");
  });
});

describe("historyScopeHintForChannel", () => {
  it("returns im:history for DM ids", () => {
    expect(historyScopeHintForChannel("D123", undefined)).toContain("im:history");
  });
  it("returns mpim:history when channel_type is mpim", () => {
    expect(historyScopeHintForChannel("G999", "mpim")).toContain("mpim:history");
  });
});

describe("compareSlackTs", () => {
  it("orders Slack ts strings without float surprises", () => {
    expect(compareSlackTs("1778556918.738679", "1778557015.018199")).toBeLessThan(0);
    expect(compareSlackTs("1778557015.018199", "1778557015.018199")).toBe(0);
    expect(compareSlackTs("1778557015.018200", "1778557015.018199")).toBeGreaterThan(0);
  });
});

describe("extractRequestedLookbackMs", () => {
  it("parses explicit last/past ranges", () => {
    expect(extractRequestedLookbackMs("Use last 2 weeks")).toBe(2 * 7 * 24 * 60 * 60 * 1000);
    expect(extractRequestedLookbackMs("check past 3 days")).toBe(3 * 24 * 60 * 60 * 1000);
  });

  it("parses ago ranges", () => {
    expect(extractRequestedLookbackMs("look at 4 hours ago")).toBe(4 * 60 * 60 * 1000);
  });

  it("returns null without explicit range", () => {
    expect(extractRequestedLookbackMs("What should we do?")).toBeNull();
  });
});

describe("shouldCollectContext", () => {
  it("collects for thread replies", () => {
    expect(shouldCollectContext("simple reply", true)).toBe(true);
  });

  it("collects for strong history hints", () => {
    expect(shouldCollectContext("continue from previous discussion", false)).toBe(true);
  });

  it("does not collect for isolated questions", () => {
    expect(shouldCollectContext("Explain this file", false)).toBe(false);
  });

  it("collects for explicit channel-history requests", () => {
    expect(shouldCollectContext("Can you summarize what happened in this channel yesterday?", false)).toBe(
      true
    );
  });

  it("collects when explicit timeframe is present", () => {
    expect(shouldCollectContext("What was discussed in last 2 weeks?", false)).toBe(true);
  });
});

describe("attachSlackContextToUserPrompt", () => {
  it("places Slack transcript before the user question", () => {
    const block = "Slack transcript...\n- line1";
    const out = attachSlackContextToUserPrompt(block, "What did we say?");
    expect(out.indexOf(block)).toBeLessThan(out.indexOf("What did we say?"));
    expect(out).toContain("Slack → local Cursor bridge");
    expect(out).toContain("User question");
    expect(out).toContain("External links");
  });

  it("adds thread scope guidance when threadScoped", () => {
    const out = attachSlackContextToUserPrompt("ctx", "Q", { threadScoped: true });
    expect(out).toContain("Thread scope");
    expect(out).toContain("External links");
  });
});

describe("maybeBuildContextBlock", () => {
  function mockUsersInfo() {
    return {
      info: async ({ user }: { user: string }) => {
        const names: Record<string, { real_name: string; profile?: { display_name: string } }> = {
          U1: { real_name: "Alice Example", profile: { display_name: "alice" } },
          U3: { real_name: "Bob Team", profile: { display_name: "" } },
          UBOT: { real_name: "Slack Cursor Bridge", profile: { display_name: "bridge-bot" } },
        };
        const u = names[user];
        if (u) {
          return { ok: true as const, user: { name: user.toLowerCase(), ...u } };
        }
        return { ok: true as const, user: { name: user, real_name: user } };
      },
    };
  }

  it("returns null when heuristic does not require context", async () => {
    const context = await maybeBuildContextBlock({
      client: {
        conversations: {
          history: async () => ({ messages: [] }),
          replies: async () => ({ messages: [] }),
        },
      },
      channel: "C1",
      messageTs: "2000.000100",
      threadTs: "2000.000100",
      prompt: "Explain this file",
    });
    expect(context).toBeNull();
  });

  it("thread reply uses thread transcript only (does not fetch channel history)", async () => {
    let historyCalls = 0;
    const built = await maybeBuildContextBlock({
      client: {
        conversations: {
          history: async () => {
            historyCalls++;
            return {
              messages: [{ ts: "1999.000001", user: "U1", text: "should not appear" }],
            };
          },
          replies: async () => ({
            messages: [
              { ts: "1999.000000", user: "U1", text: "thread parent" },
              { ts: "1999.000003", user: "U3", text: "thread reply" },
            ],
          }),
        },
        users: mockUsersInfo(),
      },
      channel: "C1",
      messageTs: "2000.000100",
      threadTs: "1999.000000",
      prompt: "continue from earlier",
    });

    expect(historyCalls).toBe(0);
    expect(built).not.toBeNull();
    expect(built!.threadScoped).toBe(true);
    expect(built!.block).toContain("thread reply");
    expect(built!.block).toContain("thread parent");
    expect(built!.block).not.toContain("should not appear");
    expect(built!.block).toContain("this thread only");
    expect(built!.block).toContain("Bob Team:");
  });

  it("channel root still merges channel history with replies", async () => {
    const built = await maybeBuildContextBlock({
      client: {
        conversations: {
          history: async () => ({
            messages: [{ ts: "1999.000001", user: "U1", text: "channel line" }],
          }),
          replies: async () => ({ messages: [] }),
        },
        users: mockUsersInfo(),
      },
      channel: "C1",
      messageTs: "2000.000100",
      threadTs: "2000.000100",
      prompt: "continue from earlier",
    });
    expect(built).not.toBeNull();
    expect(built!.threadScoped).toBe(false);
    expect(built!.block).toContain("channel line");
    expect(built!.block).toContain("alice:");
  });

  it("uses bot username when message has no member user", async () => {
    const built = await maybeBuildContextBlock({
      client: {
        conversations: {
          history: async () => ({
            messages: [
              {
                ts: "1999.000001",
                bot_id: "B111",
                username: "Deploy Bot",
                text: "deployed main",
              },
            ],
          }),
          replies: async () => ({ messages: [] }),
        },
        users: mockUsersInfo(),
      },
      channel: "C1",
      messageTs: "2000.000100",
      threadTs: "2000.000100",
      prompt: "continue from earlier",
    });
    expect(built!.block).toContain("Deploy Bot:");
    expect(built!.block).toContain("deployed main");
  });

  it("uses bot_profile.name when present without username", async () => {
    const built = await maybeBuildContextBlock({
      client: {
        conversations: {
          history: async () => ({
            messages: [
              {
                ts: "1999.000001",
                bot_id: "B222",
                bot_profile: { name: "GitHub" },
                text: "opened PR",
              },
            ],
          }),
          replies: async () => ({ messages: [] }),
        },
        users: mockUsersInfo(),
      },
      channel: "C1",
      messageTs: "2000.000100",
      threadTs: "2000.000100",
      prompt: "continue from earlier",
    });
    expect(built!.block).toContain("GitHub:");
  });

  it("resolves bot member user id to display name like other members", async () => {
    const built = await maybeBuildContextBlock({
      client: {
        conversations: {
          history: async () => ({
            messages: [{ ts: "1999.000001", user: "UBOT", text: "Got it — starting agent" }],
          }),
          replies: async () => ({ messages: [] }),
        },
        users: mockUsersInfo(),
      },
      channel: "C1",
      messageTs: "2000.000100",
      threadTs: "2000.000100",
      prompt: "continue from earlier",
    });
    expect(built!.block).toContain("bridge-bot:");
    expect(built!.block).not.toContain("UBOT");
  });
});
