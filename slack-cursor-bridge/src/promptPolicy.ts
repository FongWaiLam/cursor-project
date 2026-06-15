/**
 * Prompt suffixes so the agent asks follow-ups and still gives provisional
 * guidance in one reply (bridge posts a single `postMessage`).
 */

/** Appended to every agent prompt so Slack reads like a normal chat message. */
export const SLACK_AGENT_REPLY_STYLE = `

---
**Slack delivery:** Your output is posted as the bot’s next message in the thread. Be **concise**: answer only what was asked; avoid preamble (tools, exit codes, process narration) unless the user asked. Do not pad with unrelated context. Prefer **bullet points** when listing multiple items. Even if other instructions ask for labeled sections, keep each section tight.`;

export type PromptSurface = "channel_mention" | "channel_plain" | "dm_plain";

/** Short or vague-looking prompts benefit from clarifying questions + provisional answer. */
export function isAmbiguousUserPrompt(prompt: string): boolean {
  const t = prompt.replace(/\s+/g, " ").trim();
  if (t.length === 0) {
    return true;
  }
  if (t.length <= 24) {
    return true;
  }
  if (/^(hi|hello|hey|help|thanks|thank you|ok|okay|yes|no)\b/i.test(t) && t.length < 48) {
    return true;
  }
  return false;
}

function appendContextMissingPolicy(
  finalPrompt: string,
  contextReadFailedReason: string | null
): string {
  const fallbackNote = contextReadFailedReason
    ? `Slack history context could not be read (reason: ${contextReadFailedReason}).`
    : "No prior Slack messages were found for the requested timeframe.";
  return `${finalPrompt}

Behavior requirements for your answer:
- ${fallbackNote}
- Do not reject the request with a hard "I cannot access Slack" response.
- Start with a short *provisional answer* labeled clearly (for example "**Provisional**:") using the information you have; state assumptions explicitly.
- Then ask 1-3 concise, targeted follow-up questions to reduce uncertainty.
- If useful, propose a minimal template the user can paste (for example bullet points of key events).`;
}

function appendProvisionalWithFollowUpsPolicy(finalPrompt: string): string {
  return `${finalPrompt}

Behavior requirements for your answer:
- Give a short *provisional answer* first (label it **Provisional**:) if you can infer intent; state assumptions explicitly.
- If anything critical is unclear, add 1-3 concise follow-up questions after the provisional section.
- Keep the overall reply focused and actionable.`;
}

/**
 * Mutates the assembled prompt (user text + optional Slack context block) before `buildAgentPrompt`.
 */
export function applyAgentPromptPolicies(args: {
  /** Parsed user prompt only (no context block); used for ambiguity heuristics. */
  userPrompt: string;
  finalPrompt: string;
  wantsContext: boolean;
  contextAttached: boolean;
  contextReadFailedReason: string | null;
  surface: PromptSurface;
}): string {
  if (args.wantsContext && !args.contextAttached) {
    return appendContextMissingPolicy(args.finalPrompt, args.contextReadFailedReason);
  }
  if (
    args.surface === "dm_plain" ||
    args.surface === "channel_plain" ||
    isAmbiguousUserPrompt(args.userPrompt)
  ) {
    return appendProvisionalWithFollowUpsPolicy(args.finalPrompt);
  }
  return args.finalPrompt;
}
