/** The attention card.
 *
 * Not a notification. Each card answers four questions in a fixed order:
 * what happened, what NOVA understood, why it matters, what you can do.
 *
 * When the item carries a before/after, that figure gets the largest type on
 * the card — because "$49 → $59" *is* the message, and everything else is
 * supporting detail.
 */

import { ArrowRight, CalendarClock, ShieldAlert } from "lucide-react";

import type { AttentionItem } from "../api";
import { useI18n } from "../i18n";
import { CardButton, Chip } from "./ui";

export function AttentionCard({
  item,
  onOpen,
  compact = false,
}: {
  item: AttentionItem;
  onOpen: () => void;
  compact?: boolean;
}) {
  const { t, fmt } = useI18n();
  const change = item.change;
  const isSecurity = item.category === "security" || Boolean(item.security_flag);
  const hasConflict = item.actions.some((a) => a.action_type === "modify_calendar_event");
  const hasFigure = Boolean(change?.previous_value && change?.new_value);

  const tone = isSecurity ? "danger" : hasConflict ? "warn" : undefined;

  return (
    <CardButton tone={tone} onClick={onOpen}>
      <div className="between-top">
        <div className="stack stack-1 grow">
          <span className="lead">{item.title}</span>
          <span className="meta">
            {isSecurity
              ? t("security.injectionDetected")
              : hasConflict
                ? t("conflict.heading")
                : change
                  ? t(`changeTypes.${change.change_type}`)
                  : t(`categories.${item.category}`)}
          </span>
        </div>

        {isSecurity ? (
          <Chip tone="danger" icon={<ShieldAlert size={12} />}>
            {t("categories.security")}
          </Chip>
        ) : hasConflict ? (
          <Chip tone="warn" icon={<CalendarClock size={12} />}>
            {t("categories.meeting")}
          </Chip>
        ) : (
          <Chip outline>{t(`categories.${item.category}`)}</Chip>
        )}
      </div>

      {/* The figure, when there is one. */}
      {hasFigure && (
        <div style={{ marginTop: "var(--s4)" }}>
          <div className="change-figure">
            <span className="change-from">{change!.previous_value}</span>
            <ArrowRight size={16} className="change-arrow" aria-hidden="true" />
            <span className="change-to">{change!.new_value}</span>
          </div>

          {!compact && (change!.delta || change!.annualized_impact) && (
            <div className="impact-row">
              {change!.delta && (
                <span className="impact" data-tone="warn">
                  <span className="impact-label">{t("attention.impact")}</span>
                  <span className="impact-value">{change!.delta}</span>
                </span>
              )}
              {change!.annualized_impact ? (
                <span className="impact" data-tone="warn">
                  <span className="impact-label">{t("detail.annualImpact")}</span>
                  <span className="impact-value">
                    {change!.annualized_impact > 0 ? "+" : "−"}
                    {Math.abs(change!.annualized_impact).toLocaleString(undefined, {
                      style: "currency",
                      currency: "USD",
                      maximumFractionDigits: 0,
                    })}
                  </span>
                </span>
              ) : null}
            </div>
          )}
        </div>
      )}

      <p className="body" style={{ marginTop: "var(--s3)" }}>
        {item.what_happened}
      </p>

      {!compact && item.why_it_matters && (
        <p className="meta" style={{ marginTop: "var(--s2)" }}>
          {item.why_it_matters}
        </p>
      )}

      <div className="row wrap" style={{ marginTop: "var(--s4)", gap: "var(--s2)" }}>
        <span className="btn" data-size="sm" aria-hidden="true">
          {t("attention.review")}
        </span>
        <span className="meta" style={{ marginInlineStart: "auto" }}>
          {fmt.relative(item.created_at)}
        </span>
      </div>
    </CardButton>
  );
}
