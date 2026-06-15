/**
 * Opt-in console logging of Slack context candidates and the full string sent to the agent (SDK or CLI).
 * Set `BRIDGE_DEBUG_PROMPT=1` (or `true` / `yes`). Disable in production—may include secrets.
 */
export function bridgeDebugPromptEnabled(): boolean {
  const v = process.env.BRIDGE_DEBUG_PROMPT?.trim().toLowerCase();
  return v === "1" || v === "true" || v === "yes";
}

export function logFullAgentPrompt(agentInput: string): void {
  if (!bridgeDebugPromptEnabled()) {
    return;
  }
  // eslint-disable-next-line no-console
  console.log(
    `[slack-bridge] Full agent prompt (${agentInput.length} chars)\n${"=".repeat(60)}\n${agentInput}\n${"=".repeat(60)}`
  );
}
