"use client";

import { CopilotKitProvider } from "@copilotkit/react-core/v2";
import type { ReactNode } from "react";

import { miraCatalog } from "@/mira/catalog/catalog";

export function Providers({ children }: { children: ReactNode }) {
  return (
    <CopilotKitProvider
      runtimeUrl="/api/copilotkit"
      agentId="mira"
      useSingleEndpoint={false}
      // Surfaces come only from backend-validated tool results; the agent is not sent
      // component schemas, so it cannot compose UI (and cannot put a price in it).
      a2ui={{ catalog: miraCatalog, includeSchema: false }}
    >
      {children}
    </CopilotKitProvider>
  );
}
