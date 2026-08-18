/** Plans — everything NOVA has prepared, grouped by day.
 *
 * The framing matters: these are not tasks assigned to the user. They are work
 * already done, waiting for a yes.
 */

import { useEffect, useState } from "react";
import { CalendarClock } from "lucide-react";

import { api } from "../api";
import type { PlanView } from "../api";
import { useI18n } from "../i18n";
import { PlanBlock } from "./Plan";
import { Card, EmptyState, ErrorState, LoadingCards } from "./ui";

export function Plans() {
  const { t, fmt } = useI18n();
  const [plans, setPlans] = useState<PlanView[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    api
      .plans()
      .then((r) => setPlans(r.plans))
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

  const active = (plans ?? []).filter((p) => p.status !== "discarded");

  // Group by the day the plan is anchored to, so a morning reads as a morning.
  const byDay = new Map<string, PlanView[]>();
  for (const plan of active) {
    const key = new Date(plan.anchor_at).toDateString();
    byDay.set(key, [...(byDay.get(key) ?? []), plan]);
  }

  const today = new Date().toDateString();
  const tomorrow = new Date(Date.now() + 864e5).toDateString();

  return (
    <div className="page" data-narrow="true">
      <header className="page-head">
        <h1 className="display">{t("plans.title")}</h1>
        <p className="body">{t("plans.subtitle")}</p>
      </header>

      {!plans ? (
        <LoadingCards count={2} />
      ) : active.length === 0 ? (
        <Card level="quiet">
          <EmptyState
            icon={<CalendarClock size={20} />}
            title={t("plans.empty")}
            body={t("plans.emptyBody")}
          />
        </Card>
      ) : (
        [...byDay.entries()].map(([day, dayPlans]) => (
          <section key={day}>
            <div className="section-head">
              <h2 className="title">
                {day === today
                  ? t("timeline.today")
                  : day === tomorrow
                    ? t("plans.tomorrow")
                    : fmt.date(dayPlans[0].anchor_at)}
              </h2>
              <p className="meta">
                {dayPlans[0].anchor_title} ·{" "}
                {dayPlans[0].plan_type === "travel"
                  ? t("plans.departure", { time: fmt.time(dayPlans[0].anchor_at) })
                  : t("plan.at", { time: fmt.time(dayPlans[0].anchor_at) })}
              </p>
            </div>

            <div className="stack stack-4">
              {dayPlans.map((plan) => (
                <PlanBlock key={plan.id} plan={plan} onDecided={load} />
              ))}
            </div>
          </section>
        ))
      )}
    </div>
  );
}
