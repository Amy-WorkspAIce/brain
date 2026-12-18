import { useState } from "react";
import { KINDS, type Visibility } from "../api";
import type { Ctx } from "../App";

export function NewEntryForm({ ctx, onDone }: { ctx: Ctx; onDone: (id: string | null) => void }) {
  const { api, system, onError, touch } = ctx;
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState("thing");
  const [details, setDetails] = useState("");
  const [visibility, setVisibility] = useState<Visibility>("private");
  const [shared, setShared] = useState(false);
  const [busy, setBusy] = useState(false);

  return (
    <form
      className="card new-entry"
      onSubmit={(e) => {
        e.preventDefault();
        if (!title.trim()) return;
        setBusy(true);
        api
          .addEntry({ title: title.trim(), kind, details, visibility, shared })
          .then((entry) => {
            touch();
            onDone(entry.id);
          })
          .catch(onError)
          .finally(() => setBusy(false));
      }}
    >
      <div className="row">
        <input autoFocus placeholder="Who or what" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} />
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Kind">
          {KINDS.map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
      </div>
      <textarea rows={3} placeholder="What to remember" value={details} onChange={(e) => setDetails(e.target.value)} />
      <div className="row">
        <label>
          <input type="checkbox" checked={visibility === "public"} onChange={(e) => setVisibility(e.target.checked ? "public" : "private")} /> Everyone
          can see it
        </label>
        {system?.admin && system.accounts && (
          <label title="Shared knowledge belongs to the whole install. Private shared knowledge is only for Amy to use.">
            <input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} /> Shared knowledge
          </label>
        )}
      </div>
      <div className="row">
        <button type="submit" className="primary" disabled={busy || !title.trim()}>
          Save
        </button>
        <button type="button" className="secondary" onClick={() => onDone(null)}>
          Cancel
        </button>
      </div>
    </form>
  );
}
