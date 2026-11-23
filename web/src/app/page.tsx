import { Suspense } from "react";

import { ConsentToggle } from "@/mira/ConsentToggle";
import { MiraChat } from "@/mira/MiraChat";

import { Providers } from "./providers";

function ChatLoading() {
  return (
    <p role="status" className="py-8 text-sm text-muted">
      Connecting to Mira…
    </p>
  );
}

export default function Home() {
  return (
    <main className="mx-auto flex h-dvh max-w-3xl flex-col px-4 sm:px-6">
      <header className="flex items-center gap-3 border-b border-line py-4">
        <span aria-hidden="true" className="h-3 w-3 shrink-0 rounded-full bg-brand" />
        <div>
          <h1 className="text-lg font-bold">Ceylon Compass Holidays</h1>
          <p className="text-sm text-muted">Chat with Mira to plan and price your trip</p>
        </div>
        <ConsentToggle />
      </header>
      <section className="min-h-0 flex-1" aria-label="Conversation with Mira">
        {/* The chat is fully interactive and request-time, so it streams in. */}
        <Suspense fallback={<ChatLoading />}>
          <Providers>
            <MiraChat />
          </Providers>
        </Suspense>
      </section>
    </main>
  );
}
