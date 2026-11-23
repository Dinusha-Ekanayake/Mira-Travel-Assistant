import type { Metadata } from "next";

import { StaffConsole } from "@/staff/StaffConsole";

export const metadata: Metadata = {
  title: "Staff | Ceylon Compass Holidays",
  robots: { index: false, follow: false },
};

export default function StaffPage() {
  return (
    <main className="mx-auto max-w-6xl px-4 sm:px-6">
      <header className="flex items-center gap-3 border-b border-line py-4">
        <span aria-hidden="true" className="h-3 w-3 shrink-0 rounded-full bg-brand" />
        <h1 className="text-lg font-bold">Ceylon Compass · Staff</h1>
      </header>
      {/* Access is enforced by the API (session cookie, role, CSRF), not by this page. */}
      <StaffConsole />
    </main>
  );
}
