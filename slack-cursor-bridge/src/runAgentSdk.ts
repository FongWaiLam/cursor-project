import fs from "node:fs";
import path from "node:path";
import { Agent, CursorSdkError, type Run, type RunResult } from "@cursor/sdk";
import type { RunAgentResult } from "./runAgent.js";

/**
 * Maps `AGENT_MODEL` from CLI-style values to a valid `@cursor/sdk` **local** model id.
 * The CLI accepts `auto`; the local SDK does not — we use `default` (account routing).
 */
export function mapAgentModelForSdk(model: string | undefined): string {
  const t = model?.trim() ?? "";
  if (t === "" || t.toLowerCase() === "auto") {
    return "default";
  }
  return t;
}

export type RunAgentSdkOptions = {
  /** Cursor API key; falls back to `process.env.CURSOR_API_KEY`. */
  apiKey?: string;
  /** Model id after CLI→SDK mapping (`auto`/`empty` → `default`). See `mapAgentModelForSdk`. */
  model?: string;
  /** Milliseconds; 0 = no timeout */
  timeoutMs: number;
  logDir: string;
};

async function waitRunWithOptionalTimeout(
  run: Run,
  timeoutMs: number
): Promise<{ timedOut: boolean; result: RunResult }> {
  if (timeoutMs <= 0) {
    const result = await run.wait();
    return { timedOut: false, result };
  }
  let timeoutId: ReturnType<typeof setTimeout> | undefined;
  const timeoutPromise = new Promise<"timeout">((resolve) => {
    timeoutId = setTimeout(() => resolve("timeout"), timeoutMs);
  });
  type Done = { tag: "done"; r: RunResult };
  const donePromise: Promise<Done> = run.wait().then((r) => ({ tag: "done", r }));
  const raced = await Promise.race<Done | "timeout">([donePromise, timeoutPromise]);
  if (timeoutId) {
    clearTimeout(timeoutId);
  }
  if (raced === "timeout") {
    if (run.supports("cancel")) {
      try {
        await run.cancel();
      } catch {
        // ignore
      }
    }
    const result = await run.wait();
    return { timedOut: true, result };
  }
  return { timedOut: false, result: raced.r };
}

/**
 * Runs one prompt via `@cursor/sdk` local agent (`cwd` = workspace).
 */
export async function runAgentSdk(
  workspace: string,
  userPrompt: string,
  options: RunAgentSdkOptions
): Promise<RunAgentResult> {
  const apiKey = (options.apiKey ?? process.env.CURSOR_API_KEY)?.trim();
  fs.mkdirSync(options.logDir, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, "-");
  const logFile = path.join(options.logDir, `run-sdk-${stamp}.log`);

  if (!apiKey) {
    const stderr =
      "CURSOR_API_KEY is not set. Create a key at https://cursor.com/dashboard/cloud-agents (or your team service account) and add it to `.env`.";
    try {
      fs.appendFileSync(logFile, `sdk exit=n/a\n${stderr}\n`, "utf8");
    } catch {
      // ignore
    }
    return { exitCode: 1, stdout: "", stderr, logFile };
  }

  const modelId = mapAgentModelForSdk(options.model);
  const model = { id: modelId };

  let exitCode: number | null = 1;
  let stdout = "";
  let stderr = "";
  let logBody = "";

  let agent: Awaited<ReturnType<typeof Agent.create>> | undefined;
  try {
    agent = await Agent.create({
      apiKey,
      model,
      local: { cwd: workspace },
      name: "slack-cursor-bridge",
    });
    const run = await agent.send(userPrompt);
    const { timedOut, result } = await waitRunWithOptionalTimeout(run, options.timeoutMs);
    stdout = result.result ?? "";
    if (timedOut) {
      stderr = `[bridge] Run exceeded AGENT_TIMEOUT_MS (${options.timeoutMs}ms) and was cancelled when possible.`;
      exitCode = 1;
    } else if (result.status === "finished") {
      exitCode = 0;
    } else {
      exitCode = 1;
      stderr = `run status: ${result.status}${stdout ? "" : " (no result text)"}`;
    }
    logBody = `sdk run=${run.id} agent=${run.agentId} model=${modelId}\nstatus=${result.status} timedOut=${timedOut}\n\n--- result ---\n${stdout}\n\n--- stderr ---\n${stderr}\n`;
  } catch (e) {
    exitCode = 1;
    if (e instanceof CursorSdkError) {
      stderr = e.message + (e.isRetryable ? " (retryable)" : "");
    } else {
      stderr = e instanceof Error ? e.message : String(e);
    }
    logBody = `sdk error\n${stderr}\n`;
  } finally {
    if (agent) {
      try {
        await agent[Symbol.asyncDispose]();
      } catch {
        // ignore dispose errors
      }
    }
  }

  try {
    fs.appendFileSync(logFile, logBody, "utf8");
  } catch {
    // ignore
  }

  return { exitCode, stdout, stderr, logFile };
}
