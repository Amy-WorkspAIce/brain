import { useEffect, useState } from "react";
import { KINDS, when, type Duplicate, type Entry, type PersonCheck, type Scope } from "../api";
import type { Ctx } from "../App";
import { Badges, KindPicker, ScopePicker } from "./common";
import { NewEntryForm } from "./NewEntryForm";

const PEOPLE = [
  { value: "sibling", type: "sibling_of", label: "is a sibling of", flip: false },
  { value: "partner", type: "partner_of", label: "is the partner of", flip: false },
  { value: "family", type: "family_of", label: "is family of", flip: false },
  { value: "friend", type: "friend_of", label: "is a friend of", flip: false },
  { value: "colleague", type: "works_with", label: "works with", flip: false },
  { value: "a-parent", type: "parent_of", label: "is a parent of", flip: false },
  { value: "b-parent", type: "parent_of", label: "is a parent of", flip: true },
  { value: "a-manages", type: "manages", label: "manages", flip: false },
  { value: "b-manages", type: "manages", label: "manages", flip: true },
];

export function ListView({ ctx }: { ctx: Ctx }) {
  const { api, onError, open, changed, touch } = ctx;
  const [q, setQ] = useState("");
  const [scope, setScope] = useState<Scope>("all");
  const [kind, setKind] = useState("");
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [proposed, setProposed] = useState<Entry[]>([]);
  const [adding, setAdding] = useState(false);
  const [dupes, setDupes] = useState<Duplicate[]>([]);
  const [checks, setChecks] = useState<PersonCheck[]>([]);

  useEffect(() => {
    api.duplicates().then(setDupes).catch(onError);
    api.reviewPeople().then(setChecks).catch(() => setChecks([]));
  }, [api, changed, onError]);

  const merge = (from: string, into: string) => api.merge(from, into).then(touch).catch(onError);
  const relate = (a: string, b: string, type: string) => api.relate(a, b, type).then(touch).catch(onError);

  useEffect(() => {
    const t = setTimeout(() => {
      api.entries({ q, scope, kind }).then(setEntries).catch(onError);
    }, 200);
    return () => clearTimeout(t);
  }, [api, q, scope, kind, changed, onError]);

  useEffect(() => {
    api.entries({ status: "proposed" }).then(setProposed).catch(onError);
  }, [api, changed, onError]);

  return (
    <div className="page">
      <div className="toolbar">
        <input type="search" placeholder="Search your brain" value={q} onChange={(e) => setQ(e.target.value)} />
        <ScopePicker value={scope} onChange={setScope} />
        <KindPicker value={kind} kinds={KINDS} onChange={setKind} />
        <button className="primary" onClick={() => setAdding(true)}>
          Add
        </button>
      </div>
      {adding && (
        <NewEntryForm
          ctx={ctx}
          onDone={(id) => {
            setAdding(false);
            if (id) open(id);
          }}
        />
      )}
      {proposed.length > 0 && (
        <section className="card proposals">
          <h2>Amy wants to remember</h2>
          <p className="muted small">You asked Amy to check first. Keep what's right; forget the rest.</p>
          {proposed.map((e) => (
            <div key={e.id} className="proposal">
              <button className="link" onClick={() => open(e.id)}>
                {e.title}
              </button>
              <span className="muted small">{e.details.slice(0, 140)}</span>
              <span className="actions">
                <button
                  className="secondary"
                  onClick={() =>
                    api
                      .accept(e.id)
                      .then(touch)
                      .catch(onError)
                  }
                >
                  Keep
                </button>
                <button
                  className="link danger"
                  onClick={() =>
                    api
                      .forget(e.id)
                      .then(touch)
                      .catch(onError)
                  }
                >
                  Forget
                </button>
              </span>
            </div>
          ))}
        </section>
      )}
      {checks.length > 0 && (
        <section className="card proposals">
          <h2>People to check</h2>
          <p className="muted small">
            These may not be real people, or may be you under a name Brain made up. Nothing changes until you choose, and each choice can be undone from
            Activity. Only real people go to Directory.
          </p>
          {checks.map((c) => (
            <div key={c.id} className="proposal">
              <span>
                <button className="link" onClick={() => open(c.id)}>
                  {c.title}
                </button>{" "}
                <span className="faint small">{c.why}</span>
              </span>
              <span className="actions">
                {c.suggest === "you" && c.you && (
                  <button className="secondary" onClick={() => api.merge(c.id, "me", { keep_details: false }).then(touch).catch(onError)}>
                    It's me: merge into You
                  </button>
                )}
                {c.suggest === "bot" && (
                  <button className="secondary" onClick={() => api.notAPerson(c.id, "bot").then(touch).catch(onError)}>
                    It's a bot
                  </button>
                )}
                <button className="secondary" onClick={() => api.notAPerson(c.id, "thing").then(touch).catch(onError)}>
                  Not a person
                </button>
                {c.suggest !== "you" && c.suggest !== "bot" && (
                  <button className="link" onClick={() => api.realPerson(c.id).then(touch).catch(onError)}>
                    A real person
                  </button>
                )}
              </span>
            </div>
          ))}
        </section>
      )}
      {dupes.length > 0 && (
        <section className="card proposals">
          <h2>Possible duplicates</h2>
          <p className="muted small">These look like the same thing. Merge them to keep one, link them if one is part of the other or they're related, or say they're different. For people, merges and relationships reach their contacts in Directory too.</p>
          {dupes.slice(0, 10).map(({ a, b }) => (
            <div key={`${a.id}-${b.id}`} className="proposal">
              <span>
                <button className="link" onClick={() => open(a.id)}>
                  {a.title}
                </button>{" "}
                and{" "}
                <button className="link" onClick={() => open(b.id)}>
                  {b.title}
                </button>{" "}
                <span className="faint small">({a.kind})</span>
              </span>
              <span className="actions">
                {!a.you && (
                  <button className="secondary" onClick={() => void merge(a.id, b.id)}>
                    {b.you ? "It's me: merge into You" : `Keep ${b.title}`}
                  </button>
                )}
                {!b.you && (
                  <button className="secondary" onClick={() => void merge(b.id, a.id)}>
                    {a.you ? "It's me: merge into You" : `Keep ${a.title}`}
                  </button>
                )}
                <select
                  aria-label={`Relate ${a.title} and ${b.title}`}
                  value=""
                  onChange={(ev) => {
                    const how = ev.target.value;
                    if (how === "a-in-b") void relate(a.id, b.id, "part_of");
                    if (how === "b-in-a") void relate(b.id, a.id, "part_of");
                    if (how === "related") void relate(a.id, b.id, "related");
                    const people = PEOPLE.find((p) => p.value === how);
                    if (people) void (people.flip ? relate(b.id, a.id, people.type) : relate(a.id, b.id, people.type));
                  }}
                >
                  <option value="">Relate…</option>
                  <option value="a-in-b">
                    {a.title} is part of {b.title}
                  </option>
                  <option value="b-in-a">
                    {b.title} is part of {a.title}
                  </option>
                  <option value="related">They're related</option>
                  {a.kind === "person" && b.kind === "person" &&
                    PEOPLE.map((p) => (
                      <option key={p.value} value={p.value}>
                        {p.flip ? b.title : a.title} {p.label} {p.flip ? a.title : b.title}
                      </option>
                    ))}
                </select>
                <button
                  className="link"
                  onClick={() =>
                    api
                      .notDuplicates(a.id, b.id)
                      .then(() => setDupes((d) => d.filter((x) => x.a.id !== a.id || x.b.id !== b.id)))
                      .catch(onError)
                  }
                >
                  Not the same
                </button>
              </span>
            </div>
          ))}
        </section>
      )}
      {entries?.length === 0 && <p className="muted">Nothing matches.</p>}
      <ul className="entries">
        {entries?.map((e) => (
          <li key={e.id}>
            <button className="entry-row" onClick={() => open(e.id)}>
              <span className="title">{e.title}</span>
              <Badges e={e} />
              {e.details && <span className="muted small clamp">{e.details}</span>}
              <span className="faint small">
                {when(e.updated_at)}
                {e.source_label ? ` · from ${e.source_label}` : ""}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
