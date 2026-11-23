"use client";

import { LogIn } from "lucide-react";
import { useState } from "react";

import { StaffApiError, staffApi, type StaffMe } from "./api";

type Props = { onSignedIn: (me: StaffMe) => void };

export function LoginForm({ onSignedIn }: Props) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [isBusy, setIsBusy] = useState(false);

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!username || !password || isBusy) return;
    setIsBusy(true);
    setError("");
    try {
      onSignedIn(await staffApi.login(username.trim(), password));
    } catch (err) {
      setError(err instanceof StaffApiError ? err.message : "Sign-in failed.");
      setPassword("");
    } finally {
      setIsBusy(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="mx-auto mt-16 flex max-w-sm flex-col gap-4" aria-labelledby="staff-login">
      <h2 id="staff-login" className="text-xl font-bold">Staff sign-in</h2>
      <label className="mira-field">
        <span className="mira-label">Username</span>
        <input className="mira-input" autoComplete="username" value={username}
          onChange={(e) => setUsername(e.target.value)} maxLength={40} required />
      </label>
      <label className="mira-field">
        <span className="mira-label">Password</span>
        <input className="mira-input" type="password" autoComplete="current-password" value={password}
          onChange={(e) => setPassword(e.target.value)} maxLength={200} required />
      </label>
      {error ? <p role="alert" className="mira-error">{error}</p> : null}
      <button type="submit" className="mira-primary inline-flex items-center justify-center gap-2" disabled={isBusy}>
        <LogIn size={16} aria-hidden="true" />
        {isBusy ? "Signing in…" : "Sign in"}
      </button>
    </form>
  );
}
