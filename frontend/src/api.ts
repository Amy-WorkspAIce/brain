const PREFIX = "amy.brain.";

function storageGet(key: string): string {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function storageSet(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    return;
  }
}

export const getApiKey = () => storageGet(`${PREFIX}apiKey`);
export const setApiKey = (key: string) => storageSet(`${PREFIX}apiKey`, key);

/** The hub's Open button (or Home) signs you in after "#": "amy-id=" a short-lived token naming
 * you, exchanged here for a session, or "amy-key=" the app's key. Returns an error to show, or "". */
export async function takeKeyFromUrl(): Promise<string> {
  const hash = window.location.hash;
  const id = hash.match(/amy-id=([^&]+)/);
  const key = hash.match(/amy-key=([^&]+)/);
  if (!id && !key) return "";
  history.replaceState(null, "", window.location.pathname + window.location.search);
  if (key) {
    setApiKey(decodeURIComponent(key[1]));
    return "";
  }
  try {
    const resp = await fetch("/api/auth/hub", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: decodeURIComponent(id![1]) }),
    });
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) return `Couldn't sign you in: ${body.detail ?? resp.statusText}. Open it again from Home.`;
    setApiKey(body.session);
    return "";
  } catch {
    return "Couldn't sign you in. Open it again from Home.";
  }
}

export class AuthError extends Error {}

export type Visibility = "private" | "public";
export type Scope = "all" | "mine" | "shared" | "people";

export type Entry = {
  id: string;
  owner: string;
  owner_name: string;
  kind: string;
  title: string;
  details: string;
  visibility: Visibility;
  status: "active" | "proposed";
  source_app: string | null;
  source_id: string | null;
  source_label: string | null;
  created_by: string;
  created_at: number;
  updated_at: number;
  shared: boolean;
  mine: boolean;
  can_edit: boolean;
  you?: boolean;
  human?: number | null;
};

export type Link = {
  id: string;
  owner: string;
  owner_name: string;
  from_id: string;
  to_id: string;
  type: string;
  details: string;
  since: string | null;
  until: string | null;
  visibility: Visibility;
  status: string;
  created_by: string;
  can_edit: boolean;
};

export type LinkType = { id: string; label: string; reverse: string; builtin: number };
export type Source = { app: string; item_id: string; label: string | null; open: string | null; read_at: number; gone: boolean };
export type ContactField = { kind: string; label: string; value: string };
export type NameParts = Partial<Record<NamePart, string>>;
export const NAME_PARTS = ["prefix", "given", "middle", "family", "suffix", "phonetic_given", "phonetic_middle", "phonetic_family"] as const;
export type NamePart = (typeof NAME_PARTS)[number];
export const NAME_LABELS: Record<NamePart, string> = {
  prefix: "Prefix",
  given: "First name",
  middle: "Middle name",
  family: "Last name",
  suffix: "Suffix",
  phonetic_given: "First name, as said",
  phonetic_middle: "Middle name, as said",
  phonetic_family: "Last name, as said",
};
export type LinkedContact = {
  id: string;
  name: string;
  member: string | null;
  photo?: string;
  fields: ContactField[];
  names?: NameParts;
  name_auto?: boolean;
};
export type PersonCheck = {
  id: string;
  title: string;
  why: string;
  suggest: "you" | "bot" | "not_person" | "unconfirmed";
  source: string;
  in_directory: boolean;
  you: string | null;
};
export type EntryDetail = Entry & {
  contact: { contact_id: string; name: string; member: string | null } | null;
  links: (Link & { direction: "in" | "out"; other: { id: string; title: string; kind: string } })[];
  sources: Source[];
  source_gone: boolean;
};
export type GraphSource = { id: string; app: string; item_id: string; label: string; open: string | null; entries: string[] };
export type Graph = { entries: Entry[]; links: Link[]; types: LinkType[]; sources: GraphSource[] };
type Brief = { id: string; title: string; kind: string };
export type Duplicate = { a: Brief & { you?: boolean }; b: Brief & { you?: boolean }; why?: string };

export type Question = {
  id: string;
  text: string;
  topic: string;
  about: string | null;
  why: string;
  weight: number;
  status: string;
  answer: string | null;
  created_at: number;
  source: { app: string; id: string; label?: string; open?: string } | null;
  reason: string | null;
  reason_text: string | null;
  from?: string;
  photo?: QuestionPhoto;
};

export type QuestionPhoto = {
  kind: "person" | "face" | "album";
  name: string;
  photos: number;
  albums: string[];
  face: boolean;
};

