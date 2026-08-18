/** Localization for the UI.
 *
 * The catalogs are imported straight from `shared/i18n`, the same files the
 * Python backend reads. There is exactly one source of truth for every string,
 * so a translation can never exist on one side and not the other.
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";

import en from "@i18n/en.json";
import ru from "@i18n/ru.json";
import tr from "@i18n/tr.json";
import uz from "@i18n/uz.json";

import { setApiLanguage } from "./api";

type Catalog = Record<string, unknown>;

export const CATALOGS: Record<string, Catalog> = { en, uz, ru, tr };
export const LANGUAGES = ["en", "uz", "ru", "tr"] as const;
export type Lang = (typeof LANGUAGES)[number];

const STORAGE_KEY = "nova.language";

function lookup(catalog: Catalog, key: string): unknown {
  return key.split(".").reduce<unknown>((node, part) => {
    if (node && typeof node === "object" && part in (node as Catalog)) {
      return (node as Catalog)[part];
    }
    return undefined;
  }, catalog);
}

function interpolate(template: string, params: Record<string, string | number>): string {
  return Object.entries(params).reduce(
    (out, [key, value]) => out.split(`{${key}}`).join(String(value)),
    template,
  );
}

/** Minimal CLDR plural rules for the four supported languages. */
function pluralCategory(count: number, lang: Lang): string {
  if (lang === "ru") {
    const mod10 = count % 10;
    const mod100 = count % 100;
    if (mod10 === 1 && mod100 !== 11) return "one";
    if (mod10 >= 2 && mod10 <= 4 && !(mod100 >= 12 && mod100 <= 14)) return "few";
    return "other";
  }
  return count === 1 ? "one" : "other";
}

interface I18nValue {
  lang: Lang;
  setLang: (next: Lang) => void;
  /** Translate a dotted key, falling back to English then to the key itself. */
  t: (key: string, params?: Record<string, string | number>) => string;
  /** Plural-aware translation. */
  tp: (key: string, count: number, params?: Record<string, string | number>) => string;
  /** Locale-aware date/time formatting. */
  fmt: {
    time: (iso: string) => string;
    day: (iso: string) => string;
    date: (iso: string) => string;
    weekday: (iso: string) => string;
    relative: (iso: string) => string;
  };
}

const I18nContext = createContext<I18nValue | null>(null);

function detectInitial(): Lang {
  const stored = localStorage.getItem(STORAGE_KEY);
  if (stored && (LANGUAGES as readonly string[]).includes(stored)) return stored as Lang;
  const nav = navigator.language?.slice(0, 2).toLowerCase();
  return (LANGUAGES as readonly string[]).includes(nav ?? "") ? (nav as Lang) : "en";
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(detectInitial);

  // Set during render, not in an effect. Child effects run before the parent's,
  // so a data fetch in App would otherwise go out with the previous language
  // and the server would answer in the wrong one.
  setApiLanguage(lang);

  useEffect(() => {
    localStorage.setItem(STORAGE_KEY, lang);
    document.documentElement.lang = lang;
    const meta = CATALOGS[lang]?.meta as { dir?: string } | undefined;
    document.documentElement.dir = meta?.dir ?? "ltr";
  }, [lang]);

  const setLang = useCallback((next: Lang) => setLangState(next), []);

  const value = useMemo<I18nValue>(() => {
    const translate = (key: string, params: Record<string, string | number> = {}) => {
      for (const candidate of [lang, "en"]) {
        const found = lookup(CATALOGS[candidate], key);
        if (typeof found === "string") return interpolate(found, params);
      }
      return key;
    };

    const translatePlural = (
      key: string,
      count: number,
      params: Record<string, string | number> = {},
    ) => {
      const category = pluralCategory(count, lang);
      for (const suffix of [`_${category}`, "_other", ""]) {
        for (const candidate of [lang, "en"]) {
          const found = lookup(CATALOGS[candidate], key + suffix);
          if (typeof found === "string") return interpolate(found, { count, ...params });
        }
      }
      return key;
    };

    const locale = ((CATALOGS[lang]?.meta as { locale?: string })?.locale ?? lang) as string;

    return {
      lang,
      setLang,
      t: translate,
      tp: translatePlural,
      fmt: {
        time: (iso) =>
          new Date(iso).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }),
        day: (iso) => new Date(iso).toLocaleDateString(locale, { day: "numeric" }),
        date: (iso) =>
          new Date(iso).toLocaleDateString(locale, { day: "numeric", month: "short" }),
        weekday: (iso) => new Date(iso).toLocaleDateString(locale, { weekday: "short" }),
        relative: (iso) => {
          const diffMs = new Date(iso).getTime() - Date.now();
          const mins = Math.round(diffMs / 60000);
          const abs = Math.abs(mins);
          if (abs < 2) return translate("common.justNow");
          if (abs < 60) {
            return mins < 0
              ? translatePlural("common.minutesAgo", abs)
              : translatePlural("common.inHours", Math.max(1, Math.round(abs / 60)));
          }
          const hours = Math.round(abs / 60);
          if (hours < 24) {
            return mins < 0
              ? translatePlural("common.hoursAgo", hours)
              : translatePlural("common.inHours", hours);
          }
          const days = Math.round(hours / 24);
          return mins < 0
            ? translatePlural("common.daysAgo", days)
            : translatePlural("common.inDays", days);
        },
      },
    };
  }, [lang, setLang]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nValue {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error("useI18n must be used inside I18nProvider");
  return ctx;
}
