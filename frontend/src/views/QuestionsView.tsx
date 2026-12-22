import { useEffect, useState } from "react";
import { when, type Question } from "../api";
import type { Ctx } from "../App";
import { Icon } from "@amy-workspaice/suite/icons";

export function QuestionsView({ ctx }: { ctx: Ctx }) {
  const { api, onError, open, changed, touch } = ctx;
  const [status, setStatus] = useState<"open" | "answered" | "skipped">("open");
  const [questions, setQuestions] = useState<Question[] | null>(null);
  const [muted, setMuted] = useState<string[]>([]);

  useEffect(() => {
    api
      .questions(status)
      .then((r) => {
        setQuestions(r.questions);
        setMuted(r.muted);
      })
      .catch(onError);
  }, [api, status, changed, onError]);

  return (
    <div className="page">
      <h1>Questions</h1>
      <p className="muted">
        Things Amy noticed she doesn't know. Answer what you like; skip the rest, or tell her to stop asking about a topic. Answers are saved
        privately to your brain.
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
        <QuestionCard key={q.id} q={q} ctx={ctx} onOpen={open} onDone={touch} onError={onError} />
      ))}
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
}: {
  q: Question;
  ctx: Ctx;
  onOpen: (id: string) => void;
  onDone: () => void;
  onError: (e: unknown) => void;
}) {
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const act = (p: Promise<unknown>) => {
    setBusy(true);
    p.then(onDone)
      .catch(onError)
      .finally(() => setBusy(false));
  };
  return (
    <div className="card question">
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
      </p>
      {q.status === "open" ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (answer.trim()) act(ctx.api.answer(q.id, answer.trim()));
          }}
        >
          <textarea rows={2} placeholder="Your answer" value={answer} onChange={(e) => setAnswer(e.target.value)} />
          <div className="row">
            <button className="primary" type="submit" disabled={busy || !answer.trim()}>
              Answer
            </button>
            <button className="secondary" type="button" disabled={busy} onClick={() => act(ctx.api.skip(q.id))}>
              Skip
            </button>
            {q.topic && (
              <button className="link small" type="button" disabled={busy} onClick={() => act(ctx.api.skip(q.id, true))}>
                Stop asking about {q.topic}
              </button>
            )}
          </div>
        </form>
      ) : (
        q.answer && <p className="muted">{q.answer}</p>
      )}
    </div>
  );
}