export type TalkMessage = { role: "you" | "amy"; text: string; at: number; earlier?: boolean };
export type Talk = {
  id: string;
  kind: "question" | "entry";
  ref: string;
  status: "open" | "done" | "dropped";
  messages: TalkMessage[];
  proposal: { lines: string[] } | null;
  updated_at: number;
};

export type MutedSource = { kind: "source" | "entry"; ref: string; label: string };

export type Activity = {
  id: string;
  owner: string;
  at: number;
  by: string;
  action: string;
  item_type: string;
  item_id: string;
  summary: string;
  undone: boolean;
  shared: boolean;
};

export type SystemInfo = {
  version: string;
  ai: boolean;
  sources: string[];
  accounts: boolean;
  me: { username: string; admin: boolean } | null;
  admin: boolean;
  directory?: boolean;
  counts: Record<string, number>;
};

export type MapLayout = "grouped" | "clustered" | "everything";
export type PhotosState = {
  state: "linked" | "not_connected" | "no_directory" | "error" | "unknown";
  at?: number | null;
  asked?: number | null;
  linked?: boolean | null;
};
export type MySettings = {
  auto_analyze: boolean;
  ask_first: boolean;
  map_layout?: MapLayout;
  ask_photos?: boolean;
  photos?: PhotosState;
};
export type Analysis = {
  running: boolean;
  last_run: number | null;
  read: number;
  added: number;
  error: string | null;
  [k: string]: unknown;
};
export type AppSettings = { ai_model: string; analysis: Analysis; sources: string[] };

export type NewEntry = { title: string; kind?: string; details?: string; shared?: boolean; visibility?: Visibility };

export class Api {
  constructor(private key: string) {}

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const json = typeof init.body === "string";
    const resp = await fetch(path, {
      ...init,
      headers: {
        Authorization: `Bearer ${this.key}`,
        ...(json ? { "Content-Type": "application/json" } : {}),
        ...init.headers,
      },
    });
    if (resp.status === 401) throw new AuthError("You're signed out. Open Brain again from Home.");
    if (!resp.ok) {
      let detail: unknown = await resp.text();
      try {
        detail = JSON.parse(detail as string).detail ?? detail;
      } catch {
        detail = detail || resp.statusText;
      }
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return (resp.status === 204 ? undefined : await resp.json()) as T;
  }

