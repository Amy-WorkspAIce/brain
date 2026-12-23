import { useEffect, useState } from "react";
import { KINDS, when, type EntryDetail, type LinkedContact, type LinkType } from "../api";
import type { Ctx } from "../App";
import { Icon } from "@amy-workspaice/suite/icons";
import { appName, openInApp } from "../openInApp";
import { Badges } from "./common";
import { TalkBox } from "./TalkBox";

export function EntryDrawer({ ctx, id, onClose }: { ctx: Ctx; id: string; onClose: () => void }) {
  const { api, system, onError, open, touch } = ctx;
  const [e, setE] = useState<EntryDetail | null>(null);
  const [types, setTypes] = useState<LinkType[]>([]);
  const [draft, setDraft] = useState({ title: "", kind: "", details: "" });
  const [linking, setLinking] = useState(false);
  const [missing, setMissing] = useState(false);
  const [merging, setMerging] = useState(false);
  const [sure, setSure] = useState(false);
  const [talking, setTalking] = useState(false);

  const load = () =>
    api
      .entry(id)
      .then((d) => {
        setE(d);
        setDraft({ title: d.title, kind: d.kind, details: d.details });
      })
      .catch((err) => {
        if (String(err).includes("No such")) setMissing(true);
        else onError(err);
      });

  useEffect(() => {
    void load();
    setMerging(false);
    setSure(false);
    setTalking(false);
    api.linkTypes().then(setTypes).catch(onError);
  }, [id]);

  const openSource = (app: string, path: string | null) =>
    void openInApp(app, path ?? "/").then((ok) => {
      if (!ok) onError(new Error(`Open ${appName(app)} from Home to find this file.`));
    });

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") onClose();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  const saveField = (field: "title" | "kind" | "details") => {
    if (!e || draft[field] === e[field] || !draft[field].trim() && field !== "details") return;
    api
      .updateEntry(e.id, { [field]: draft[field] })
      .then(() => {
        touch();
        return load();
      })
      .catch(onError);
  };

  const label = (t: string, dir: "in" | "out") => {
    const lt = types.find((x) => x.id === t);
    return lt ? (dir === "out" ? lt.label : lt.reverse) : t;
  };

  return (
    <>
      <div className="drawer-scrim" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-label="Entry">
        <div className="drawer-head">
          <button className="link" onClick={onClose} aria-label="Close">
            <Icon name="close" size={20} />
          </button>
        </div>
        {missing && <p className="muted">This entry is gone, or isn't yours to see.</p>}
        {e && (
          <div className="drawer-body">
            {e.can_edit ? (
              <input className="title-input" value={draft.title} onChange={(ev) => setDraft({ ...draft, title: ev.target.value })} onBlur={() => saveField("title")} />
            ) : (
              <h2>{e.title}</h2>
            )}
            <Badges e={e} />
            {e.status === "proposed" && (
              <div className="notice">
                Amy wants to remember this.{" "}
                <button className="secondary" onClick={() => api.accept(e.id).then(() => { touch(); return load(); }).catch(onError)}>
                  Keep
                </button>
              </div>
            )}
            {e.can_edit && (
              <div className="row">
                <select
                  value={draft.kind}
                  aria-label="Kind"
                  onChange={(ev) => {
                    setDraft({ ...draft, kind: ev.target.value });
                    api.updateEntry(e.id, { kind: ev.target.value }).then(() => { touch(); return load(); }).catch(onError);
                  }}
                >
                  {[...new Set([...KINDS, e.kind])].map((k) => (
                    <option key={k}>{k}</option>
                  ))}
                </select>
                <select
                  value={e.visibility}
                  aria-label="Who can see it"
                  onChange={(ev) =>
                    api
                      .updateEntry(e.id, { visibility: ev.target.value as "private" | "public" })
                      .then(() => { touch(); return load(); })
                      .catch(onError)
                  }
                >
                  <option value="private">{e.shared ? "Private: only Amy uses it" : "Private: only me (and Amy for me)"}</option>
                  <option value="public">Public: everyone can see it</option>
                </select>
              </div>
            )}
            {e.can_edit ? (
              <textarea
                rows={8}
                placeholder="What to remember"
                value={draft.details}
                onChange={(ev) => setDraft({ ...draft, details: ev.target.value })}
                onBlur={() => saveField("details")}
              />
            ) : (
              <p className="details">{e.details || <span className="muted">No details.</span>}</p>
            )}
            <p className="faint small">
              {e.created_by === "amy" ? "Added by Amy" : `Added by ${e.created_by}`} · updated {when(e.updated_at)}
              {e.source_label && !e.sources.length && ` · from ${e.source_label}`}
              {!e.mine && ` · ${e.owner_name}'s`}
            </p>
            {e.can_edit &&
              (talking ? (
                <section className="talk-entry">
                  <h3>What's wrong or missing?</h3>
                  <TalkBox
                    ctx={ctx}
                    kind="entry"
                    refId={e.id}
                    placeholder="Tell Amy in your own words, e.g. “She moved to Denver last year”"
                    onSaved={() => {
                      touch();
                      setTalking(false);
                      void load();
                    }}
                  >
                    <button className="link small" type="button" onClick={() => setTalking(false)}>
                      Close
                    </button>
                  </TalkBox>
                </section>
              ) : (
                <button className="link small talk-open" onClick={() => setTalking(true)}>
                  <Icon name="comment" /> Something wrong? Tell Amy
                </button>
              ))}
            {e.contact && <ContactCard ctx={ctx} entryId={e.id} name={e.contact.name} onOpen={(cid) => openSource("directory", `/c/${cid}`)} />}
            {e.kind === "person" && e.can_edit && !e.you && system?.directory && (
              <div className="row">
                {e.contact ? (
                  <button
                    className="link small"
                    title="Unlink this person from Directory, and don't add them again"
                    onClick={() => api.notAContact(e.id).then(() => { touch(); return load(); }).catch(onError)}
                  >
                    Not a contact
                  </button>
                ) : (
                  <button
                    className="secondary"
                    onClick={() => api.addToDirectory(e.id).then(() => { touch(); return load(); }).catch(onError)}
                  >
                    <Icon name="user" /> Add to Directory
                  </button>
                )}
              </div>
            )}
            {e.source_gone && (
              <div className="notice warn">
                The {e.sources.length === 1 ? "file" : "files"} this came from {e.sources.length === 1 ? "is" : "are"} gone, so it may be out of date.
                {e.can_edit && (
                  <button className="secondary" onClick={() => api.forget(e.id).then(() => { touch(); onClose(); }).catch(onError)}>
                    Forget it
                  </button>
                )}
              </div>
            )}
            {e.sources.length > 0 && (
              <>
                <h3>Where it comes from</h3>
                <ul className="sources">
                  {e.sources.map((src) => (
                    <li key={`${src.app}:${src.item_id}`}>
                      {src.gone ? (
                        <span className="muted">{src.label ?? src.item_id}</span>
                      ) : (
                        <button className="link" onClick={() => openSource(src.app, src.open)}>
                          {src.label ?? src.item_id}
                        </button>
                      )}
                      <span className="faint small">
                        {" "}
                        ({appName(src.app)}), read {when(src.read_at)}
                        {src.gone && " · gone"}
                      </span>
                    </li>
                  ))}
                </ul>
              </>
            )}

            <h3>Relationships</h3>
            {e.links.length === 0 && <p className="muted small">None yet.</p>}
            <ul className="links">
              {e.links.map((l) => (
                <li key={l.id}>
                  <span className="muted">{label(l.type, l.direction)}</span>{" "}
                  <button className="link" onClick={() => open(l.other.id)}>
                    {l.other.title}
                  </button>
                  {(l.since || l.until) && (
                    <span className="faint small">
                      {" "}
                      ({l.since ?? "?"}–{l.until ?? "now"})
                    </span>
                  )}
                  {l.details && <span className="faint small"> · {l.details}</span>}
                  {l.can_edit && (
                    <button
                      className="link small danger"
                      aria-label="Remove relationship"
                      onClick={() => api.unlink(l.id).then(() => { touch(); return load(); }).catch(onError)}
                    >
                      <Icon name="close" size={12} />
                    </button>
                  )}
                </li>
              ))}
            </ul>
            {e.can_edit &&
              (linking ? (
                <LinkForm
                  ctx={ctx}
                  from={e.title}
                  types={types}
                  canAddType={!!system?.admin}
                  onTypes={setTypes}
                  onDone={() => {
                    setLinking(false);
                    void load();
                  }}
                />
              ) : (
                <button className="secondary" onClick={() => setLinking(true)}>
                  <Icon name="link" /> Connect to…
                </button>
              ))}

            {e.can_edit &&
              (merging ? (
                <MergeForm ctx={ctx} entry={e} onCancel={() => setMerging(false)} />
              ) : (
                <button className="secondary" onClick={() => setMerging(true)}>
                  <Icon name="move" /> Merge into…
                </button>
              ))}

            {e.can_edit && (
              <div className="danger-zone">
                <button
                  className="link danger"
                  onClick={() =>
                    api
                      .forget(e.id)
                      .then(() => {
                        touch();
                        onClose();
                      })
                      .catch(onError)
                  }
                >
                  <Icon name="trash" /> Forget this
                </button>
                {sure ? (
                  <span className="confirm">
                    Also removes its relationships, questions about it, and lines that mention it in your other entries.{" "}
                    <button
                      className="danger-button"
                      onClick={() =>
                        api
                          .forgetEverything(e.id)
                          .then(() => {
                            touch();
                            onClose();
                          })
                          .catch(onError)
                      }
                    >
                      Forget everything
                    </button>{" "}
                    <button className="secondary" onClick={() => setSure(false)}>
                      Cancel
                    </button>
                  </span>
                ) : (
                  <button className="link danger" onClick={() => setSure(true)}>
                    Forget everything about this…
                  </button>
                )}
                <span className="faint small">You can undo either from Activity.</span>
              </div>
            )}
          </div>
        )}
      </aside>
    </>
  );
}

