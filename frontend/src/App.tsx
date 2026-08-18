/** NOVA — application root.
 *
 * Holds the route, the theme, and the one piece of state the whole shell needs:
 * how many things currently want the user. Everything else lives in its screen.
 */

import { useCallback, useEffect, useState } from "react";

import { api } from "./api";
import type { HomeData, PlanView } from "./api";
import { useI18n } from "./i18n";
import type { Lang } from "./i18n";
import { Ask } from "./components/Ask";
import { Attention } from "./components/Attention";
import { DetailDrawer } from "./components/Detail";
import { Home } from "./components/Home";
import { Integrations } from "./components/Integrations";
import { Memory } from "./components/Memory";
import { OAuthNotice } from "./components/OAuthNotice";
import type { OAuthResult } from "./components/OAuthNotice";
import { Onboarding } from "./components/Onboarding";
import { PlanBlock } from "./components/Plan";
import { Plans } from "./components/Plans";
import { Settings } from "./components/Settings";
import type { Theme } from "./components/Settings";
import { Shell } from "./components/Shell";
import type { Route } from "./components/Shell";
import { Timeline } from "./components/Timeline";
import { Drawer, ErrorState, LoadingPage } from "./components/ui";

const THEME_KEY = "nova.theme";

function applyTheme(theme: Theme) {
  const root = document.documentElement;
  if (theme === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", theme);
}

export function App() {
  const { lang, setLang } = useI18n();
  const [route, setRoute] = useState<Route>("home");
  const [home, setHome] = useState<HomeData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [needsOnboarding, setNeedsOnboarding] = useState<boolean | null>(null);
  const [openItem, setOpenItem] = useState<string | null>(null);
  const [openPlan, setOpenPlan] = useState<PlanView | null>(null);
  // The one-time outcome of a trip to Google, read out of the URL on first load.
  const [oauth, setOauth] = useState<OAuthResult | null>(() => {
    const params = new URLSearchParams(window.location.search);
    const status = params.get("connected");
    return status ? { status, reason: params.get("reason") } : null;
  });
  // Dark is NOVA's primary experience, not a preference to be inferred.
  // "system" and "light" remain available in Settings.
  const [theme, setTheme] = useState<Theme>(
    () => (localStorage.getItem(THEME_KEY) as Theme) || "dark",
  );

  // A result belongs on the screen, not in the address bar: leaving it there
  // would replay the message on every reload and would let it be shared.
  useEffect(() => {
    if (oauth) window.history.replaceState({}, "", window.location.pathname);
    // Mount only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    applyTheme(theme);
    localStorage.setItem(THEME_KEY, theme);
  }, [theme]);

  const loadHome = useCallback(() => {
    setError(null);
    api.home().then(setHome).catch((e) => setError(e.kind ?? "error"));
  }, []);

  // First-load reconciliation: adopt the stored language (the user's explicit
  // choice beats this browser's default) and tell the server which clock the
  // user actually reads, since NOVA plans in local wall-clock time.
  useEffect(() => {
    api
      .settings()
      .then((s) => {
        setNeedsOnboarding(!s.onboarded);
        if (s.onboarded && s.language && s.language !== lang) setLang(s.language as Lang);

        const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
        if (browserZone && browserZone !== s.timezone) {
          void api.updateSettings({ timezone: browserZone }).catch(() => undefined);
        }
      })
      .catch(() => setNeedsOnboarding(false));
    // Mount only — this reconciles once, it is not a subscription.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (needsOnboarding === false) loadHome();
  }, [needsOnboarding, loadHome, lang]);

  // Keep the page title honest about whether anything wants the user.
  const attentionCount = home?.needs_attention.length ?? 0;
  useEffect(() => {
    document.title = attentionCount > 0 ? `NOVA · ${attentionCount}` : "NOVA";
  }, [attentionCount]);

  if (needsOnboarding === null) {
    return (
      <div className="page">
        <LoadingPage />
      </div>
    );
  }

  if (needsOnboarding) {
    return (
      <Onboarding
        notice={oauth}
        onDismissNotice={() => setOauth(null)}
        onDone={() => {
          setNeedsOnboarding(false);
          loadHome();
        }}
      />
    );
  }

  return (
    <>
      <Shell route={route} onNavigate={setRoute} attentionCount={attentionCount}>
        {route === "home" && (
          <>
            {/* `connected` arrives in a URL, and a URL can be typed. A success
                message is only shown once the server's own state agrees. */}
            {oauth && (oauth.status !== "google" || home?.data_mode === "live") && (
              <div className="page" style={{ paddingBottom: 0 }}>
                <OAuthNotice result={oauth} onDismiss={() => setOauth(null)} />
              </div>
            )}
            {error && (
              <div className="page">
                <ErrorState kind={error} onRetry={loadHome} />
              </div>
            )}
            {!home && !error && (
              <div className="page">
                <LoadingPage />
              </div>
            )}
            {home && (
              <Home
                data={home}
                onOpenItem={setOpenItem}
                onOpenPlan={setOpenPlan}
                onNavigate={setRoute}
              />
            )}
          </>
        )}

        {route === "attention" && <Attention onOpenItem={setOpenItem} />}
        {route === "plans" && <Plans />}
        {route === "timeline" && <Timeline onOpenItem={setOpenItem} />}
        {route === "memory" && <Memory />}
        {route === "ask" && <Ask />}
        {route === "integrations" && <Integrations onChanged={loadHome} />}
        {route === "settings" && (
          <Settings
            theme={theme}
            onThemeChange={setTheme}
            onReseed={() => {
              loadHome();
              setRoute("home");
            }}
          />
        )}
      </Shell>

      {openItem && (
        <DetailDrawer itemId={openItem} onClose={() => setOpenItem(null)} onChanged={loadHome} />
      )}

      {openPlan && (
        <Drawer label={openPlan.title} onClose={() => setOpenPlan(null)}>
          <PlanBlock
            plan={openPlan}
            onDecided={() => {
              setOpenPlan(null);
              loadHome();
            }}
          />
        </Drawer>
      )}
    </>
  );
}
