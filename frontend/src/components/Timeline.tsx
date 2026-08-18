/** Timeline — two views of the same thing.
 *
 * "Your life" is NOVA's interpretation of the days ahead: calendar events, but
 * also renewals it inferred and deadlines it read out of prose.
 *
 * "NOVA's work" is the agent's own record — which agent ran, which tools it
 * called, what it decided. It makes the thing behind the product legible
 * without exposing any model's inner monologue.
 */

import { useEffect, useState } from "react";
import { Layers, Plane, Repeat, Stethoscope, Timer, Users, Wallet } from "lucide-react";

import { api } from "../api";
import type { AgentRunView, TimelineEvent } from "../api";
import { useI18n } from "../i18n";
import { Card, Chip, EmptyState, ErrorState, LoadingCards, Skeleton } from "./ui";

const KIND_ICON: Record<string, typeof Layers> = {
  renewal: Repeat,
  travel: Plane,
  appointment: Stethoscope,
  meeting: Users,
  deadline: Timer,
  payment: Wallet,
  calendar_event: Users,
};

type View = "life" | "work";

export function Timeline({ onOpenItem }: { onOpenItem: (id: string) => void }) {
  const { t, fmt } = useI18n();
  const [view, setView] = useState<View>("life");
  const [events, setEvents] = useState<TimelineEvent[] | null>(null);
  const [runs, setRuns] = useState<AgentRunView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showPast, setShowPast] = useState(false);

  useEffect(() => {
    setError(null);
    api
      .timeline()
      .then((d) => setEvents(d.events))
      .catch((e) => setError(e.kind ?? "error"));
  }, []);

  useEffect(() => {
    if (view === "work" && runs === null) {
      api.activity().then((d) => setRuns(d.runs)).catch(() => setRuns([]));
    }
  }, [view, runs]);

  if (error) {
    return (
      <div className="page">
        <ErrorState kind={error} onRetry={() => window.location.reload()} />
      </div>
    );
  }

  return (
    <div className="page" data-narrow="true">
      <header className="page-head">
        <h1 className="display">{t("timeline.title")}</h1>
        <p className="body">
          {view === "life" ? t("timeline.lifeSubtitle") : t("timeline.workSubtitle")}
        </p>

        <div className="seg" style={{ marginTop: "var(--s4)" }} role="tablist">
          <button
            role="tab"
            aria-pressed={view === "life"}
            aria-selected={view === "life"}
            onClick={() => setView("life")}
          >
            {t("timeline.lifeView")}
          </button>
          <button
            role="tab"
            aria-pressed={view === "work"}
            aria-selected={view === "work"}
            onClick={() => setView("work")}
          >
            {t("timeline.workView")}
          </button>
        </div>
      </header>

      {view === "life" ? (
        <LifeView
          events={events}
          showPast={showPast}
          onTogglePast={() => setShowPast((v) => !v)}
          onOpenItem={onOpenItem}
        />
      ) : (
        <WorkView runs={runs} />
      )}
    </div>
  );

  function LifeView({
    events,
    showPast,
    onTogglePast,
    onOpenItem,
  }: {
    events: TimelineEvent[] | null;
    showPast: boolean;
    onTogglePast: () => void;
    onOpenItem: (id: string) => void;
  }) {
    if (!events) return <LoadingCards count={3} />;

    const now = Date.now();
    const visible = showPast
      ? events
      : events.filter((e) => new Date(e.occurs_at).getTime() >= now - 864e5);

    if (visible.length === 0) {
      return (
        <Card level="quiet">
          <EmptyState icon={<Layers size={20} />} title={t("timeline.empty")} body={t("timeline.emptyBody")} />
        </Card>
      );
    }

    const days = new Map<string, TimelineEvent[]>();
    for (const event of visible) {
      const key = new Date(event.occurs_at).toDateString();
      days.set(key, [...(days.get(key) ?? []), event]);
    }
    const today = new Date().toDateString();
    const tomorrow = new Date(now + 864e5).toDateString();

    return (
      <>
        {[...days.entries()].map(([day, dayEvents]) => (
          <section key={day} style={{ marginTop: "var(--s6)" }}>
            <div className="between section-head">
              <h2 className="title" style={{ fontSize: "var(--text-lead)" }}>
                {day === today
                  ? t("timeline.today")
                  : day === tomorrow
                    ? t("timeline.tomorrow")
                    : fmt.date(dayEvents[0].occurs_at)}
              </h2>
              <span className="meta">{fmt.weekday(dayEvents[0].occurs_at)}</span>
            </div>

            <Card pad="tight">
              <div className="day-list">
                {dayEvents.map((event) => {
                  const Icon = KIND_ICON[event.kind] ?? Layers;
                  const clickable = Boolean(event.attention_item_id);
                  const inner = (
                    <>
                      <span className="day-time">{fmt.time(event.occurs_at)}</span>
                      <span>
                        <span className="day-title row" style={{ gap: "var(--s2)" }}>
                          <Icon size={14} style={{ color: "var(--text-3)", flex: "none" }} />
                          {event.title}
                        </span>
                        {event.subtitle && <span className="day-sub">{event.subtitle}</span>}
                      </span>
                    </>
                  );

                  return clickable ? (
                    <button
                      key={event.id}
                      className="day-row"
                      onClick={() => onOpenItem(event.attention_item_id as string)}
                      style={{
                        background: "none",
                        border: 0,
                        borderTop: "1px solid var(--border)",
                        cursor: "pointer",
                        textAlign: "start",
                        width: "100%",
                      }}
                    >
                      {inner}
                    </button>
                  ) : (
                    <div className="day-row" key={event.id}>
                      {inner}
                    </div>
                  );
                })}
              </div>
            </Card>
          </section>
        ))}

        <button
          className="btn"
          data-variant="ghost"
          data-size="sm"
          style={{ marginTop: "var(--s5)" }}
          onClick={onTogglePast}
        >
          {showPast ? t("timeline.hidePast") : t("timeline.showPast")}
        </button>
      </>
    );
  }

  function WorkView({ runs }: { runs: AgentRunView[] | null }) {
    if (!runs) {
      return (
        <div className="stack stack-3" style={{ marginTop: "var(--s5)" }}>
          {Array.from({ length: 5 }, (_, i) => (
            <Skeleton key={i} height={56} />
          ))}
        </div>
      );
    }

    if (runs.length === 0) {
      return (
        <Card level="quiet">
          <EmptyState icon={<Layers size={20} />} title={t("timeline.workEmpty")} body={t("timeline.workEmptyBody")} />
        </Card>
      );
    }

    return (
      <div style={{ marginTop: "var(--s5)" }}>
        {runs.map((run) => (
          <div className="activity-row" key={run.id}>
            <span className="day-time">{fmt.time(run.created_at)}</span>
            <div className="activity-body">
              <div className="row wrap" style={{ gap: "var(--s2)" }}>
                <span className="sm strong">{t(`trace.agents.${run.agent}`)}</span>
                {run.error ? (
                  <Chip tone="danger">{t("actions.failed")}</Chip>
                ) : run.decision_summary ? (
                  <Chip outline>{run.decision_summary}</Chip>
                ) : null}
              </div>
              <p className="meta" style={{ marginTop: 2 }}>
                {t(`trace.agentRoles.${run.agent}`)}
              </p>
              <div className="row wrap" style={{ gap: "var(--s2)", marginTop: "var(--s2)" }}>
                {run.tool_calls.map((call) => (
                  <span className="tool-pill" key={call.name}>
                    {call.name}()
                  </span>
                ))}
                <span className="micro">
                  {run.duration_ms} ms
                  {run.input_tokens + run.output_tokens > 0 &&
                    ` · ${run.input_tokens + run.output_tokens} ${t("trace.tokens").toLowerCase()}`}
                </span>
              </div>
            </div>
          </div>
        ))}
      </div>
    );
  }
}