function LinkForm({
  ctx,
  from,
  types,
  canAddType,
  onTypes,
  onDone,
}: {
  ctx: Ctx;
  from: string;
  types: LinkType[];
  canAddType: boolean;
  onTypes: (t: LinkType[]) => void;
  onDone: () => void;
}) {
  const { api, onError, touch } = ctx;
  const [to, setTo] = useState("");
  const [type, setType] = useState("related");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [details, setDetails] = useState("");
  const [options, setOptions] = useState<string[]>([]);

  useEffect(() => {
    if (!to.trim()) return setOptions([]);
    const t = setTimeout(() => {
      api
        .entries({ q: to })
        .then((r) => setOptions(r.map((x) => x.title).filter((x) => x !== from).slice(0, 8)))
        .catch(() => setOptions([]));
    }, 200);
    return () => clearTimeout(t);
  }, [api, to, from]);

  return (
    <form
      className="card link-form"
      onSubmit={(ev) => {
        ev.preventDefault();
        if (!to.trim()) return;
        const link = () => api.addLink({ from, to: to.trim(), type, details, since: since || undefined, until: until || undefined });
        link()
          .catch((err) => {
            if (!String(err).includes("No entry called")) throw err;
            return api.addEntry({ title: to.trim() }).then(link);
          })
          .then(() => {
            touch();
            onDone();
          })
          .catch(onError);
      }}
    >
      <div className="row">
        <select
          value={type}
          aria-label="Relationship"
          onChange={(ev) => setType(ev.target.value)}
        >
          {types.map((t) => (
            <option key={t.id} value={t.id}>
              {t.label}
            </option>
          ))}
        </select>
        <input list="link-targets" placeholder="Who or what" value={to} onChange={(ev) => setTo(ev.target.value)} />
        <datalist id="link-targets">
          {options.map((o) => (
            <option key={o} value={o} />
          ))}
        </datalist>
      </div>
      <div className="row">
        <input placeholder="Since (e.g. 2024)" value={since} onChange={(ev) => setSince(ev.target.value)} maxLength={20} />
        <input placeholder="Until" value={until} onChange={(ev) => setUntil(ev.target.value)} maxLength={20} />
      </div>
      <input placeholder="Notes" value={details} onChange={(ev) => setDetails(ev.target.value)} maxLength={2000} />
      {canAddType && <NewTypeForm ctx={ctx} onAdded={(t) => { onTypes([...types, t]); setType(t.id); }} />}
      <div className="row">
        <button type="submit" className="primary" disabled={!to.trim()}>
          Connect
        </button>
        <button type="button" className="secondary" onClick={onDone}>
          Cancel
        </button>
      </div>
      <p className="faint small">A name that isn't in your brain yet is added as a new private entry.</p>
    </form>
  );
}

