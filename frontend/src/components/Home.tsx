/** Home.
 *
 * The screen has one job: let someone understand their day in a few seconds
 * and then close the tab. It answers three questions and stops.
 *
 *   1. Is there anything I need to know?  → Needs your attention
 *   2. What does my day look like?        → Your day
 *   3. What is NOVA doing without me?     → NOVA prepared
 *
 * It ends on "everything else is quiet", which is the promise being kept.
 */

import { ArrowRight, CalendarClock, Check, Mail, Sparkles } from "lucide-react";

import type { HomeData, PlanView, TimelineEvent } from "../api";
import { useI18n } from "../i18n";
import { AttentionCard } from "./AttentionCard";
import { Banner, Button, Card, CardButton, Chip, EmptyState, SectionHead } from "./ui";

export function Home({
  data,
  onOpenItem,
  onOpenPlan,
  onNavigate,
}: {
  data: HomeData;
  onOpenItem: (id: string) => void;
  onOpenPlan: (plan: PlanView) => void;
  onNavigate: (route: "attention" | "plans" | "timeline") => void;
}) {
  const { t, tp, fmt } = useI18n();
  const needs = data.needs_attention;
  const plans = data.plans.filter((p) => p.status === "proposed" || p.status === "accepted");
  const topPlans = plans.slice(0, 3);

  const showingUpcoming = data.today.length === 0 && data.upcoming.length > 0;
  const dayEvents = showingUpcoming ? data.upcoming.slice(0, 5) : data.today;

  return (
    <div className="page">
      <header className="page-head">
        <h1 className="display">
          {data.greeting}
          {data.user_name ? ` ${data.user_name}.` : ""}
        </h1>
        <p className="body">{t("home.whatMatters")}</p>
      </header>

      {data.reasoning.engine === "local" && (
        <div style={{ marginBottom: "var(--s4)" }}>
          <Banner tone={data.reasoning.degraded ? "warn" : "neutral"}>
            <strong>Local reasoning.</strong> NOVA is running its deterministic offline
            engine, not Amazon Bedrock.
            {data.reasoning.degraded && data.reasoning.reason
              ? ` Bedrock is unavailable — ${data.reasoning.reason.split(":")[0]}.`
              : null}
          </Banner>
        </div>
      )}

      {/* Which world NOVA is reading. Stated on every visit, because a synthetic
          inbox and a real one deserve to never be mistaken for each other. */}
      <div className="mode-strip" data-mode={data.data_mode} style={{ marginBottom: "var(--s5)" }}>
        {data.data_mode === "demo" ? <Sparkles size={15} /> : <Mail size={15} />}
        <span className="grow">
          <strong>{t(data.data_mode === "demo" ? "mode.demoTitle" : "mode.liveTitle")}</strong>
          <span className="mode-sep"> · </span>
          {t(data.data_mode === "demo" ? "mode.demoBody" : "mode.liveBody")}
        </span>
      </div>

      {/* 1. The only thing allowed to interrupt. */}
      <section>
        <SectionHead
          title={t("attention.needsYou")}
          hint={
            needs.length > 0
              ? tp("home.needsAttention", needs.length)
              : undefined
          }
          action={
            needs.length > 2 ? (
              <Button variant="ghost" size="sm" onClick={() => onNavigate("attention")}>
                {t("common.viewAll")}
                <ArrowRight size={14} />
              </Button>
            ) : undefined
          }
        />

        {needs.length === 0 ? (
          <Card level="quiet">
            <EmptyState
              icon={<Check size={20} />}
              title={t("home.nothingTitle")}
              body={t("home.nothingBody")}
            />
          </Card>
        ) : (
          <div className="stack stack-3">
            {needs.slice(0, 4).map((item) => (
              <AttentionCard key={item.id} item={item} onOpen={() => onOpenItem(item.id)} />
            ))}
          </div>
        )}
      </section>

      {/* 2. The day, as NOVA understands it — not a calendar dump. */}
      <section>
        <SectionHead
          title={t("home.yourDay")}
          action={
            data.upcoming.length > 0 ? (
              <Button variant="ghost" size="sm" onClick={() => onNavigate("timeline")}>
                {t("home.upcoming")}
                <ArrowRight size={14} />
              </Button>
            ) : undefined
          }
        />

        {/* An empty day is honest but useless. When today holds nothing, show
            what is actually next rather than a blank section. */}
        {dayEvents.length === 0 ? (
          <p className="meta">{t("home.dayEmpty")}</p>
        ) : (
          <Card pad="tight">
            {showingUpcoming && (
              <p className="eyebrow" style={{ padding: "var(--s2) var(--s1) 0" }}>
                {t("home.upcoming")}
              </p>
            )}
            <div className="day-list">
              {dayEvents.map((event) => (
                <DayRow
                  key={event.id}
                  event={event}
                  onOpen={onOpenItem}
                  withDate={showingUpcoming}
                />
              ))}
            </div>
          </Card>
        )}
      </section>

      {/* 3. What NOVA prepared, waiting on a yes. */}
      {topPlans.length > 0 && (
        <section>
          <SectionHead
            title={t("home.novaPrepared")}
            action={
              plans.length > 3 ? (
                <Button variant="ghost" size="sm" onClick={() => onNavigate("plans")}>
                  {t("common.viewAll")}
                  <ArrowRight size={14} />
                </Button>
              ) : undefined
            }
          />
          <div className="stack stack-3">
            {topPlans.map((plan) => (
              <CardButton key={plan.id} onClick={() => onOpenPlan(plan)}>
                <div className="between-top">
                  <div className="stack stack-1 grow">
                    <span className="lead">{plan.title}</span>
                    <span className="body">{plan.summary}</span>
                  </div>
                  {plan.status === "accepted" ? (
                    <Chip tone="positive" icon={<Check size={12} />}>
                      {t("plan.accepted")}
                    </Chip>
                  ) : (
                    <Chip outline>{t("plan.proposed")}</Chip>
                  )}
                </div>
                <p className="meta" style={{ marginTop: "var(--s3)" }}>
                  {fmt.date(plan.anchor_at)} · {fmt.time(plan.anchor_at)}
                </p>
              </CardButton>
            ))}
          </div>
        </section>
      )}

      {/* The closing line. */}
      <p
        className="meta"
        style={{
          marginTop: "var(--s8)",
          paddingTop: "var(--s5)",
          borderTop: "1px solid var(--border)",
          textAlign: "center",
        }}
      >
        {t("home.quiet")}{" "}
        {data.watching_count > 0 && (
          <span className="dimmer">{t("home.watchingCount", { count: data.watching_count })}</span>
        )}
      </p>
    </div>
  );
}

