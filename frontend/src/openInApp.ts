import { hubOrigin } from "@amy-workspaice/suite/theme";

const APP_NAMES: Record<string, string> = { docs: "Docs", sheets: "Sheets", slides: "Slides", tasks: "Tasks", directory: "Directory" };

export const appName = (app: string) => APP_NAMES[app] ?? app;

let home: Promise<string | null> | null = null;

/** Home's address, from the hub's public home-address (null when there's no hub or Home). */
function homeBase(): Promise<string | null> {
  if (!home) {
    const hub = hubOrigin();
    home = hub
      ? fetch(`${hub}/api/auth/home-address`)
          .then((r) => (r.ok ? r.json() : null))
          .then((h: { port: number; https_port: number | null } | null) => {
            if (!h) return null;
            const secure = location.protocol === "https:" && h.https_port;
            return `${secure ? "https" : "http"}://${location.hostname}:${secure ? h.https_port : h.port}`;
          })
          .catch(() => null)
      : Promise.resolve(null);
  }
  return home;
}

/**
 * Open a file in its app, signed in as you: through Home's /open/<app>?path=, which asks the hub
 * for a sign-in link. Opens the tab first (a tab opened after an await is blocked as a popup).
 * Returns false when Home can't be found (Brain wasn't opened from the hub or Home).
 */
export async function openInApp(app: string, path: string): Promise<boolean> {
  const tab = window.open("about:blank", "_blank");
  const base = await homeBase();
  if (!base) {
    tab?.close();
    return false;
  }
  const url = `${base}/open/${encodeURIComponent(app)}?path=${encodeURIComponent(path || "/")}`;
  if (tab) tab.location.href = url;
  else window.location.href = url;
  return true;
}
