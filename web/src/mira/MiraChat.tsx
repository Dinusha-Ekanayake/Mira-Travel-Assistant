"use client";

import { CopilotChat, useRenderTool } from "@copilotkit/react-core/v2";
import { z } from "zod";

// `show_ui` carries a backend-validated A2UI surface; the A2UI middleware paints the
// surface itself, so the tool call has nothing of its own to show.
const showUiArgs = z.object({ surface: z.string(), envelope: z.string() });

export function MiraChat() {
  useRenderTool({ name: "show_ui", parameters: showUiArgs, render: () => null });

  return (
    <CopilotChat
      agentId="mira"
      className="h-full"
      labels={{
        chatInputPlaceholder: "Ask about a tour, or tell me who is travelling",
      }}
    />
  );
}
