/** Settings.
 *
 * Privacy is a first-class section here, not a footnote — a product that reads
 * someone's mail owes them an obvious way to see, export and destroy what it
 * holds.
 */

import { useEffect, useState } from "react";
import { Check, Download, RotateCcw, Trash2 } from "lucide-react";

import { api } from "../api";
import type { SettingsData } from "../api";
import { LANGUAGES, useI18n } from "../i18n";
import type { Lang } from "../i18n";
import { Button, Card, ErrorState, LoadingPage, Modal, SectionHead } from "./ui";

export type Theme = "system" | "dark" | "light";

export function Settings({
  onReseed,
  theme,
  onThemeChange,
}: {
  onReseed: () => void;
  theme: Theme;
  onThemeChange: (theme: Theme) => void;
}) {
  const { t, lang, setLang } = useI18n();
  const [settings, setSettings] = useState<SettingsData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const load = () => {
    setError(null);
    api.settings().then(setSettings).catch((e) => setError(e.kind ?? "error"));
  };

  useEffect(load, []);

  const patch = async (update: Partial<SettingsData>) => {
    setBusy(true);
    try {
      setSettings(await api.updateSettings(update));
    } finally {
      setBusy(false);
    }
  };

  if (error) {
    return (
      <div className="page">
        <ErrorState kind={error} onRetry={load} />
      </div>
    );
  }
  if (!settings) {
    return (
      <div className="page">
        <LoadingPage />
      </div>
    );
  }

  return (
    <div className="page" data-narrow="true">
      <header className="page-head">
        <h1 className="display">{t("settings.title")}</h1>
      </header>

      {/* ---------------------------------------------------------- general */}
      <section>
        <SectionHead title={t("settings.general")} />
        <Card>
          <div className="setting">
            <p className="lead">{t("settings.language")}</p>
            <p className="setting-desc">{t("settings.languageBody")}</p>
            <div className="lang-grid" style={{ marginTop: "var(--s3)" }}>
              {LANGUAGES.map((code) => {
                const meta = settings.languages.find((l) => l.code === code);
                return (
                  <button
                    key={code}
                    className="lang-btn"
                    aria-pressed={lang === code}
                    disabled={busy}
                    onClick={async () => {
                      // Persist first: on demo data the server regenerates its
                      // insights in the new language, and reading the screen
                      // before that lands would show a half-translated page.
                      await patch({ language: code });
                      setLang(code as Lang);
                      onReseed();
                    }}
                  >
                    <span className="lang-native">{meta?.nativeName ?? code}</span>
                    <span className="micro" style={{ display: "block" }}>
                      {meta?.name ?? code}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="setting">
            <div className="between wrap" style={{ gap: "var(--s4)" }}>
              <div>
                <p className="lead">{t("settings.sensitivity")}</p>
                <p className="setting-desc">{t("settings.notificationsBody")}</p>
              </div>
              <div className="seg">
                {(["high", "balanced", "low"] as const).map((level) => (
                  <button
                    key={level}
                    aria-pressed={settings.sensitivity === level}
                    disabled={busy}
                    onClick={() => patch({ sensitivity: level })}
                  >
                    {t(
                      level === "high"
                        ? "settings.sensitivityHigh"
                        : level === "balanced"
                          ? "settings.sensitivityBalanced"
                          : "settings.sensitivityLow",
                    )}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="setting">
            <div className="between wrap" style={{ gap: "var(--s4)" }}>
              <div>
                <p className="lead">{t("settings.autonomy")}</p>
                <p className="setting-desc">
                  {settings.autonomy === "assisted"
                    ? t("settings.autonomyAssistedBody")
                    : settings.autonomy === "autopilot"
                      ? t("settings.autonomyAutopilotBody")
                      : t("settings.autonomyBalancedBody")}
                </p>
              </div>
              <div className="seg">
                {(["assisted", "balanced", "autopilot"] as const).map((level) => (
                  <button
                    key={level}
                    aria-pressed={settings.autonomy === level}
                    disabled={busy}
                    onClick={() => patch({ autonomy: level })}
                  >
                    {t(`settings.autonomy${level[0].toUpperCase()}${level.slice(1)}`)}
                  </button>
                ))}
              </div>
            </div>
            <p className="micro" style={{ marginTop: "var(--s3)" }}>
              {t("settings.autonomyBody")}
            </p>
          </div>
        </Card>
      </section>

      {/* ------------------------------------------------------- appearance */}
      <section>
        <SectionHead title={t("settings.appearance")} />
        <Card>
          <div className="between wrap" style={{ gap: "var(--s4)" }}>
            <div>
              <p className="lead">{t("settings.theme")}</p>
              <p className="setting-desc">{t("settings.themeBody")}</p>
            </div>
            <div className="seg">
              {(["system", "dark", "light"] as const).map((option) => (
                <button
                  key={option}
                  aria-pressed={theme === option}
                  onClick={() => onThemeChange(option)}
                >
                  {t(`settings.theme${option[0].toUpperCase()}${option.slice(1)}`)}
                </button>
              ))}
            </div>
          </div>
        </Card>
      </section>

      {/* -------------------------------------------------------------- data */}
      <section>
        <SectionHead title={t("settings.data")} />
        <Card>
          <div className="setting">
            <div className="between wrap" style={{ gap: "var(--s4)" }}>
              <div>
                <p className="lead">
                  {settings.data_mode === "demo" ? t("settings.demoMode") : t("settings.realMode")}
                </p>
                <p className="setting-desc">
                  {settings.data_mode === "demo"
                    ? t("settings.demoModeBody")
                    : t("settings.realModeBody")}
                </p>
              </div>
              <Button
                size="sm"
                icon={<RotateCcw size={14} />}
                loading={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await api.seedDemo();
                    onReseed();
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {t("demo.replay")}
              </Button>
            </div>
          </div>

          <div className="setting">
            <div className="between wrap" style={{ gap: "var(--s4)" }}>
              <div>
                <p className="lead">{t("settings.storeContent")}</p>
                <p className="setting-desc">{t("settings.storeContentBody")}</p>
              </div>
              <button
                className="switch"
                role="switch"
                aria-checked={settings.store_content}
                aria-label={t("settings.storeContent")}
                disabled={busy}
                onClick={() => patch({ store_content: !settings.store_content })}
              />
            </div>
          </div>

          <div className="setting">
            <div className="between wrap" style={{ gap: "var(--s4)" }}>
              <div>
                <p className="lead">{t("settings.exportData")}</p>
                <p className="setting-desc">{t("settings.exportBody")}</p>
              </div>
              <Button
                size="sm"
                icon={<Download size={14} />}
                onClick={async () => {
                  const data = await api.exportData();
                  const blob = new Blob([JSON.stringify(data, null, 2)], {
                    type: "application/json",
                  });
                  const url = URL.createObjectURL(blob);
                  const link = document.createElement("a");
                  link.href = url;
                  link.download = "nova-export.json";
                  link.click();
                  URL.revokeObjectURL(url);
                }}
              >
                JSON
              </Button>
            </div>
          </div>
        </Card>
      </section>

      {/* ------------------------------------------------------- danger zone */}
      <section>
        <SectionHead title={t("settings.dangerZone")} />
        <Card>
          <div className="between wrap" style={{ gap: "var(--s4)" }}>
            <div>
              <p className="lead">{t("settings.deleteData")}</p>
              <p className="setting-desc">{t("settings.deleteBody")}</p>
            </div>
            <Button variant="danger" size="sm" icon={<Trash2 size={14} />} onClick={() => setConfirmDelete(true)}>
              {t("settings.deleteData")}
            </Button>
          </div>
        </Card>
      </section>

      <section>
        <SectionHead title={t("settings.about")} />
        <p className="meta">{t("settings.poweredBy")}</p>
        <p className="micro" style={{ marginTop: "var(--s1)" }}>
          {t("trace.model")}: <span className="mono">{settings.reasoning.model_id}</span> ·{" "}
          {settings.reasoning.region} · {settings.timezone}
        </p>
      </section>

      {confirmDelete && (
        <Modal label={t("settings.deleteConfirm")} onClose={() => setConfirmDelete(false)}>
          <h2 className="title">{t("settings.deleteConfirm")}</h2>
          <p className="body" style={{ marginTop: "var(--s3)" }}>
            {t("settings.deleteConfirmBody")}
          </p>
          <div className="row" style={{ marginTop: "var(--s5)", gap: "var(--s2)" }}>
            <Button
              variant="danger"
              loading={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await api.deleteData();
                  setConfirmDelete(false);
                  onReseed();
                } finally {
                  setBusy(false);
                }
              }}
            >
              <Check size={15} />
              {t("common.yes")}
            </Button>
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>
              {t("actions.cancel")}
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}
