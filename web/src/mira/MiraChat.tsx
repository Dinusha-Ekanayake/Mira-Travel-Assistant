"use client";

import { CopilotChat, useAgent, useRenderTool } from "@copilotkit/react-core/v2";
import { AlertCircle, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { z } from "zod";

// `show_ui` carries a backend-validated A2UI surface; the A2UI middleware paints the
// surface itself, so the tool call has nothing of its own to show.
const showUiArgs = z.object({ surface: z.string(), envelope: z.string() });

// A dropped stream, a timeout or an agent error: say what is safe and how to continue.
// The raw error never reaches the page; the server keeps the details in private traces.
const INTERRUPTED =
  "Mira lost the connection before finishing that reply. Nothing has been booked or " +
  "charged, and your saved details are kept. Please send your message again.";
const RATE_LIMITED =
  "You're sending messages faster than Mira can answer. Please wait a minute, then " +
  "send your message again. Nothing has been booked or charged.";

/** The API answers 429 when a rate limit is hit; spot it in what reaches the browser. */
function isRateLimited(event: unknown): boolean {
  const { error, context } = (event ?? {}) as { error?: { message?: unknown; status?: unknown }; context?: Record<string, unknown> };
  const status = error?.status ?? context?.status ?? context?.statusCode;
  const message = typeof error?.message === "string" ? error.message : "";
  return status === 429 || /\b429\b|too many requests|rate limit/i.test(message);
}

export function MiraChat() {
  const [notice, setNotice] = useState("");
  useRenderTool({ name: "show_ui", parameters: showUiArgs, render: () => null });
  // Subscribe to run events only; the chat itself re-renders on messages.
  const { agent } = useAgent({ agentId: "mira", updates: [] });
  const handleError = useCallback(
    (event: unknown) => setNotice(isRateLimited(event) ? RATE_LIMITED : INTERRUPTED),
    [],
  );

  useEffect(() => {
    // A later turn that finishes normally makes the earlier warning obsolete.
    const subscription = agent.subscribe({ onRunFinishedEvent: () => setNotice("") });
    return () => subscription.unsubscribe();
  }, [agent]);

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
