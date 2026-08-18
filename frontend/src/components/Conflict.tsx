/** Conflict resolution.
 *
 * NOVA found the clash. It does not resolve it — deciding which of two of your
 * commitments gives way is not an agent's call to make.
 *
 * Each option states its consequence *before* it is chosen, and the two that
 * touch the calendar go through the confirmation gate. "Keep both" is safe and
 * doesn't, which is why it reads differently.
 */

import { useState } from "react";
import { CalendarClock, Circle, CircleDot } from "lucide-react";

import { api } from "../api";
import type { ActionView } from "../api";
import { useI18n } from "../i18n";
import { Banner, Button, Card } from "./ui";

export function ConflictResolver({
  actions,
  description,
  onResolved,
  onNeedsConfirmation,
  busy,
}: {
  actions: ActionView[];
  description: string;
  onResolved: () => void;
  onNeedsConfirmation: (action: ActionView) => void;
  busy: boolean;
}) {
  const { t, fmt } = useI18n();
  const [selected, setSelected] = useState<string | null>(null);
  const [working, setWorking] = useState(false);

  const open = actions.filter((a) => a.status === "proposed" || a.status === "awaiting_confirmation");
  const resolved = actions.find((a) => a.status === "completed");

  if (resolved) {
    return (
      <Banner tone="accent">
        {t("conflict.resolved")} {resolved.label}
      </Banner>
    );
  }
  if (open.length === 0) return null;

  const chosen = open.find((a) => a.id === selected) ?? null;

  /** The consequence line: what will actually happen if this is chosen. */
  const consequenceFor = (action: ActionView): string => {
    if (action.action_type === "review_manually") return t("conflict.keepUnchanged");
    const slot = action.payload?.suggested_slot;
    if (typeof slot === "string" && slot) {
      return t("conflict.moveTo", { time: `${fmt.date(slot)} ${fmt.time(slot)}` });
    }
    return t("conflict.findAnother");
  };

  const run = async () => {
    if (!chosen) return;
    if (chosen.requires_confirmation) {
      onNeedsConfirmation(chosen);
      return;
    }
    setWorking(true);
    try {
      const prepared = await api.prepareAction(chosen.id);
      await api.executeAction(chosen.id, prepared.confirmation_token);
      onResolved();
    } finally {
      setWorking(false);
    }
  };

  return (
    <Card level="elevated" tone="warn">
      <div className="row" style={{ gap: "var(--s3)" }}>
        <CalendarClock size={17} style={{ color: "var(--warn)" }} aria-hidden="true" />
        <span className="lead">{t("conflict.heading")}</span>
      </div>

      <p className="body" style={{ marginTop: "var(--s3)" }}>
        {description}
      </p>

      <p className="eyebrow" style={{ marginTop: "var(--s5)", marginBottom: "var(--s3)" }}>
        {t("conflict.whatShouldIDo")}
      </p>

      <div
        className="stack stack-2"
        role="radiogroup"
        aria-label={t("conflict.whatShouldIDo")}
      >
        {open.map((action) => {
          const isSelected = selected === action.id;
          return (
            <button
              key={action.id}
              type="button"
              className="choice"
              role="radio"
              aria-checked={isSelected}
              data-selected={isSelected || undefined}
              onClick={() => setSelected(action.id)}
            >
              <span className="choice-icon" aria-hidden="true">
                {isSelected ? <CircleDot size={16} /> : <Circle size={16} />}
              </span>
              <span className="grow">
                <span className="choice-title">{action.label}</span>
                <span className="choice-consequence">{consequenceFor(action)}</span>
              </span>
            </button>
          );
        })}
      </div>

      <div className="row wrap" style={{ marginTop: "var(--s4)", gap: "var(--s2)" }}>
        <Button
          variant="primary"
          onClick={run}
          disabled={!chosen || busy}
          loading={working}
        >
          {chosen?.requires_confirmation ? t("actions.confirm") : t("common.ok")}
        </Button>
        {!chosen && <span className="meta">{t("conflict.chooseFirst")}</span>}
        {chosen?.requires_confirmation && (
          <span className="meta">{t("actions.requiresConfirmation")}</span>
        )}
      </div>
    </Card>
  );
}
