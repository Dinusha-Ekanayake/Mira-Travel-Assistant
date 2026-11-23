// Browser-side client for the staff API (via the /api/staff proxy). Every response is
// validated with Zod; every write sends the CSRF header the API requires.
import { z } from "zod";

export const STATUSES = ["new", "contacted", "quoted", "won", "lost"] as const;
export type EnquiryStatus = (typeof STATUSES)[number];

const Me = z.object({ username: z.string(), role: z.string() });
export type StaffMe = z.infer<typeof Me>;

const Note = z.object({ author: z.string(), body: z.string(), created_at: z.string() });

const Enquiry = z.object({
  enquiry_id: z.string(),
  kind: z.string(),
  reason: z.string(),
  staff_flag: z.boolean(),
  status: z.enum(STATUSES),
  summary: z.record(z.string(), z.unknown()),
  quote_id: z.string().nullable(),
  trace_url: z.string().nullable(),
  created_at: z.string(),
  notes: z.array(Note),
});
export type Enquiry = z.infer<typeof Enquiry>;

const Line = z.object({
  description: z.string(),
  quantity: z.string(),
  unit_amount: z.string(),
  currency: z.string(),
  amount: z.string(),
  source: z.string(),
});

const StaffQuote = z.object({
  quote_id: z.string(),
  tour_id: z.string(),
  tour_name: z.string(),
  start_date: z.string(),
  price_usd: z.string(),
  deposit_usd: z.string(),
  cost_usd: z.string(),
  gross_profit_pct: z.string(),
  vehicle: z.string(),
  lines: z.array(Line),
  settings: z.record(z.string(), z.unknown()),
  trace_url: z.string().nullable(),
});
export type StaffQuote = z.infer<typeof StaffQuote>;

const Detail = z.object({ enquiry: Enquiry, quote: StaffQuote.nullable() });
export type EnquiryDetail = z.infer<typeof Detail>;

const Finding = z.object({ code: z.string(), severity: z.enum(["block", "warn"]), message: z.string() });
export type Finding = z.infer<typeof Finding>;
const ErrorBody = z.object({ detail: z.string().max(500), findings: z.array(Finding).optional() });

export class StaffApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly findings: Finding[] = [],
  ) {
    super(message);
  }
}

const FRIENDLY: Record<number, string> = {
  401: "Please sign in.",
  403: "You don't have permission to do that.",
  409: "Someone else changed this. Reload and try again.",
  422: "Check the details and try again.",
  404: "That item no longer exists.",
  429: "Too many sign-in attempts. Try again in a minute.",
  503: "The staff service is not reachable right now.",
};

export async function call<T>(
  path: string,
  schema: z.ZodType<T>,
  body?: unknown,
  method?: "POST" | "PUT",
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/staff/${path}`, {
      method: body === undefined ? "GET" : (method ?? "POST"),
      credentials: "same-origin",
      cache: "no-store",
      headers: body === undefined ? {} : { "content-type": "application/json", "x-mira-csrf": "1" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new StaffApiError(FRIENDLY[503], 503);
  }
  if (response.status === 403 || response.status === 409 || response.status === 422) {
    // Workflow messages from the API are written for staff; show them as they are.
    const parsed = ErrorBody.safeParse(await response.json().catch(() => null));
    if (parsed.success) throw new StaffApiError(parsed.data.detail, response.status, parsed.data.findings ?? []);
  }
  if (!response.ok) {
    const fallback = response.status === 401 && path === "login" ? "Wrong username or password." : undefined;
    throw new StaffApiError(fallback ?? FRIENDLY[response.status] ?? "Something went wrong.", response.status);
  }
  if (response.status === 204) return undefined as T;
  const parsed = schema.safeParse(await response.json().catch(() => null));
  if (!parsed.success) throw new StaffApiError("Unexpected response from the staff service.", 502);
  return parsed.data;
}

export const staffApi = {
  me: () => call("me", Me),
  login: (username: string, password: string) => call("login", Me, { username, password }),
  logout: () => call("logout", z.undefined(), {}),
  list: (status?: EnquiryStatus) => call(`enquiries${status ? `?status=${status}` : ""}`, z.array(Enquiry)),
  detail: (id: string) => call(`enquiries/${encodeURIComponent(id)}`, Detail),
  addNote: (id: string, body: string) => call(`enquiries/${encodeURIComponent(id)}/notes`, Enquiry, { body }),
  setStatus: (id: string, status: EnquiryStatus) =>
    call(`enquiries/${encodeURIComponent(id)}/status`, Enquiry, { status }),
};

/** Only follow http(s) trace links. */
export function safeLink(url: string | null): string | undefined {
  if (!url) return undefined;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? url : undefined;
  } catch {
    return undefined;
  }
}
