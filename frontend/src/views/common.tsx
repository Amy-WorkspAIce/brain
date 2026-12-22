import type { Entry, Scope } from "../api";
import { Icon } from "@amy-workspaice/suite/icons";

export const SCOPES: [Scope, string][] = [
  ["all", "Everything I can see"],
  ["mine", "My brain"],
  ["shared", "Shared"],
  ["people", "Other people's public"],
];

export function ScopePicker({ value, onChange }: { value: Scope; onChange: (s: Scope) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value as Scope)} aria-label="Whose knowledge">
      {SCOPES.map(([v, label]) => (
        <option key={v} value={v}>
          {label}
        </option>
      ))}
    </select>
  );
}

export function KindPicker({ value, kinds, onChange }: { value: string; kinds: string[]; onChange: (k: string) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label="Kind">
      <option value="">All kinds</option>
      {kinds.map((k) => (
        <option key={k} value={k}>
          {k}
        </option>
      ))}
    </select>
  );
}

export function Badges({ e }: { e: Entry }) {
  return (
    <span className="badges">
      {e.you && <span className="tag you">You</span>}
      <span className={`kind kind-${e.kind}`}>{e.kind}</span>
      {e.visibility === "private" ? (
        <span className="tag" title="Only you see this; Amy can use it to help you">
          <Icon name="lock" size={12} /> private
        </span>
      ) : (
        <span className="tag ok">public</span>
      )}
      {e.shared && <span className="tag">shared</span>}
      {!e.mine && !e.shared && <span className="tag">{e.owner_name}</span>}
      {e.status === "proposed" && <span className="tag warn">waiting for you</span>}
      {e.created_by === "amy" && <span className="tag">by Amy</span>}
    </span>
  );
}

const PALETTE: Record<string, string> = {
  person: "var(--magenta)",
  project: "var(--cyan)",
  organization: "var(--warning)",
  place: "var(--success)",
  event: "#b48cff",
  decision: "#ff8c69",
};

export const colorOf = (kind: string) => PALETTE[kind] ?? "var(--ink-faint)";
