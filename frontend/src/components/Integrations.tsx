/** Integrations.
 *
 * A connection screen has one job beyond connecting: making the arrangement
 * legible. It states which world NOVA is reading right now, what it can see,
 * what it can do, and — the part usually left out — what it will never do
 * without asking.
 *
 * Google is one grant covering Gmail and Calendar, so it is presented as one
 * connection with two capabilities, not as two accounts. Disconnecting is a
 * single act for the same reason: it revokes at Google, destroys the stored
 * token, and returns NOVA to demo data rather than to an empty screen.
 */

import { useEffect, useState } from "react";
import { Calendar, Check, Lock, Mail, Shield, Sparkles, X } from "lucide-react";

import { api } from "../api";
import type { GoogleScope, IntegrationRow } from "../api";
import { useI18n } from "../i18n";
import { GoogleGlyph } from "./Onboarding";
import { Banner, Button, Card, Chip, ErrorState, LoadingCards, Modal, SectionHead } from "./ui";

export function Integrations({ onChanged }: { onChanged: () => void }) {
  const { t, fmt } = useI18n();
  const [rows, setRows] = useState<IntegrationRow[] | null>(null);
  const [mode, setMode] = useState<"demo" | "live">("demo");
  const [oauthReady, setOauthReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [scopes, setScopes] = useState<GoogleScope[] | null>(null);
  const [authUrl, setAuthUrl] = useState<string | null>(null);
  const [confirmingDisconnect, setConfirmingDisconnect] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const load = () => {
    setError(null);
    api
      .integrations()
      .then((d) => {
        setRows(d.integrations);
        setOauthReady(d.oauth_configured);
        setMode(d.data_mode === "live" ? "live" : "demo");
      })
      .catch((e) => setError(e.kind ?? "error"));
  };

  useEffect(load, []);

  if (error) {
    return (
      <div className="page">
        <ErrorState kind={error} onRetry={load} />
      </div>
    );
  }

  /** Ask the server for the URL and the exact scope list, and show the list
   *  before leaving. Nobody should meet Google's consent screen cold. */
  const beginConnect = async () => {
    setBusy("connect");
    setError(null);
    try {
      const result = await api.connectGoogle();
      setScopes(result.scopes);
      setAuthUrl(result.authorization_url);
    } catch (e) {
      setError((e as { kind?: string }).kind ?? "error");
    } finally {
      setBusy(null);
    }
  };

  const closeScopes = () => {
    setScopes(null);
    setAuthUrl(null);
  };

  const disconnect = async () => {
    setBusy("disconnect");
    try {
      const result = await api.disconnectGoogle();
      setConfirmingDisconnect(false);
      setNote(
        `${t("integrations.disconnectedDone")} ${
          result.revoked_at_google
            ? t("integrations.revokedAtGoogle")
            : t("integrations.revokeFailed")
        }`,
      );
      load();
      onChanged();
    } catch (e) {
      setError((e as { kind?: string }).kind ?? "error");
    } finally {
      setBusy(null);
    }
  };

  const gmail = rows?.find((r) => r.provider === "gmail");
  const calendar = rows?.find((r) => r.provider === "google_calendar");
  const isConnected = mode === "live" && !!gmail?.connected;
  const account = gmail?.account_email ?? calendar?.account_email ?? null;
  const lastSync = gmail?.last_sync_at ?? calendar?.last_sync_at ?? null;

  return (
    <div className="page" data-narrow="true">
      <header className="page-head">
        <h1 className="display">{t("integrations.title")}</h1>
        <p className="body">{t("integrations.subtitle")}</p>
      </header>

      {note && (
        <div style={{ marginBottom: "var(--s5)" }}>
          <Banner tone="accent" icon={<Check size={15} />}>
            {note}
          </Banner>
        </div>
      )}

      {!oauthReady && !isConnected && (
        <div style={{ marginBottom: "var(--s5)" }}>
          <Banner>
            <strong>{t("integrations.notConfigured")}.</strong> {t("integrations.notConfiguredBody")}
          </Banner>
        </div>
      )}

      {!rows ? (
        <LoadingCards count={2} />
      ) : (
        <div className="stack stack-4">
          {/* The connection itself. One grant, one card, one honest status. */}
          <Card level="elevated">
            <div className="between-top wrap" style={{ gap: "var(--s4)" }}>
              <div className="row" style={{ gap: "var(--s3)" }}>
                <span
                  className="empty-icon"
                  style={{ width: 36, height: 36, borderRadius: "var(--r-md)" }}
                >
                  {isConnected ? <GoogleGlyph size={17} /> : <Sparkles size={17} />}
                </span>
                <div className="stack stack-1">
                  <span className="lead">
                    {isConnected ? t("integrations.googleConnected") : t("mode.demoTitle")}
                  </span>
                  <span className="micro">
                    {isConnected
                      ? (account ?? t("mode.liveBody"))
                      : t("integrations.demoSource")}
                  </span>
                </div>
              </div>

              {isConnected ? (
                <Button size="sm" onClick={() => setConfirmingDisconnect(true)}>
                  {t("integrations.disconnectGoogle")}
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant={oauthReady ? "primary" : "secondary"}
                  onClick={beginConnect}
                  disabled={!oauthReady}
                  loading={busy === "connect"}
                  title={!oauthReady ? t("integrations.notConfiguredBody") : undefined}
                >
                  {t("integrations.connectGoogle")}
                </Button>
              )}
            </div>

            <div className="stack stack-2" style={{ marginTop: "var(--s5)" }}>
              <CapabilityRow
                icon={<Mail size={15} />}
                label={t("integrations.gmail")}
                state={gmail}
                connected={isConnected}
              />
              <CapabilityRow
                icon={<Calendar size={15} />}
                label={t("integrations.calendar")}
                state={calendar}
                connected={isConnected}
              />
            </div>

            {isConnected && (
              <p className="micro" style={{ marginTop: "var(--s4)" }}>
                {lastSync
                  ? t("integrations.lastSynchronized", { time: fmt.relative(lastSync) })
                  : t("integrations.neverSynchronized")}
              </p>
            )}
          </Card>

          {/* The arrangement, stated plainly, whichever mode is running. */}
          <Card>
            <div className="stack stack-3">
              <Permission
                tone="ok"
                label={t("integrations.canAccess")}
                items={[t("integrations.readsOnly"), t("integrations.readsCalendar")]}
              />
              <Permission
                tone="never"
                label={t("integrations.cannotDo")}
                items={[t("integrations.neverSends"), t("integrations.neverMoves")]}
              />
            </div>
          </Card>
        </div>
      )}

      <section>
        <SectionHead title={t("settings.privacy")} />
        <Card level="quiet">
          <div className="row" style={{ gap: "var(--s3)", alignItems: "flex-start" }}>
            <Shield size={17} style={{ color: "var(--accent)", flex: "none", marginTop: 2 }} />
            <p className="body">{t("integrations.controlNote")}</p>
          </div>
        </Card>
      </section>

      {/* What Google is about to be asked for, before the trip to Google. */}
      {scopes && authUrl && (
        <Modal label={t("oauth.requesting")} onClose={closeScopes}>
          <h2 className="title">{t("oauth.requesting")}</h2>
          <p className="body" style={{ marginTop: "var(--s3)" }}>
            {t("oauth.requestingNote")}
          </p>
          <ul className="scope-list" style={{ marginTop: "var(--s4)" }}>
            {scopes.map((scope) => (
              <li className="scope-row" key={scope.scope}>
                <Lock size={13} />
                <div>
                  <span className="lead">{scope.label ?? scope.scope}</span>
                  {scope.detail && <p className="setting-desc">{scope.detail}</p>}
                </div>
              </li>
            ))}
          </ul>
          <div className="row" style={{ marginTop: "var(--s5)", gap: "var(--s2)" }}>
            <Button variant="primary" onClick={() => (window.location.href = authUrl)}>
              <GoogleGlyph />
              {t("landing.connect")}
            </Button>
            <Button variant="ghost" onClick={closeScopes}>
              {t("common.back")}
            </Button>
          </div>
        </Modal>
      )}

      {confirmingDisconnect && (
        <Modal
          label={t("integrations.disconnectGoogle")}
          onClose={() => setConfirmingDisconnect(false)}
        >
          <h2 className="title">{t("integrations.disconnectGoogle")}</h2>
          <p className="body" style={{ marginTop: "var(--s3)" }}>
            {t("integrations.disconnectGoogleBody")}
          </p>
          <div className="row" style={{ marginTop: "var(--s5)", gap: "var(--s2)" }}>
            <Button variant="danger" onClick={disconnect} loading={busy === "disconnect"}>
              {t("integrations.disconnect")}
            </Button>
            <Button variant="ghost" onClick={() => setConfirmingDisconnect(false)}>
              {t("common.back")}
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

/** One capability of the single Google grant. */
function CapabilityRow({
  icon,
  label,
  state,
  connected,
}: {
  icon: React.ReactNode;
  label: string;
  state: IntegrationRow | undefined;
  connected: boolean;
}) {
  const { t } = useI18n();
  return (
    <div className="row" style={{ gap: "var(--s3)" }}>
      <span style={{ color: "var(--text-3)", display: "flex" }}>{icon}</span>
      <span className="sm grow">{label}</span>
      {connected ? (
        <Chip tone="positive" icon={<Check size={12} />}>
          {t("integrations.connected")}
        </Chip>
      ) : state?.status === "demo" ? (
        <Chip tone="accent">{t("demo.badge")}</Chip>
      ) : (
        <Chip outline>{t("integrations.disconnected")}</Chip>
      )}
    </div>
  );
}

function Permission({
  tone,
  label,
  items,
}: {
  tone: "ok" | "never";
  label: string;
  items: string[];
}) {
  return (
    <div>
      <p className="eyebrow" style={{ marginBottom: "var(--s2)" }}>
        {label}
      </p>
      <ul className="stack stack-1">
        {items.map((item) => (
          <li className="row" key={item} style={{ gap: "var(--s2)", alignItems: "flex-start" }}>
            {tone === "ok" ? (
              <Check size={14} style={{ color: "var(--positive)", flex: "none", marginTop: 3 }} />
            ) : (
              <X size={14} style={{ color: "var(--text-3)", flex: "none", marginTop: 3 }} />
            )}
            <span className="sm dim">{item}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
