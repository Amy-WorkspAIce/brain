import { useCallback, useEffect, useMemo, useState } from "react";
import { Api, AuthError, getApiKey, setApiKey, type SystemInfo } from "./api";
import { useSuiteTheme } from "@amy-workspaice/suite/theme";
import { Icon, type IconName } from "@amy-workspaice/suite/icons";
import { GraphView } from "./views/GraphView";
import { ListView } from "./views/ListView";
import { QuestionsView } from "./views/QuestionsView";
import { ActivityView } from "./views/ActivityView";
import { SettingsView } from "./views/SettingsView";
import { EntryDrawer } from "./views/EntryDrawer";

export type View = "graph" | "list" | "questions" | "activity" | "settings";
const VIEWS: View[] = ["graph", "list", "questions", "activity", "settings"];

function parse(path: string): { view: View; entry: string | null } {
  const [, first = "", second = ""] = path.split("/");
  if (first === "e" && second) return { view: "list", entry: second };
  return { view: (VIEWS as string[]).includes(first) ? (first as View) : "graph", entry: null };
}

export type Ctx = {
  api: Api;
  system: SystemInfo | null;
  onError: (e: unknown) => void;
  open: (id: string) => void;
  changed: number;
  touch: () => void;
};

export function App({ signInError = "" }: { signInError?: string }) {
  const [key, setKey] = useState(getApiKey);
  const api = useMemo(() => new Api(key), [key]);
  const [{ view, entry: firstEntry }] = useState(() => parse(location.pathname));
  const [current, setCurrent] = useState<View>(view);
  const [entry, setEntry] = useState<string | null>(firstEntry);
  const [error, setError] = useState(signInError);
  const [system, setSystem] = useState<SystemInfo | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [changed, setChanged] = useState(0);

  const logout = useCallback(() => {
    setApiKey("");
    setKey("");
  }, []);

  const onError = useCallback(
    (e: unknown) => {
      if (e instanceof AuthError) logout();
      setError(e instanceof Error ? e.message : String(e));
    },
    [logout],
  );

  const touch = useCallback(() => setChanged((n) => n + 1), []);

  useEffect(() => {
    if (!key) return;
    api.system().then(setSystem).catch(onError);
  }, [api, key, onError, changed]);

  useEffect(() => {
    const onPop = () => {
      const r = parse(location.pathname);
      setCurrent(r.view);
      setEntry(r.entry);
    };
    addEventListener("popstate", onPop);
    return () => removeEventListener("popstate", onPop);
  }, []);

  const go = (v: View) => {
    history.pushState(null, "", v === "graph" ? "/" : `/${v}`);
    setCurrent(v);
    setEntry(null);
    setMenuOpen(false);
    setError("");
  };

  const open = useCallback((id: string) => {
    history.pushState(null, "", `/e/${id}`);
    setEntry(id);
  }, []);

  const close = () => {
    history.pushState(null, "", current === "graph" ? "/" : `/${current}`);
    setEntry(null);
  };

  if (!key) {
    return (
      <KeyPrompt
        error={error}
        onSubmit={(k) => {
          setError("");
          setApiKey(k);
          setKey(k);
        }}
      />
    );
  }

  const ctx: Ctx = { api, system, onError, open, changed, touch };
  const waiting = system?.counts.questions ?? 0;
  const nav = (v: View, icon: IconName, label: string, badge = 0) => (
    <button className={current === v ? "active" : ""} onClick={() => go(v)}>
      <Icon name={icon} /> {label}
      {badge > 0 && <span className="badge">{badge}</span>}
    </button>
  );

  return (
    <div className="shell">
      <aside className={`sidebar ${menuOpen ? "open" : ""}`}>
        <div className="brand">
          <Logo />
          {system && <span className="version">v{system.version}</span>}
        </div>
        <p className="readout product">Brain</p>
        <nav>
          {nav("graph", "orbit", "Map")}
          {nav("list", "listBullet", "Everything")}
          {nav("questions", "mic", "Questions", waiting)}
          {nav("activity", "history", "Activity")}
          {nav("settings", "settings", "Settings")}
        </nav>
        {system?.me && (
          <div className="signed-in">
            <span className="small muted">
              <Icon name="user" /> {system.me.username}
            </span>
            <button
              className="link small"
              onClick={() => {
                void api.signOut().then(logout);
              }}
            >
              Sign out
            </button>
          </div>
        )}
      </aside>
      {menuOpen && <div className="scrim" onClick={() => setMenuOpen(false)} />}
      <div className="main">
        <button className="menu-toggle" aria-label="Menu" onClick={() => setMenuOpen((o) => !o)}>
          <Icon name="menu" size={20} />
        </button>
        {error && (
          <p className="error banner" onClick={() => setError("")}>
            {error}
          </p>
        )}
        {current === "graph" && <GraphView ctx={ctx} selected={entry} />}
        {current === "list" && <ListView ctx={ctx} />}
        {current === "questions" && <QuestionsView ctx={ctx} />}
        {current === "activity" && <ActivityView ctx={ctx} />}
        {current === "settings" && <SettingsView ctx={ctx} onSignOut={logout} />}
      </div>
      {entry && <EntryDrawer key={entry} ctx={ctx} id={entry} onClose={close} />}
    </div>
  );
}

function KeyPrompt({ error, onSubmit }: { error: string; onSubmit: (key: string) => void }) {
  const [value, setValue] = useState("");
  return (
    <form
      className="key-prompt"
      onSubmit={(e) => {
        e.preventDefault();
        if (value.trim()) onSubmit(value.trim());
      }}
    >
      <div className="brand big">
        <Logo />
        <p className="readout product">Brain</p>
      </div>
      <p className="muted">
        Installed from the hub? Use its <strong>Open</strong> button and you're signed in automatically. Otherwise enter Brain's API key:
        it's printed in the container logs on first start and saved to <code>/data/secrets/api_key</code>.
      </p>
      <input type="password" autoFocus placeholder="amy-..." value={value} onChange={(e) => setValue(e.target.value)} />
      <button type="submit" className="primary">
        Continue
      </button>
      {error && <p className="error">{error}</p>}
    </form>
  );
}

function Logo() {
  const suite = useSuiteTheme();
  if (suite?.brand.logo || suite?.brand.name) {
    return (
      <span className="brand-custom">
        {suite.brand.logo && <img className="brand-logo custom" src={suite.brand.logo} alt={suite.brand.name ?? "Logo"} />}
        {suite.brand.name && !suite.brand.logo && <span className="brand-name">{suite.brand.name}</span>}
      </span>
    );
  }
  return (
    <>
      <img className="brand-logo on-dark" src="/brand/amy-workspaice-lockup.svg" alt="Amy-WorkspAIce" />
      <img className="brand-logo on-light" src="/brand/amy-workspaice-lockup-light.svg" alt="Amy-WorkspAIce" />
    </>
  );
}