/** A row in "Your day". The contextual note is what makes it smarter than a
 *  calendar: NOVA says *why* this entry is interesting, when it is. */
function DayRow({
  event,
  onOpen,
  withDate = false,
}: {
  event: TimelineEvent;
  onOpen: (id: string) => void;
  withDate?: boolean;
}) {
  const { t, fmt } = useI18n();
  const clickable = Boolean(event.attention_item_id);
  const isNow = Math.abs(new Date(event.occurs_at).getTime() - Date.now()) < 45 * 60 * 1000;

  const body = (
    <>
      <span className="day-time">
        {withDate ? fmt.date(event.occurs_at) : fmt.time(event.occurs_at)}
      </span>
      <span>
        <span className="day-title">{event.title}</span>
        {event.subtitle && <span className="day-sub">{event.subtitle}</span>}
        {withDate && <span className="day-sub">{fmt.time(event.occurs_at)}</span>}
        {clickable && (
          <span className="day-note">
            <CalendarClock size={12} />
            {t("home.conflictNote")}
          </span>
        )}
      </span>
    </>
  );

  if (!clickable) {
    return (
      <div className="day-row" data-now={isNow || undefined}>
        {body}
      </div>
    );
  }

  return (
    <button
      className="day-row"
      data-now={isNow || undefined}
      onClick={() => onOpen(event.attention_item_id as string)}
      style={{ background: "none", border: 0, borderTop: "1px solid var(--border)", cursor: "pointer", textAlign: "start", width: "100%" }}
    >
      {body}
    </button>
  );
}
