"use client"; // Error boundaries must be Client Components

// Unexpected render failure in the traveller page. Details stay in private server
// traces; the traveller gets a plain message and a safe retry. Nothing is lost: quotes
// and trip details live on the server and come back with the conversation.
export default function Error({ retry }: { error: unknown; retry: () => void }) {
  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-3 px-4 py-10 sm:px-6">
      <h1 className="text-lg font-bold">Something went wrong on this page</h1>
      <p className="text-sm">
        Your saved quotes and trip details are safe, and nothing has been booked or charged.
      </p>
      <button type="button" className="mira-primary self-start" onClick={() => retry()}>
        Try again
      </button>
    </main>
  );
}
