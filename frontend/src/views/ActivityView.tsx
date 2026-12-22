import { useEffect, useState } from "react";
import { when, type Activity } from "../api";
import type { Ctx } from "../App";
import { Icon } from "@amy-workspaice/suite/icons";

export function ActivityView({ ctx }: { ctx: Ctx }) {
  const { api, onError, open, changed, touch } = ctx;
  const [items, setItems] = useState<Activity[] | null>(null);

  useEffect(() => {
    api.activity().then(setItems).catch(onError);
  }, [api, changed, onError]);

  return (
    <div className="page">
      <h1>Activity</h1>
      <p className="muted">Everything added, changed or forgotten in your brain, by you or Amy. Undo anything that's wrong.</p>
      {items?.length === 0 && <p className="muted">Nothing yet.</p>}
      <ul className="activity">
        {items?.map((a) => (
          <li key={a.id} className={a.undone ? "undone" : ""}>
            <span className={`who ${a.by === "amy" ? "amy" : ""}`}>{a.by}</span>
            <span className="what">
              {a.item_type === "entry" ? "" : `${a.action} `}
              {a.item_type === "entry" && !["forgot", "rejected"].includes(a.action) ? (
                <button className="link" onClick={() => open(a.item_id)}>
                  {a.summary}
                </button>
              ) : (
                a.summary
              )}
              {a.shared && <span className="tag">shared</span>}
            </span>
            <span className="faint small">{when(a.at)}</span>
            {["undid", "synced"].includes(a.action) ? null : !a.undone ? (
              <button
                className="link small"
                onClick={() =>
                  api
                    .undo(a.id)
                    .then(touch)
                    .catch(onError)
                }
              >
                <Icon name="undo" size={14} /> Undo
              </button>
            ) : (
              <span className="faint small">undone</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
