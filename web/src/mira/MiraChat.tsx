"use client";

import { CopilotChat, useRenderTool } from "@copilotkit/react-core/v2";
import { AlertCircle, X } from "lucide-react";
import { useCallback, useState } from "react";
import { z } from "zod";

// `show_ui` carries a backend-validated A2UI surface; the A2UI middleware paints the
// surface itself, so the tool call has nothing of its own to show.
const showUiArgs = z.object({ surface: z.string(), envelope: z.string() });

// A dropped stream, a timeout or an agent error: say what is safe and how to continue.
// The raw error never reaches the page; the server keeps the details in private traces.
const INTERRUPTED =
  "Mira lost the connection before finishing that reply. Nothing has been booked or " +
  "charged, and your saved details are kept. Please send your message again.";

export function MiraChat() {
  const [notice, setNotice] = useState("");
  useRenderTool({ name: "show_ui", parameters: showUiArgs, render: () => null });
  const handleError = useCallback(() => setNotice(INTERRUPTED), []);

  return (
    <div className="flex h-full flex-col">
      {notice ? (
        <div role="alert" className="mira-status mt-3" data-tone="warning">
          <AlertCircle size={18} aria-hidden="true" />
          <p className="mira-status-body flex-1">{notice}</p>
          <button type="button" className="mira-link" aria-label="Dismiss" onClick={() => setNotice("")}>
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      ) : null}
      <CopilotChat
        agentId="mira"
        className="min-h-0 flex-1"
        onError={handleError}
        labels={{
          chatInputPlaceholder: "Ask about a tour, or tell me who is travelling",
        }}
      />
    </div>
  );
}
