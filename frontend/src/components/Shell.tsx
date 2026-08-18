/** The application shell.
 *
 * Desktop: a quiet sidebar that stays out of the way. Mobile: the four things
 * you actually reach for, on a bottom bar.
 *
 * The sidebar's most important element is not a nav item — it is the pulse.
 * It answers "do I need to look at this right now?" without opening anything,
 * which is the whole product in one line of text.
 */

import type { ReactNode } from "react";
import {
  CalendarClock,
  Home as HomeIcon,
  Inbox,
  Layers,
  MessageCircle,
  Plug,
  Settings as SettingsIcon,
  Sparkles,
} from "lucide-react";

import { useI18n } from "../i18n";
import { Mark } from "./ui";

export type Route =
  | "home"
  | "attention"
  | "plans"
  | "timeline"
  | "memory"
  | "ask"
  | "integrations"
  | "settings";

const MAIN: { id: Route; key: string; Icon: typeof HomeIcon }[] = [
  { id: "home", key: "nav.home", Icon: HomeIcon },
  { id: "attention", key: "nav.attention", Icon: Inbox },
  { id: "plans", key: "nav.plans", Icon: CalendarClock },
  { id: "timeline", key: "nav.timeline", Icon: Layers },
  { id: "memory", key: "nav.memory", Icon: Sparkles },
  { id: "integrations", key: "nav.integrations", Icon: Plug },
];

const FOOTER: { id: Route; key: string; Icon: typeof HomeIcon }[] = [
  { id: "ask", key: "nav.ask", Icon: MessageCircle },
  { id: "settings", key: "nav.settings", Icon: SettingsIcon },
];

/** The four destinations that earn a thumb-reachable slot. */
const MOBILE: Route[] = ["home", "attention", "plans", "ask"];

export function Shell({
  route,
  onNavigate,
  attentionCount,
  children,
}: {
  route: Route;
  onNavigate: (route: Route) => void;
  attentionCount: number;
  children: ReactNode;
}) {
  const { t, tp } = useI18n();
  const quiet = attentionCount === 0;

  const allItems = [...MAIN, ...FOOTER];

  return (
    <div className="shell">
      <nav className="sidebar" aria-label={t("nav.sectionMain")}>
        <button className="brand" onClick={() => onNavigate("home")}>
          <Mark size={19} />
          <span className="brand-name">NOVA</span>
        </button>

        {/* NOVA's pulse — steady, never flashing. */}
        <button
          type="button"
          className="pulse"
          data-state={quiet ? "quiet" : "attention"}
          data-interactive={!quiet || undefined}
          onClick={quiet ? undefined : () => onNavigate("attention")}
          aria-live="polite"
        >
          <span className="pulse-dot" aria-hidden="true" />
          {quiet ? t("pulse.quiet") : tp("pulse.attention", attentionCount)}
        </button>

        <div className="nav nav-group">
          {MAIN.map(({ id, key, Icon }) => (
            <NavItem
              key={id}
              active={route === id}
              onClick={() => onNavigate(id)}
              label={t(key)}
              icon={<Icon size={16} strokeWidth={1.75} />}
              count={id === "attention" && attentionCount > 0 ? attentionCount : undefined}
            />
          ))}
        </div>

        <div className="nav nav-group">
          {FOOTER.map(({ id, key, Icon }) => (
            <NavItem
              key={id}
              active={route === id}
              onClick={() => onNavigate(id)}
              label={t(key)}
              icon={<Icon size={16} strokeWidth={1.75} />}
            />
          ))}
        </div>
      </nav>

      <div className="main">
        {/* Mobile gets the wordmark and pulse in a slim top bar; the sidebar
            would eat a third of a phone screen. */}
        <header className="mobile-top">
          <button className="brand" style={{ width: "auto", padding: 0 }} onClick={() => onNavigate("home")}>
            <Mark size={17} />
            <span className="brand-name">NOVA</span>
          </button>
          <span
            className="pulse"
            data-state={quiet ? "quiet" : "attention"}
            style={{ width: "auto", marginInlineStart: "auto", margin: 0 }}
          >
            <span className="pulse-dot" aria-hidden="true" />
            {quiet ? t("pulse.quiet") : tp("pulse.attention", attentionCount)}
          </span>
        </header>

        {children}

        <nav className="mobile-bar" aria-label={t("nav.sectionMain")}>
          {MOBILE.map((id) => {
            const item = allItems.find((entry) => entry.id === id)!;
            const { Icon } = item;
            return (
              <button
                key={id}
                className="mobile-tab"
                aria-current={route === id ? "page" : undefined}
                onClick={() => onNavigate(id)}
              >
                <Icon size={19} strokeWidth={1.75} />
                <span>{t(item.key)}</span>
              </button>
            );
          })}
        </nav>
      </div>
    </div>
  );
}

function NavItem({
  active,
  onClick,
  label,
  icon,
  count,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
  icon: ReactNode;
  count?: number;
}) {
  return (
    <button className="nav-item" aria-current={active ? "page" : undefined} onClick={onClick}>
      {icon}
      <span className="grow">{label}</span>
      {count !== undefined && <span className="nav-count">{count}</span>}
    </button>
  );
}
