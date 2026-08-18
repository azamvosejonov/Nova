/** A plan: the chain of steps NOVA worked backwards to.
 *
 * The estimate tags are not decoration. NOVA cannot know how long the drive to
 * the airport takes, so it says so, right next to the number it guessed. A plan
 * that hid its assumptions would be asking for trust it hasn't earned.
 *
 * The alarm is *proposed*. Accepting the plan is what arms it.
 */

import { useState } from "react";
import { AlarmClock, Check, ChevronDown, ChevronUp } from "lucide-react";

import { api } from "../api";
import type { PlanView } from "../api";
import { useI18n } from "../i18n";
import { Button, Card, Chip, DoneNote } from "./ui";

export function PlanBlock({
  plan,
  onDecided,
  showHeader = true,
}: {
  plan: PlanView;
  onDecided: () => void;
  showHeader?: boolean;
}) {
  const { t, fmt } = useI18n();
  const [busy, setBusy] = useState(false);
  const [showAssumptions, setShowAssumptions] = useState(false);

  const decide = async (accept: boolean) => {
    setBusy(true);
    try {
      await api.decidePlan(plan.id, accept);
      onDecided();
    } finally {
      setBusy(false);
    }
  };

  const alarm = plan.steps.find((s) => s.reminder?.kind === "alarm");
  const decided = plan.status !== "proposed";
  const accepted = plan.status === "accepted";

  return (
    <Card pad="none" level="default">
      {showHeader && (
        <div style={{ padding: "var(--s5) var(--s5) var(--s4)" }}>
          <div className="between-top">
            <div className="stack stack-1 grow">
              <span className="lead">{plan.title}</span>
              <span className="body">{plan.summary}</span>
            </div>
            {accepted && (
              <Chip tone="positive" icon={<Check size={12} />}>
                {t("plan.accepted")}
              </Chip>
            )}
          </div>
        </div>
      )}

      <div
        style={{
          padding: "var(--s3) var(--s5)",
          background: "var(--elevated)",
          borderTop: showHeader ? "1px solid var(--border)" : undefined,
        }}
      >
        <div className="plan-steps">
          {plan.steps.map((step) => (
            <div className="plan-step" key={step.id} data-kind={step.step_kind}>
              <time dateTime={step.occurs_at}>{fmt.time(step.occurs_at)}</time>
              <div className="plan-step-body">
                <div className="plan-step-title">
                  {step.title}
                  {step.is_estimate && (
                    <span className="est-tag" title={step.estimate_basis ?? undefined}>
                      {t("plan.estimate")}
                    </span>
                  )}
                  {step.reminder?.kind === "alarm" && (
                    <span className="est-tag" style={{ borderStyle: "solid" }}>
                      <AlarmClock size={10} />
                    </span>
                  )}
                </div>
                {step.detail && <div className="plan-step-detail">{step.detail}</div>}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div
        className="row wrap"
        style={{ padding: "var(--s4) var(--s5)", borderTop: "1px solid var(--border)", gap: "var(--s2)" }}
      >
        {!decided && (
          <>
            <Button
              variant="primary"
              size="sm"
              onClick={() => decide(true)}
              loading={busy}
              icon={alarm ? <AlarmClock size={14} /> : undefined}
            >
              {alarm ? t("plan.setAlarm", { time: fmt.time(alarm.occurs_at) }) : t("plan.accept")}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => decide(false)} disabled={busy}>
              {t("plan.discard")}
            </Button>
          </>
        )}

        {accepted && alarm && <DoneNote>{t("plan.alarmSet", { time: fmt.time(alarm.occurs_at) })}</DoneNote>}
        {accepted && !alarm && <DoneNote>{t("plan.accepted")}</DoneNote>}

        <Button
          variant="ghost"
          size="sm"
          style={{ marginInlineStart: "auto" }}
          onClick={() => setShowAssumptions((v) => !v)}
          aria-expanded={showAssumptions}
          icon={showAssumptions ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        >
          {t("plan.assumptions")}
        </Button>
      </div>

      {showAssumptions && (
        <div style={{ padding: "0 var(--s5) var(--s5)" }}>
          <p className="micro" style={{ marginBottom: "var(--s3)" }}>
            {t("plan.estimatesNote")}
          </p>
          <ul className="evidence">
            {plan.assumptions.map((assumption) => (
              <li className="evidence-item" key={assumption.key}>
                <span className="evidence-num" aria-hidden="true">
                  {assumption.is_estimate ? "≈" : "="}
                </span>
                <span className="micro">{assumption.label}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}
