/** Memory — what NOVA understands about the user's world.
 *
 * This is the screen that explains why NOVA is not a summariser. Every entry
 * here is a *thing* it recognises across messages, with the history that lets
 * it notice when that thing changes.
 *
 * Deliberately not a database view: no ids, no raw keys, no table.
 */

import { useEffect, useState } from "react";
import { Plane, Repeat, Sparkles, Stethoscope, Timer, Users, Wallet } from "lucide-react";

import { api } from "../api";
import type { EntityView } from "../api";
import { useI18n } from "../i18n";
import { Card, Chip, EmptyState, ErrorState, LoadingCards, SectionHead } from "./ui";

const GROUPS: { key: string; kinds: string[]; Icon: typeof Repeat }[] = [
  { key: "subscriptions", kinds: ["subscription"], Icon: Repeat },
  { key: "travel", kinds: ["flight", "hotel"], Icon: Plane },
  { key: "appointments", kinds: ["appointment"], Icon: Stethoscope },
  { key: "meetings", kinds: ["meeting"], Icon: Users },
  { key: "deadlines", kinds: ["deadline"], Icon: Timer },
  { key: "money", kinds: ["invoice", "payment"], Icon: Wallet },
];

export function Memory() {
  const { t, fmt } = useI18n();
  const [entities, setEntities] = useState<EntityView[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    api
      .watching()
      .then((d) => setEntities(d.entities))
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

  const grouped = GROUPS.map((group) => ({
    ...group,
    items: (entities ?? []).filter((e) => group.kinds.includes(e.kind)),
  })).filter((g) => g.items.length > 0);

  // Monthly spend, kept per currency. Adding 320,000 UZS to $59 would give a
  // confidently wrong number, which is worse than giving none.
  const monthlyByCurrency = new Map<string, number>();
  for (const entity of entities ?? []) {
    if (entity.kind !== "subscription" || entity.amount == null) continue;
    const perMonth =
      entity.billing_period === "monthly"
        ? entity.amount
        : entity.billing_period === "yearly"
          ? entity.amount / 12
          : 0;
    if (!perMonth) continue;
    const code = entity.currency || "USD";
    monthlyByCurrency.set(code, (monthlyByCurrency.get(code) ?? 0) + perMonth);
  }
  const monthlyLabel = [...monthlyByCurrency.entries()]
    .map(([code, value]) =>
      value.toLocaleString(undefined, { style: "currency", currency: code, maximumFractionDigits: 2 }),
    )
    .join(" + ");

  const other = (entities ?? []).filter(
    (e) => !GROUPS.some((g) => g.kinds.includes(e.kind)),
  );

  return (
    <div className="page">
      <header className="page-head">
        <h1 className="display">{t("memory.title")}</h1>
        <p className="body">{t("memory.subtitle")}</p>
      </header>

      {!entities ? (
        <LoadingCards count={3} />
      ) : entities.length === 0 ? (
        <Card level="quiet">
          <EmptyState icon={<Sparkles size={20} />} title={t("memory.empty")} body={t("memory.emptyBody")} />
        </Card>
      ) : (
        <>
          {grouped.map(({ key, items, Icon }) => (
            <section key={key}>
              <SectionHead
                title={t(`memory.groups.${key}`)}
                hint={
                  key === "subscriptions" && monthlyLabel
                    ? t("memory.monthlyTotal", { total: monthlyLabel })
                    : undefined
                }
              />
              <div className="tile-grid">
                {items.map((entity) => (
                  <EntityTile key={entity.entity_key} entity={entity} Icon={Icon} />
                ))}
              </div>
            </section>
          ))}

          {other.length > 0 && (
            <section>
              <SectionHead title={t("memory.groups.other")} />
              <div className="tile-grid">
                {other.map((entity) => (
                  <EntityTile key={entity.entity_key} entity={entity} Icon={Sparkles} />
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );

  function EntityTile({ entity, Icon }: { entity: EntityView; Icon: typeof Repeat }) {
    // The previous amount, recovered from history — this is the memory that
    // makes change detection possible, so it is shown rather than implied.
    const priced = (entity.history ?? []).filter(
      (h) => typeof h.amount === "number" && h.amount !== null,
    );
    const previous =
      priced.length > 1 && priced[priced.length - 2].amount !== entity.amount
        ? (priced[priced.length - 2].amount as number)
        : null;

    const money = (value: number) =>
      value.toLocaleString(undefined, {
        style: "currency",
        currency: entity.currency || "USD",
        maximumFractionDigits: value % 1 === 0 ? 0 : 2,
      });

    return (
      <Card pad="tight">
        <div className="row" style={{ gap: "var(--s2)", color: "var(--text-3)" }}>
          <Icon size={14} />
          <span className="micro">{t(`categories.${entity.kind}`, {})}</span>
        </div>

        <p className="lead" style={{ marginTop: "var(--s2)" }}>
          {entity.name}
        </p>

        {entity.amount != null && (
          <p className="title" style={{ marginTop: "var(--s2)", fontSize: "var(--text-title)" }}>
            {money(entity.amount)}
            <span className="meta">
              {entity.billing_period === "monthly"
                ? t("common.perMonth")
                : entity.billing_period === "yearly"
                  ? t("common.perYear")
                  : ""}
            </span>
          </p>
        )}

        <dl className="kv" style={{ marginTop: "var(--s3)" }}>
          {previous !== null && (
            <>
              <dt>{t("memory.previously")}</dt>
              <dd className="dimmer" style={{ textDecoration: "line-through" }}>
                {money(previous)}
              </dd>
            </>
          )}
          {entity.next_occurrence && (
            <>
              <dt>{t("memory.nextOn")}</dt>
              <dd>{fmt.date(entity.next_occurrence)}</dd>
            </>
          )}
          <dt>{t("memory.since")}</dt>
          <dd>{fmt.date(entity.first_seen)}</dd>
        </dl>

        {previous !== null && (
          <div style={{ marginTop: "var(--s3)" }}>
            <Chip tone="warn">{t("memory.lastChange")}: {fmt.relative(entity.last_seen)}</Chip>
          </div>
        )}
      </Card>
    );
  }
}