function NewTypeForm({ ctx, onAdded }: { ctx: Ctx; onAdded: (t: LinkType) => void }) {
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState("");
  const [reverse, setReverse] = useState("");
  if (!open)
    return (
      <button type="button" className="link small" onClick={() => setOpen(true)}>
        New kind of relationship
      </button>
    );
  return (
    <div className="row">
      <input placeholder="e.g. mentors" value={label} onChange={(ev) => setLabel(ev.target.value)} maxLength={40} />
      <input placeholder="Other way (mentored by)" value={reverse} onChange={(ev) => setReverse(ev.target.value)} maxLength={40} />
      <button
        type="button"
        className="secondary"
        disabled={!label.trim()}
        onClick={() =>
          ctx.api
            .addLinkType(label, reverse)
            .then((t) => {
              onAdded(t);
              setOpen(false);
            })
            .catch(ctx.onError)
        }
      >
        Add
      </button>
    </div>
  );
}

function MergeForm({ ctx, entry, onCancel }: { ctx: Ctx; entry: EntryDetail; onCancel: () => void }) {
  const { api, onError, open, touch } = ctx;
  const [q, setQ] = useState("");
  const [options, setOptions] = useState<{ id: string; title: string; kind: string }[]>([]);

  useEffect(() => {
    if (!q.trim()) return setOptions([]);
    const t = setTimeout(() => {
      api
        .entries({ q, scope: entry.shared ? "shared" : "mine" })
        .then((r) => setOptions(r.filter((x) => x.id !== entry.id && x.can_edit).slice(0, 8)))
        .catch(() => setOptions([]));
    }, 200);
    return () => clearTimeout(t);
  }, [api, q, entry.id, entry.shared]);

  return (
    <div className="card link-form">
      <p className="small">
        Merge <strong>{entry.title}</strong> into another entry that's the same {entry.kind}. Its details, relationships and questions move over,
        and this entry goes away. You can undo it from Activity.
      </p>
      <input autoFocus placeholder="The entry to keep" value={q} onChange={(ev) => setQ(ev.target.value)} />
      <ul className="merge-options">
        {options.map((o) => (
          <li key={o.id}>
            <button
              className="secondary"
              onClick={() =>
                api
                  .merge(entry.id, o.id)
                  .then((kept) => {
                    touch();
                    open(kept.id);
                  })
                  .catch(onError)
              }
            >
              Merge into {o.title} <span className="faint small">({o.kind})</span>
            </button>
          </li>
        ))}
      </ul>
      <button className="link small" onClick={onCancel}>
        Cancel
      </button>
    </div>
  );
}

