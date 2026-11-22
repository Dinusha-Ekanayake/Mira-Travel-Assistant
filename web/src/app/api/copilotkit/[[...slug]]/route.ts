import { HttpAgent } from "@ag-ui/client";
import { CopilotRuntime, createCopilotRuntimeHandler } from "@copilotkit/runtime/v2";

// Server-side only: the browser never talks to the agent service directly.
const agentUrl = process.env.MIRA_AGENT_URL ?? "http://127.0.0.1:8123/agent";

const runtime = new CopilotRuntime({
  agents: { mira: new HttpAgent({ url: agentUrl }) },
  // The A2UI middleware paints surfaces from Mira's tool results. The model is NOT
  // given a render tool: every surface is built and validated by backend code.
  a2ui: { injectA2UITool: false },
});

const handler = createCopilotRuntimeHandler({ runtime, basePath: "/api/copilotkit" });

export const GET = handler;
export const POST = handler;
export const PATCH = handler;
export const DELETE = handler;
