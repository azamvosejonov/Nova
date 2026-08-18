/** First contact.
 *
 * A judge, a stranger, or the person who built this all arrive at the same
 * screen, and it has to answer one question before anything else: what is this
 * for? Then it offers exactly two doors —
 *
 *   Explore NOVA   → a realistic synthetic inbox, one click, no account.
 *   Connect Google → your own Gmail and Calendar, read-only.
 *
 * The promise and the exact permissions are stated *before* the consent screen,
 * because that is the order in which trust actually has to be earned. Nothing
 * is written to the account on the Google path until Google says yes: someone
 * who backs out returns here with nothing changed.
 */

import { useState } from "react";
import { ArrowRight, Check, Lock, Sparkles } from "lucide-react";

import { api } from "../api";
import type { GoogleScope } from "../api";
import { LANGUAGES, useI18n } from "../i18n";
import type { Lang } from "../i18n";
import { Button, Card, Mark } from "./ui";
import { OAuthNotice } from "./OAuthNotice";
import type { OAuthResult } from "./OAuthNotice";

const NATIVE: Record<string, string> = {
  en: "English",
  uz: "O‘zbekcha",
  ru: "Русский",
  tr: "Türkçe",
};

type Step = "landing" | "consent";

export function Onboarding({
  onDone,
  notice,
  onDismissNotice,
}: {
  onDone: () => void;
  notice?: OAuthResult | null;
  onDismissNotice?: () => void;
}) {
  const { t, lang, setLang } = useI18n();
  const [step, setStep] = useState<Step>("landing");
  const [busy, setBusy] = useState<"demo" | "google" | null>(null);
  const [scopes, setScopes] = useState<GoogleScope[] | null>(null);
  const [authUrl, setAuthUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  /** Explore: seed the sample world and go straight in. One click, on purpose. */
  const explore = async () => {
    setBusy("demo");
    try {
      await api.updateSettings({ language: lang, onboarded: true });
      await api.seedDemo();
      onDone();
    } catch (e) {
      setError((e as { kind?: string }).kind ?? "error");
    } finally {
      setBusy(null);
    }
  };

  /** Google: fetch the real scope list from the server and show it first.
   *  The list is never hard-coded here — it is what the server will actually
   *  ask for, so the screen cannot drift out of step with the consent page. */
  const beginGoogle = async () => {
    setBusy("google");
    setError(null);
    try {
      await api.updateSettings({ language: lang });
      const result = await api.connectGoogle();
      setScopes(result.scopes);
      setAuthUrl(result.authorization_url);
      setStep("consent");
    } catch (e) {
      setError((e as { kind?: string }).kind ?? "error");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="onb">
      <div className="onb-inner">
        {notice && (
          <div style={{ marginBottom: "var(--s5)" }}>
            <OAuthNotice result={notice} onDismiss={onDismissNotice} />
          </div>
        )}

        {step === "landing" ? (
          <div className="onb-step">
            <div className="landing-hero">
              <span className="landing-mark">
                <Mark size={30} />
              </span>
              <h1 className="landing-word">NOVA</h1>
              <p className="landing-tagline">{t("landing.tagline")}</p>
              <p className="landing-promise">{t("landing.promise")}</p>
            </div>

            <div className="lang-pills" role="group" aria-label={t("landing.language")}>
              {LANGUAGES.map((code) => (
                <button
                  key={code}
                  className="lang-pill"
                  aria-pressed={lang === code}
                  onClick={() => setLang(code as Lang)}
                >
                  {NATIVE[code]}
                </button>
              ))}
            </div>

            <div className="stack stack-3" style={{ marginTop: "var(--s6)" }}>
              <div className="landing-choice">
                <Button
                  variant="primary"
                  size="lg"
                  block
                  onClick={explore}
                  loading={busy === "demo"}
                  icon={<Sparkles size={16} />}
                >
                  {busy === "demo" ? t("landing.starting") : t("landing.explore")}
                </Button>
                <p className="choice-note">{t("landing.exploreNote")}</p>
              </div>

              <div className="landing-choice">
                <Button
                  size="lg"
                  block
                  onClick={beginGoogle}
                  loading={busy === "google"}
                  icon={<GoogleGlyph />}
                >
                  {t("landing.connect")}
                </Button>
                <p className="choice-note">{t("landing.connectNote")}</p>
              </div>
            </div>

            {error && (
              <p className="choice-note" style={{ marginTop: "var(--s4)", color: "var(--warn)" }}>
                {error === "not_configured"
                  ? t("integrations.notConfiguredBody")
                  : t("states.errorBody")}
              </p>
            )}
          </div>
        ) : (
          <div className="onb-step">
            <h1 className="title">{t("oauth.requesting")}</h1>
            <p className="body" style={{ marginTop: "var(--s2)" }}>
              {t("oauth.requestingNote")}
            </p>

            <Card level="elevated" style={{ marginTop: "var(--s5)" }}>
              <ul className="scope-list">
                {(scopes ?? []).map((scope) => (
                  <li className="scope-row" key={scope.scope}>
                    <Lock size={13} />
                    <div>
                      <span className="lead">{scope.label ?? scope.scope}</span>
                      {scope.detail && <p className="setting-desc">{scope.detail}</p>}
                    </div>
                  </li>
                ))}
              </ul>
            </Card>

            <div style={{ marginTop: "var(--s5)" }}>
              <p className="eyebrow" style={{ marginBottom: "var(--s3)" }}>
                {t("onboarding.promiseTitle")}
              </p>
              <div className="stack stack-3">
                {["promise1", "promise2", "promise3"].map((key) => (
                  <p className="promise" key={key}>
                    <Check size={15} />
                    <span className="sm dim">{t(`onboarding.${key}`)}</span>
                  </p>
                ))}
              </div>
            </div>

            <Button
              variant="primary"
              size="lg"
              block
              style={{ marginTop: "var(--s6)" }}
              onClick={() => {
                if (authUrl) window.location.href = authUrl;
              }}
            >
              {t("landing.connect")}
              <ArrowRight size={16} />
            </Button>
            <Button
              variant="ghost"
              block
              style={{ marginTop: "var(--s2)" }}
              onClick={() => setStep("landing")}
            >
              {t("onboarding.back")}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

/** Google's mark, drawn rather than fetched: the page loads no third-party asset. */
export function GoogleGlyph({ size = 15 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#4285F4" d="M45 24c0-1.6-.1-2.7-.4-4H24v8h12c-.2 2-1.6 5-4.5 7l6.9 5.3C42.5 36.5 45 30.8 45 24z" />
      <path fill="#34A853" d="M24 46c6 0 11-2 14.6-5.4l-6.9-5.3c-1.9 1.3-4.4 2.2-7.7 2.2-5.9 0-10.9-3.9-12.7-9.2l-7.1 5.5C7.7 41.1 15.2 46 24 46z" />
      <path fill="#FBBC05" d="M11.3 28.3A13.3 13.3 0 0 1 10.6 24c0-1.5.3-3 .7-4.3l-7.1-5.5A22 22 0 0 0 2 24c0 3.5.8 6.9 2.2 9.8z" />
      <path fill="#EA4335" d="M24 9.6c3.3 0 6.2 1.1 8.5 3.4l6.3-6.3C35 3.1 30 1 24 1 15.2 1 7.7 5.9 4.2 14.2l7.1 5.5C13.1 13.5 18.1 9.6 24 9.6z" />
    </svg>
  );
}