  private send<T>(path: string, method: string, body?: unknown) {
    return this.request<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });
  }

  system = () => this.request<SystemInfo>("/api/system");
  entries = (p: { q?: string; kind?: string; scope?: Scope; status?: "active" | "proposed" } = {}) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(p)) if (v) qs.set(k, v);
    return this.request<Entry[]>(`/api/entries?${qs}`);
  };
  graphFor = (scope: Scope, kind = "", q = "") =>
    this.request<Graph>(`/api/graph?${new URLSearchParams({ scope, kind, q })}`);
  graph = (scope: Scope, kind = "") =>
    this.request<Graph>(`/api/graph?scope=${scope}${kind ? `&kind=${encodeURIComponent(kind)}` : ""}`);
  entry = (id: string) => this.request<EntryDetail>(`/api/entries/${id}`);
  entryContact = (id: string) => this.request<{ available: boolean; contact: LinkedContact | null }>(`/api/entries/${id}/contact`);
  addEntry = (e: NewEntry) => this.send<Entry>("/api/entries", "POST", e);
  updateEntry = (id: string, patch: Partial<Pick<Entry, "title" | "kind" | "details" | "visibility">>) =>
    this.send<Entry>(`/api/entries/${id}`, "PATCH", patch);
  forget = (id: string) => this.send<void>(`/api/entries/${id}`, "DELETE");
  accept = (id: string) => this.send<Entry>(`/api/entries/${id}/accept`, "POST");
  linkTypes = () => this.request<LinkType[]>("/api/link-types");
  addLinkType = (label: string, reverse: string) => this.send<LinkType>("/api/link-types", "POST", { label, reverse });
  addLink = (l: { from: string; to: string; type: string; details?: string; since?: string; until?: string }) =>
    this.send<Link>("/api/links", "POST", l);
  updateLink = (id: string, patch: Partial<Pick<Link, "type" | "details" | "since" | "until" | "visibility">>) =>
    this.send<Link>(`/api/links/${id}`, "PATCH", patch);
  unlink = (id: string) => this.send<void>(`/api/links/${id}`, "DELETE");
  questions = (status: "open" | "answered" | "skipped" = "open") =>
    this.request<{ questions: Question[]; muted: string[]; muted_sources: MutedSource[] }>(`/api/questions?status=${status}`);
  answer = (id: string, answer: string) => this.send<{ answered: boolean; entry: string }>(`/api/questions/${id}/answer`, "POST", { answer });
  skip = (id: string, mute = false, notForMe = false) =>
    this.send<{ skipped: boolean; muted: boolean }>(`/api/questions/${id}/skip`, "POST", { mute, not_for_me: notForMe });
  answerWho = (id: string, who: { name?: string; entry_id?: string; note?: string; not_known?: boolean }) =>
    this.send<{ answered: boolean; entry: string | null; not_known?: boolean }>(`/api/questions/${id}/who`, "POST", who);
  questionFace = (id: string) => this.request<{ face: string | null }>(`/api/questions/${id}/face`);
  answerAgain = (id: string) => this.send<Talk & { undone: number; kept: string[] }>(`/api/questions/${id}/again`, "POST");
  currentTalk = (kind: Talk["kind"], ref: string) =>
    this.request<Talk | null>(`/api/talks?${new URLSearchParams({ kind, ref })}`);
  talk = (kind: Talk["kind"], ref: string, text: string) => this.send<Talk>("/api/talks", "POST", { kind, ref, text });
  saveTalk = (id: string) => this.send<Talk & { changes: { action: string; text: string }[] }>(`/api/talks/${id}/save`, "POST");
  dropTalk = (id: string) => this.send<Talk>(`/api/talks/${id}/drop`, "POST");
  addToDirectory = (id: string) => this.send<{ contact: LinkedContact }>(`/api/entries/${id}/contact`, "POST");
  notAContact = (id: string) => this.send<void>(`/api/entries/${id}/contact`, "DELETE");
  skipSource = (id: string) => this.send<{ skipped: number }>(`/api/questions/${id}/skip-source`, "POST");
  unmuteSource = (kind: MutedSource["kind"], ref: string) =>
    this.send<MutedSource[]>("/api/sources/muted", "PUT", { kind, ref, muted: false });
  setMuted = (topic: string, muted: boolean) => this.send<string[]>("/api/topics/muted", "PUT", { topic, muted });
  activity = () => this.request<Activity[]>("/api/activity");
  undo = (id: string) => this.send<{ undone: boolean }>(`/api/activity/${id}/undo`, "POST");
  mySettings = () => this.request<MySettings>("/api/me/settings");
  saveMySettings = (s: Partial<MySettings>) => this.send<MySettings>("/api/me/settings", "PUT", s);
  settings = () => this.request<AppSettings>("/api/settings");
  saveSettings = (s: { ai_model: string }) => this.send<AppSettings>("/api/settings", "PUT", s);
  analyzeNow = () => this.send<Analysis>("/api/analyze", "POST");
  merge = (id: string, into: string, options: { keep_details?: boolean; also_called?: boolean } = {}) =>
    this.send<EntryDetail>(`/api/entries/${id}/merge`, "POST", { into, ...options });
  notAPerson = (id: string, kind?: string) => this.send<{ entry: Entry | null }>(`/api/entries/${id}/not-a-person`, "POST", { kind: kind ?? null });
  realPerson = (id: string) => this.send<Entry>(`/api/entries/${id}/real-person`, "POST");
  reviewPeople = () => this.request<PersonCheck[]>("/api/people/review");
  contactNames = (id: string, body: { names?: NameParts; name?: string; name_auto?: boolean }) =>
    this.send<{ contact: LinkedContact }>(`/api/entries/${id}/contact`, "PATCH", body);
  forgetEverything = (id: string) =>
    this.send<{ forgot: string; links: number; questions: number; mentions: number }>(`/api/entries/${id}/forget-everything`, "POST");
  duplicates = () => this.request<Duplicate[]>("/api/duplicates");
  notDuplicates = (a: string, b: string) => this.send<void>("/api/duplicates/dismiss", "POST", { a, b });
  relate = (a: string, b: string, type: string) => this.send<Link>("/api/duplicates/relate", "POST", { a, b, type });
  /** Download my brain: fetched with the key, saved as a file. */
  downloadMine = async () => {
    const resp = await fetch("/api/me/export", { headers: { Authorization: `Bearer ${this.key}` } });
    if (!resp.ok) throw new Error(`Couldn't export: ${resp.statusText}`);
    const url = URL.createObjectURL(await resp.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = "my-brain.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  signOut = () => this.send<void>("/api/auth/sign-out", "POST").catch(() => undefined);
}

export function when(ts: number): string {
  const d = new Date(ts * 1000);
  const diff = Date.now() - d.getTime();
  if (diff < 60_000) return "just now";
  if (diff < 3_600_000) return `${Math.round(diff / 60_000)} min ago`;
  if (diff < 86_400_000) return `${Math.round(diff / 3_600_000)} h ago`;
  return d.toLocaleDateString();
}

export const KINDS = ["person", "character", "bot", "project", "organization", "place", "event", "fact", "preference", "decision", "howto", "topic", "thing"];
