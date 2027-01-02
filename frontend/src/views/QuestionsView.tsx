import { useEffect, useState } from "react";
import { when, type Entry, type MutedSource, type Question, type Talk } from "../api";
import type { Ctx } from "../App";
import { Icon } from "@amy-workspaice/suite/icons";
import { appName, openInApp } from "../openInApp";
import { TalkBox } from "./TalkBox";

export function QuestionsView({ ctx }: { ctx: Ctx }) {
  const { api, onError, open, changed, touch } = ctx;
  const [status, setStatus] = useState<"open" | "answered" | "skipped">("open");
  const [questions, setQuestions] = useState<Question[] | null>(null);
  const [muted, setMuted] = useState<string[]>([]);
  const [mutedSources, setMutedSources] = useState<MutedSource[]>([]);
  const [reopened, setReopened] = useState<{ id: string; talk: Talk } | null>(null);

  useEffect(() => {
    api
      .questions(status)
      .then((r) => {
        setQuestions(r.questions);
        setMuted(r.muted);
        setMutedSources(r.muted_sources);
      })
      .catch(onError);
  }, [api, status, changed, onError]);

  return (
    <div className="page">
      <h1>Questions</h1>
      <p className="muted">
        Gaps only you can fill: who someone is to you, what a project of yours is for. Answer in your own words: Amy may ask back, and
        shows what she'll save before she saves it. Skip what you like; if a question isn't yours to answer, say so and Brain stops asking
        about it. Answers are saved privately to your brain, and you can answer again later.
      </p>
      <div className="tabs">
        {(["open", "answered", "skipped"] as const).map((s) => (
          <button key={s} className={status === s ? "active" : ""} onClick={() => setStatus(s)}>
            {s === "open" ? "To answer" : s === "answered" ? "Answered" : "Skipped"}
          </button>
        ))}
      </div>
      {questions?.length === 0 && <p className="muted">{status === "open" ? "No questions right now." : "None yet."}</p>}
      {questions?.map((q) => (
        <QuestionCard
          key={q.id}
          q={q}
          ctx={ctx}
          onOpen={open}
          onDone={touch}
          onError={onError}
          start={reopened?.id === q.id ? reopened.talk : null}
          onReopened={(talk) => {
            setReopened({ id: q.id, talk });
            setStatus("open");
            touch();
          }}
        />
      ))}
      {mutedSources.length > 0 && (
        <section>
          <h2>Brain won't ask about</h2>
          <div className="chips">
            {mutedSources.map((m) => (
              <span key={`${m.kind}:${m.ref}`} className="tag">
                {m.label || m.ref}
                <button
                  className="link small"
                  aria-label={`Allow questions about ${m.label || m.ref}`}
                  onClick={() =>
                    api
                      .unmuteSource(m.kind, m.ref)
                      .then(setMutedSources)
                      .catch(onError)
                  }
                >
                  <Icon name="close" size={12} />
                </button>
              </span>
            ))}
          </div>
        </section>
      )}
      {muted.length > 0 && (
        <section>
          <h2>Topics Amy won't ask about</h2>
          <div className="chips">
            {muted.map((t) => (
              <span key={t} className="tag">
                {t}
                <button
                  className="link small"
                  aria-label={`Allow questions about ${t}`}
                  onClick={() =>
                    api
                      .setMuted(t, false)
                      .then(setMuted)
                      .catch(onError)
                  }
                >
                  <Icon name="close" size={12} />
                </button>
              </span>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function QuestionCard({
  q,
  ctx,
  onOpen,
  onDone,
  onError,
  start,
  onReopened,
}: {
  q: Question;
  ctx: Ctx;
  onOpen: (id: string) => void;
  onDone: () => void;
  onError: (e: unknown) => void;
  start: Talk | null;
  onReopened: (talk: Talk) => void;
}) {
  const [busy, setBusy] = useState(false);
  const act = (p: Promise<unknown>) => {
    setBusy(true);
    p.then(onDone)
      .catch(onError)
      .finally(() => setBusy(false));
  };
  const src = q.source;
  const from = src ? src.label || appName(src.app) : null;
  const openSource = () =>
    src &&
    void openInApp(src.app, src.open ?? "/").then((ok) => {
      if (!ok) onError(new Error(`Open ${appName(src.app)} from Home to find this file.`));
    });
  const who = q.status === "open" && q.photo && q.photo.kind !== "album";
  return (
    <div className="card question">
      {q.photo?.face && <Face q={q} ctx={ctx} />}
      <p className="q-text">{q.text}</p>
      <p className="faint small">
        {q.topic && <span className="tag">{q.topic}</span>} {q.why} · {when(q.created_at)}
        {q.about && (
          <>
            {" · "}
            <button className="link small" onClick={() => onOpen(q.about!)}>
              see entry
            </button>
          </>
        )}
        {src && (
          <>
            {" · from "}
            {src.open && src.app !== "ai-platform" ? (
              <button className="link small" onClick={openSource}>
                {from}
              </button>
            ) : (
              from
            )}
          </>
        )}
        {!src && q.from && <> · {q.from}</>}
      </p>
      {who ? (
        <WhoAnswer q={q} ctx={ctx} busy={busy} act={act} />
      ) : q.status === "open" ? (
        <TalkBox ctx={ctx} kind="question" refId={q.id} placeholder="Your answer, in your own words" start={start} onSaved={onDone}>
          <button className="secondary" type="button" disabled={busy} onClick={() => act(ctx.api.skip(q.id))}>
            Skip
          </button>
          <button
            className="link small"
            type="button"
            disabled={busy}
            title="Skip it, and stop asking about the same thing or from the same place"
            onClick={() => act(ctx.api.skip(q.id, false, true))}
          >
            Not for me
          </button>
          {src && (
            <button className="link small" type="button" disabled={busy} onClick={() => act(ctx.api.skipSource(q.id))}>
              Skip all from {from}
            </button>
          )}
          {q.topic && (
            <button className="link small" type="button" disabled={busy} onClick={() => act(ctx.api.skip(q.id, true))}>
              Stop asking about {q.topic}
            </button>
          )}
        </TalkBox>
      ) : (
        <>
          {q.answer && <p className="muted">{q.answer}</p>}
          {q.reason_text && <p className="faint small">{q.reason_text}</p>}
          <div className="row">
            <button
              className="link small"
              disabled={busy}
              title={q.status === "answered" ? "Take this answer back and answer again" : "Ask this question again"}
              onClick={() => {
                setBusy(true);
                ctx.api
                  .answerAgain(q.id)
                  .then(onReopened)
                  .catch(onError)
                  .finally(() => setBusy(false));
              }}
            >
              <Icon name="redo" /> {q.status === "answered" ? "Answer again" : "Ask me again"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function Face({ q, ctx }: { q: Question; ctx: Ctx }) {
  const [face, setFace] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    ctx.api
      .questionFace(q.id)
      .then((r) => live && setFace(r.face))
      .catch(() => live && setFace(null));
    return () => {
      live = false;
    };
  }, [ctx.api, q.id]);
  if (!face) return null;
  return (
    <div className="q-photo">
      <img className="q-face" src={face} alt={q.photo?.name ? `${q.photo.name}'s face in your photos` : "A face in your photos"} />
    </div>
  );
}

function WhoAnswer({ q, ctx, busy, act }: { q: Question; ctx: Ctx; busy: boolean; act: (p: Promise<unknown>) => void }) {
  const named = q.photo?.kind === "person";
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [people, setPeople] = useState<Entry[]>([]);
  useEffect(() => {
    ctx.api
      .entries({ kind: "person" })
      .then(setPeople)
      .catch(() => setPeople([]));
  }, [ctx.api]);
  const listId = `people-${q.id}`;
  const match = people.find((p) => p.title.trim().toLowerCase() === name.trim().toLowerCase());
  const ready = named ? !!(note.trim() || match) : !!name.trim();
  const save = () =>
    act(
      ctx.api.answerWho(q.id, {
        name: match ? "" : name.trim(),
        entry_id: match?.id,
        note: note.trim(),
      }),
    );
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (ready && !busy) save();
      }}
    >
      <label className="field">
        <span className="label">{named ? "Already in Brain as (optional)" : "Their name"}</span>
        <input
          list={listId}
          value={name}
          placeholder={named ? q.photo?.name : "Name, or someone you already told Brain about"}
          onChange={(e) => setName(e.target.value)}
          autoFocus={!named}
        />
        <datalist id={listId}>
          {people.map((p) => (
            <option key={p.id} value={p.title} />
          ))}
        </datalist>
        {match && <span className="faint small">Links them to {match.title} in your brain.</span>}
      </label>
      <label className="field">
        <span className="label">Who are they to you?{named ? "" : " (optional)"}</span>
        <textarea rows={2} value={note} placeholder="A friend from climbing, my cousin, a colleague at Acme…" onChange={(e) => setNote(e.target.value)} />
      </label>
      <p className="faint small">
        Saved privately to your brain. Once they're in Directory, their contact is linked to this face, so your photos of them show there.
      </p>
      <div className="row">
        <button type="submit" disabled={busy || !ready}>
          Save
        </button>
        <button className="secondary" type="button" disabled={busy} onClick={() => act(ctx.api.answerWho(q.id, { not_known: true }))}>
          Not someone I know
        </button>
        <button className="link small" type="button" disabled={busy} onClick={() => act(ctx.api.skip(q.id))}>
          Skip
        </button>
        <button
          className="link small"
          type="button"
          disabled={busy}
          title="Skip it, and stop asking about people in your photos"
          onClick={() => act(ctx.api.skipSource(q.id))}
        >
          Stop asking about my photos
        </button>
      </div>
    </form>
  );
}
