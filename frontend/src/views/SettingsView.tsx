import { useEffect, useState } from "react";
import { when, type AppSettings, type MySettings } from "../api";
import type { Ctx } from "../App";
import { SuiteThemeNote, useSuiteTheme } from "@amy-workspaice/suite/theme";

export function SettingsView({ ctx, onSignOut }: { ctx: Ctx; onSignOut: () => void }) {
  const { api, system, onError, touch } = ctx;
  const [mine, setMine] = useState<MySettings | null>(null);
  const [app, setApp] = useState<AppSettings | null>(null);
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState(false);
  const suite = useSuiteTheme();

  useEffect(() => {
    api.mySettings().then(setMine).catch(onError);
    if (system?.admin)
      api
        .settings()
        .then((s) => {
          setApp(s);
          setModel(s.ai_model);
        })
        .catch(onError);
  }, [api, system?.admin, onError]);

  const save = (patch: Partial<MySettings>) => api.saveMySettings(patch).then(setMine).catch(onError);

  return (
    <div className="page">
      <h1>Settings</h1>
      <section className="card">
        <h2>Your brain</h2>
        {mine && (
          <>
            <label className="setting">
              <input type="checkbox" checked={mine.auto_analyze} onChange={(e) => void save({ auto_analyze: e.target.checked })} />
              <span>
                <strong>Learn from my work</strong>
                <span className="muted small">
                  Amy reads documents, sheets, slides and notes you change and remembers people, projects and facts. Off: she only saves what you
                  ask her to.
                </span>
              </span>
            </label>
            <label className="setting">
              <input type="checkbox" checked={mine.ask_first} onChange={(e) => void save({ ask_first: e.target.checked })} />
              <span>
                <strong>Ask before adding</strong>
                <span className="muted small">What Amy learns waits on the Everything page until you keep it.</span>
              </span>
            </label>
            <label className="setting">
              <input
                type="checkbox"
                checked={mine.ask_photos ?? true}
                disabled={mine.photos?.state === "no_directory"}
                onChange={(e) => void save({ ask_photos: e.target.checked })}
              />
              <span>
                <strong>Ask about people in my photos</strong>
                <span className="muted small">{photosNote(mine)}</span>
              </span>
            </label>
          </>
        )}
        <p className="muted small">
          Everything is private unless you make it public. Private entries are only for you, and for Amy when she's helping you.
        </p>
        <div className="row">
          <button className="secondary" onClick={() => api.downloadMine().catch(onError)}>
            Download my brain
          </button>
          <span className="muted small">
            Your entries, relationships, sources, questions and activity, as JSON. If your account is deleted, your brain is deleted with it.
          </span>
        </div>
      </section>
      {system?.admin && app && (
        <section className="card">
          <h2>For everyone</h2>
          <p className="muted small">
            AI: {system.ai ? "connected" : "not connected (install the AI Platform)"} · Reading from:{" "}
            {app.sources.length ? app.sources.join(", ") : "no apps yet"}
          </p>
          <label className="field">
            <span className="label">Model for reading documents</span>
            <input placeholder="Default chat model" value={model} onChange={(e) => setModel(e.target.value)} onBlur={() => void api.saveSettings({ ai_model: model }).then(setApp).catch(onError)} />
          </label>
          <p className="muted small">
            Last read {app.analysis.last_run ? when(app.analysis.last_run) : "never"}
            {app.analysis.last_run ? ` · ${app.analysis.read} files, ${app.analysis.added} new entries` : ""}
            {app.analysis.error && <span className="error"> · {app.analysis.error}</span>}
          </p>
          <button
            className="secondary"
            disabled={busy || app.analysis.running}
            onClick={() => {
              setBusy(true);
              api
                .analyzeNow()
                .then((analysis) => {
                  setApp({ ...app, analysis });
                  touch();
                })
                .catch(onError)
                .finally(() => setBusy(false));
            }}
          >
            {busy || app.analysis.running ? "Reading…" : "Read new work now"}
          </button>
        </section>
      )}
      {suite && <SuiteThemeNote suite={suite} />}
      {!system?.me && (
        <button className="link" onClick={onSignOut}>
          Forget this key on this device
        </button>
      )}
    </div>
  );
}

function photosNote(mine: MySettings): string {
  const state = mine.photos?.state;
  if (state === "no_directory") return "Would ask about people in your photos with Immich linked in Directory.";
  if (state === "not_connected")
    return "Would ask about people in your photos once you connect your Immich in Directory (Settings → Immich).";
  if (state === "error") return "Brain couldn't read your Immich photos last time; it tries again every few hours.";
  return "Every few hours Brain looks at the people and albums in your Immich and asks about a few it doesn't know yet. Your photos stay yours: questions and faces are only in your own brain.";
}
