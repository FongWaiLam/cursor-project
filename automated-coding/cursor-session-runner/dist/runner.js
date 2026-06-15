import { Agent, CursorAgentError } from "@cursor/sdk";
import fs from "node:fs/promises";
import path from "node:path";
async function main() {
    const inputPath = process.argv[2];
    if (!inputPath) {
        throw new Error("Missing session input path argument");
    }
    const raw = await fs.readFile(inputPath, "utf-8");
    const input = JSON.parse(raw);
    const outputPath = path.resolve(input.output_path);
    await fs.mkdir(path.dirname(outputPath), { recursive: true });
    const apiKey = process.env.CURSOR_SDK_API_KEY || process.env.CURSOR_API_KEY || "";
    const modelId = process.env.CURSOR_SDK_MODEL || "composer-2";
    const resultPayload = {
        status: "error",
        agent_id: "",
        sdk_run_id: "",
        assistant_text: "",
        error: "",
        error_kind: "",
    };
    let agent;
    try {
        if (!apiKey) {
            resultPayload.status = "error";
            resultPayload.error = "Missing CURSOR_SDK_API_KEY or CURSOR_API_KEY";
            resultPayload.error_kind = "auth_invalid";
            process.exitCode = 1;
            return;
        }
        agent = await Agent.create({
            apiKey,
            model: { id: modelId },
            local: { cwd: input.cwd },
        });
        const run = await agent.send(input.prompt);
        resultPayload.agent_id = agent.agentId ?? "";
        resultPayload.sdk_run_id = run.id ?? "";
        const waitResult = await _waitWithTimeout(run.wait(), input.timeout_seconds);
        resultPayload.status = waitResult?.status ?? "error";
        if (typeof waitResult?.result === "string") {
            resultPayload.assistant_text = waitResult.result;
        }
        else if (waitResult?.result) {
            resultPayload.assistant_text = JSON.stringify(waitResult.result);
        }
        if (run.supports("conversation")) {
            const conversation = await run.conversation();
            const transcriptPath = path.join(path.dirname(outputPath), "session_transcript.json");
            await fs.writeFile(transcriptPath, JSON.stringify(conversation, null, 2), "utf-8");
            resultPayload.transcript_path = transcriptPath;
        }
    }
    catch (err) {
        const classified = _classifyError(err);
        if (err instanceof CursorAgentError) {
            resultPayload.status = "error";
            resultPayload.error = `CursorAgentError: ${classified.message}`;
            resultPayload.error_kind = classified.kind;
            resultPayload.retryable = err.isRetryable;
        }
        else {
            resultPayload.status = "error";
            resultPayload.error = classified.message;
            resultPayload.error_kind = classified.kind;
        }
    }
    finally {
        if (agent && agent[Symbol.asyncDispose]) {
            await agent[Symbol.asyncDispose]();
        }
    }
    await fs.writeFile(outputPath, JSON.stringify(resultPayload, null, 2), "utf-8");
    if (resultPayload.status !== "finished") {
        process.exitCode = 1;
    }
}
async function _waitWithTimeout(promise, timeoutSeconds) {
    const seconds = Number(timeoutSeconds ?? 0);
    if (!Number.isFinite(seconds) || seconds <= 0) {
        return promise;
    }
    return await Promise.race([
        promise,
        new Promise((_resolve, reject) => {
            const timer = setTimeout(() => {
                reject(new Error(`Timeout after ${seconds}s waiting for Cursor run`));
            }, seconds * 1000);
            timer.unref?.();
        }),
    ]);
}
function _classifyError(err) {
    const text = String(err ?? "").trim();
    const lower = text.toLowerCase();
    if (lower.includes("missing cursor_sdk_api_key") ||
        lower.includes("cursor_api_key") ||
        lower.includes("unauthorized") ||
        lower.includes("invalid api key") ||
        lower.includes("authentication")) {
        return { kind: "auth_invalid", message: text || "SDK authentication/key error" };
    }
    if (lower.includes("timeout") || lower.includes("timed out") || lower.includes("deadline exceeded")) {
        return { kind: "timeout", message: text || "SDK timeout" };
    }
    if (lower.includes("enoent") ||
        lower.includes("cwd") ||
        lower.includes("not found") ||
        lower.includes("directory") ||
        lower.includes("path")) {
        return { kind: "repo_inaccessible", message: text || "Repository path is inaccessible" };
    }
    if (lower.includes("permission") ||
        lower.includes("forbidden") ||
        lower.includes("not allowed") ||
        lower.includes("not permitted") ||
        lower.includes("tool")) {
        return { kind: "tool_permission_error", message: text || "Tool or permission error" };
    }
    return { kind: "runner_error", message: text || "Unknown runner error" };
}
main().catch(async (err) => {
    process.stderr.write(`${String(err)}\n`);
    process.exitCode = 1;
});