const FIELD_LABELS: Record<string, string> = {
  email: "Email",
  phone: "Phone",
  org: "Works at",
  address: "Address",
  birthday: "Birthday",
  link: "Link",
  other: "Other",
};

/** The person's contact details, read from Directory when the entry opens (Brain keeps no copy). */
function ContactCard({ ctx, entryId, name, onOpen }: { ctx: Ctx; entryId: string; name: string; onOpen: (id: string) => void }) {
  const [contact, setContact] = useState<LinkedContact | null | undefined>(undefined);
  useEffect(() => {
    ctx.api
      .entryContact(entryId)
      .then((r) => setContact(r.contact))
      .catch(() => setContact(null));
  }, [ctx.api, entryId]);
  return (
    <section className="contact-card">
      <h3>Contact details</h3>
      {contact === undefined ? (
        <p className="muted small">Loading from Directory…</p>
      ) : contact === null ? (
        <p className="muted small">Linked to {name} in Directory, but their details can't be read right now.</p>
      ) : (
        <>
          {contact.photo && <img className="contact-face" src={contact.photo} alt={`${contact.name}'s photo`} />}
          {contact.fields.length === 0 ? (
            <p className="muted small">No details in Directory yet.</p>
          ) : (
            <dl className="contact-fields">
              {contact.fields.map((f, i) => (
                <div key={i}>
                  <dt className="faint small">
                    {FIELD_LABELS[f.kind] ?? f.kind}
                    {f.label && f.kind !== "org" ? ` · ${f.label}` : ""}
                  </dt>
                  <dd>{f.kind === "org" && f.label ? `${f.label} at ${f.value}` : f.value}</dd>
                </div>
              ))}
            </dl>
          )}
          <button className="link small" onClick={() => onOpen(contact.id)}>
            <Icon name="user" /> Open in Directory
          </button>
        </>
      )}
    </section>
  );
}
