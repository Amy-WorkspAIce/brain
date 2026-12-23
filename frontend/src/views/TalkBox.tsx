import { useEffect, useRef, useState } from "react";
import type { Talk } from "../api";
import type { Ctx } from "../App";
import { Icon } from "@amy-workspaice/suite/icons";

/** A short talk with Amy about a question or an entry: she asks back, or proposes what to save. */
export function TalkBox({
  ctx,
  kind,
  refId,
  placeholder,
  start,
  onSaved,
  children,
}: {
  ctx: Ctx;
  kind: Talk["kind"];
  refId: string;
  placeholder: string;
  start?: Talk | null;
  onSaved: () => void;
  children?: React.ReactNode;
}) {
  const { api, onError } = ctx;
  const [talk, setTalk] = useState<Talk | null>(start ?? null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (start) return;
    api.currentTalk(kind, refId).then(setTalk).catch(onError);
  }, [api, kind, refId]);

  const run = (p: Promise<Talk>, after?: (t: Talk) => void) => {
    setBusy(true);
    p.then((t) => {
      setTalk(t);
      after?.(t);
    })
      .catch(onError)
      .finally(() => setBusy(false));
  };

  const send = () => {
    const said = text.trim();
    if (!said || busy) return;
    setText("");
    run(api.talk(kind, refId, said), (t) => {
      if (t.status === "done") onSaved();
      else input.current?.focus();
    });
  };

  const shown = talk && talk.status === "open" ? talk.messages : [];
  return (
    <div className="talk">
      {shown.length > 0 && (
        <ol className="talk-messages" aria-live="polite">
          {shown.map((m, i) => (
            <li key={i} className={`talk-msg ${m.role}${m.earlier ? " earlier" : ""}`}>
              <span className="faint small">{m.earlier ? "Your earlier answer" : m.role === "amy" ? "Amy" : "You"}</span>
              <p>{m.text}</p>
            </li>
          ))}
        </ol>
      )}
      {talk?.status === "open" && talk.proposal && (
        <div className="talk-proposal">
          <p className="label">Amy will save</p>
          <ul>
            {talk.proposal.lines.map((l, i) => (
              <li key={i}>{l}</li>
            ))}
          </ul>
          <div className="row">
            <button className="primary" disabled={busy} onClick={() => run(api.saveTalk(talk.id), () => onSaved())}>
              <Icon name="check" /> Save
            </button>
            <span className="faint small">Not quite? Say what to change below.</span>
          </div>
        </div>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <textarea
          ref={input}
          rows={2}
          placeholder={talk?.status === "open" && talk.messages.length ? "Reply to Amy" : placeholder}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
        />
        <div className="row">
          <button className={talk?.proposal ? "secondary" : "primary"} type="submit" disabled={busy || !text.trim()}>
            {busy ? "Amy is thinking…" : "Send"}
          </button>
          {talk?.status === "open" && talk.messages.length > 0 && (
            <button className="link small" type="button" disabled={busy} onClick={() => run(api.dropTalk(talk.id), () => setTalk(null))}>
              Start over
            </button>
          )}
          {children}
        </div>
      </form>
    </div>
  );
}
