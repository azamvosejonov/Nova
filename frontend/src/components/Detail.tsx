/** The detail drawer.
 *
 * "Why did NOVA flag this?" lives here rather than on its own screen —
 * explainability belongs beside the claim it justifies.
 *
 * It shows evidence and real agent mechanics (which tools ran, which model,
 * how long). It never shows a model's inner monologue: that would be exposing
 * reasoning, not explaining a decision.
 */

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Mail,
  CalendarDays,
  ShieldAlert,
} from "lucide-react";

import { api } from "../api";
import type { ActionView, AttentionItem, PlanView, TimelineEvent } from "../api";
import { useI18n } from "../i18n";
import { ConflictResolver } from "./Conflict";
import { PlanBlock } from "./Plan";
import {
  Banner,
  Button,
  Card,
  Chip,
  Drawer,
  ErrorState,
  LoadingPage,
  Modal,
} from "./ui";

type Detail = AttentionItem & { plans: PlanView[]; related_timeline: TimelineEvent[] };

interface Explanation {
  reasoning: string;
  steps: { kind: string; text: string }[];
  agent_runs: AttentionItem["agent_runs"];
  engine: string;
}

export function DetailDrawer({
  itemId,
  onClose,
  onChanged,
}: {
  itemId: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { t, fmt } = useI18n();
  const [detail, setDetail] = useState<Detail | null>(null);
  const [explanation, setExplanation] = useState<Explanation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showWhy, setShowWhy] = useState(false);
  const [pending, setPending] = useState<ActionView | null>(null);
  const [busy, setBusy] = useState(false);

  const load = () => {
    setError(null);
    api.attentionDetail(itemId).then(setDetail).catch((e) => setError(e.kind ?? "error"));
    api.explain(itemId).then(setExplanation).catch(() => undefined);
  };

  useEffect(load, [itemId]);

  const confirmPending = async () => {
    if (!pending) return;
    setBusy(true);
    try {
      const prepared = await api.prepareAction(pending.id);
      await api.executeAction(pending.id, prepared.confirmation_token);
      setPending(null);
      load();
      onChanged();
    } catch (e) {
      setError((e as { kind?: string }).kind ?? "error");
      setPending(null);
    } finally {
      setBusy(false);
    }
  };

  const runAction = async (action: ActionView) => {
    if (action.requires_confirmation) {
      setPending(action);
      return;
    }
    setBusy(true);
    try {
      const prepared = await api.prepareAction(action.id);
      await api.executeAction(action.id, prepared.confirmation_token);
      load();
      onChanged();
    } catch (e) {
      setError((e as { kind?: string }).kind ?? "error");
    } finally {
      setBusy(false);
    }
  };

  const conflictActions = detail?.actions.filter(
    (a) => a.action_type === "modify_calendar_event" || a.payload?.resolution === "keep_both",
  );
  const isConflict = (conflictActions?.length ?? 0) >= 2;
  const otherActions = detail?.actions.filter((a) => !conflictActions?.includes(a)) ?? [];

  return (
    <>
      <Drawer
        label={detail?.title ?? t("states.loading")}
        onClose={onClose}
        locked={Boolean(pending)}
      >
        {error && !detail && <ErrorState kind={error} onRetry={load} />}
        {!detail && !error && <LoadingPage />}

        {detail && (
          <>
            <div className="row wrap" style={{ marginBottom: "var(--s3)", gap: "var(--s2)" }}>
              <Chip tone={detail.security_flag ? "danger" : "neutral"} outline={!detail.security_flag}>
                {t(`categories.${detail.category}`)}
              </Chip>
              <Chip outline>{t(`priority.${detail.priority}`)}</Chip>
              <span className="micro">{fmt.relative(detail.created_at)}</span>
            </div>

            <h2 className="title">{detail.title}</h2>

            {detail.security_flag && (
              <div style={{ marginTop: "var(--s4)" }}>
                <Banner tone="danger" icon={<ShieldAlert size={16} />}>
                  <strong>{t("security.injectionDetected")}</strong>
                  <br />
                  {t("security.injectionBody")} {t("security.neverActed")}
                </Banner>
              </div>
            )}

            {/* The figure, given room. */}
            {detail.change?.previous_value && detail.change?.new_value && (
              <Card level="elevated" style={{ marginTop: "var(--s5)" }}>
                <p className="eyebrow">{t("attention.changeDetected")}</p>
                <div className="row wrap" style={{ gap: "var(--s5)", marginTop: "var(--s3)" }}>
                  <div className="stack stack-1">
                    <span className="micro">{t("attention.previous")}</span>
                    <span className="title dimmer" style={{ textDecoration: "line-through" }}>
                      {detail.change.previous_value}
                    </span>
                  </div>
                  <div className="stack stack-1">
                    <span className="micro">{t("attention.current")}</span>
                    <span className="title">{detail.change.new_value}</span>
                  </div>
                  {detail.change.delta && (
                    <div className="stack stack-1">
                      <span className="micro">{t("attention.impact")}</span>
                      <span className="title" style={{ color: "var(--warn)" }}>
                        {detail.change.delta}
                      </span>
                    </div>
                  )}
                </div>
                {detail.change.annualized_impact ? (
                  <p className="meta" style={{ marginTop: "var(--s3)" }}>
                    {t("detail.annualImpact")}:{" "}
                    <span className="strong">
                      {detail.change.annualized_impact > 0 ? "+" : "−"}
                      {Math.abs(detail.change.annualized_impact).toLocaleString(undefined, {
                        style: "currency",
                        currency: "USD",
                        maximumFractionDigits: 0,
                      })}
                    </span>
                  </p>
                ) : null}
              </Card>
            )}

            <div className="field" style={{ marginTop: "var(--s5)" }}>
              <p className="eyebrow field-label">{t("attention.whatHappened")}</p>
              <p>{detail.what_happened}</p>
            </div>

            <div className="field">
              <p className="eyebrow field-label">{t("attention.whyItMatters")}</p>
              <p className="dim">{detail.why_it_matters}</p>
            </div>

            {detail.recommendation && (
              <div className="field">
                <p className="eyebrow field-label">{t("attention.recommendation")}</p>
                <p className="dim">{detail.recommendation}</p>
              </div>
            )}

            {/* Conflict gets its own decision surface. */}
            {isConflict && conflictActions && (
              <div className="field">
                <ConflictResolver
                  actions={conflictActions}
                  description={detail.what_happened}
                  busy={busy}
                  onResolved={() => {
                    load();
                    onChanged();
                  }}
                  onNeedsConfirmation={setPending}
                />
              </div>
            )}

            {otherActions.length > 0 && (
              <div className="field">
                <p className="eyebrow field-label">{t("actions.title")}</p>
                <div className="stack stack-2">
                  {otherActions.map((action) => (
                    <ActionRow
                      key={action.id}
                      action={action}
                      busy={busy}
                      onRun={() => runAction(action)}
                      onReject={async () => {
                        await api.rejectAction(action.id);
                        load();
                      }}
                    />
                  ))}
                </div>
              </div>
            )}

            {detail.plans.map((plan) => (
              <div className="field" key={plan.id}>
                <p className="eyebrow field-label">{t("home.novaPrepared")}</p>
                <PlanBlock
                  plan={plan}
                  onDecided={() => {
                    load();
                    onChanged();
                  }}
                />
              </div>
            ))}

            {/* ------------------------------------------------------ why */}
            <div className="field">
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setShowWhy((v) => !v)}
                aria-expanded={showWhy}
                icon={showWhy ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              >
                {t("attention.whyTitle")}
              </Button>

              {showWhy && explanation && (
                <div style={{ marginTop: "var(--s4)" }}>
                  <ol className="evidence">
                    {explanation.steps.map((step, i) => (
                      <li className="evidence-item" key={i}>
                        <span className="evidence-num">{i + 1}</span>
                        <span>{step.text}</span>
                      </li>
                    ))}
                  </ol>

                  <p className="eyebrow" style={{ marginTop: "var(--s5)", marginBottom: "var(--s2)" }}>
                    {t("detail.agentTrace")}
                  </p>
                  {explanation.agent_runs.length === 0 ? (
                    <p className="micro">{t("trace.empty")}</p>
                  ) : (
                    explanation.agent_runs.map((run) => (
                      <div className="trace" key={run.id}>
                        <div className="trace-head">
                          <span className="strong">{t(`trace.agents.${run.agent}`)}</span>
                          <span className="micro" style={{ marginInlineStart: "auto" }}>
                            {run.duration_ms} ms
                          </span>
                        </div>
                        <div className="trace-body">
                          <span className="mono">{run.model_id}</span>
                          {run.decision_summary && <span>→ {run.decision_summary}</span>}
                          <div className="row wrap" style={{ gap: "var(--s1)" }}>
                            {run.tool_calls.length > 0 ? (
                              run.tool_calls.map((call) => (
                                <span className="tool-pill" key={call.name}>
                                  {call.name}()
                                </span>
                              ))
                            ) : (
                              <span className="micro">{t("trace.noTools")}</span>
                            )}
                          </div>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>

            {detail.sources.length > 0 && (
              <div className="field">
                <p className="eyebrow field-label">{t("attention.sources")}</p>
                <div className="stack stack-2">
                  {detail.sources.map((source) => (
                    <span className="row sm dim" key={source.id} style={{ gap: "var(--s2)" }}>
                      {source.kind === "email" ? <Mail size={14} /> : <CalendarDays size={14} />}
                      {source.label}
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div className="row" style={{ marginTop: "var(--s5)" }}>
              <Button
                variant="ghost"
                size="sm"
                onClick={async () => {
                  await api.setItemStatus(itemId, "dismissed");
                  onChanged();
                  onClose();
                }}
              >
                {t("attention.dismiss")}
              </Button>
            </div>
          </>
        )}
      </Drawer>

      {pending && (
        <Modal label={t("actions.confirmTitle")} onClose={() => setPending(null)}>
          <h2 className="title">{t("actions.confirmTitle")}</h2>
          <p className="lead" style={{ marginTop: "var(--s3)" }}>
            {pending.label}
          </p>
          {pending.description && (
            <p className="body" style={{ marginTop: "var(--s2)" }}>
              {pending.description}
            </p>
          )}

          <div className="stack stack-2" style={{ marginTop: "var(--s4)" }}>
            {pending.is_irreversible && (
              <Banner tone="danger" icon={<AlertTriangle size={15} />}>
                {t("actions.irreversibleWarning")}
              </Banner>
            )}
            {pending.is_externally_visible && (
              <Banner tone="warn">{t("actions.externallyVisible")}</Banner>
            )}
            <p className="meta">{t("actions.confirmBody")}</p>
          </div>

          <div className="row" style={{ marginTop: "var(--s5)", gap: "var(--s2)" }}>
            <Button variant="primary" onClick={confirmPending} loading={busy}>
              {t("actions.confirmAndRun")}
            </Button>
            <Button variant="ghost" onClick={() => setPending(null)} disabled={busy}>
              {t("actions.cancel")}
            </Button>
          </div>
        </Modal>
      )}
    </>
  );
}

function ActionRow({
  action,
  busy,
  onRun,
  onReject,
}: {
  action: ActionView;
  busy: boolean;
  onRun: () => void;
  onReject: () => void;
}) {
  const { t } = useI18n();
  const done = ["completed", "rejected", "failed"].includes(action.status);

  return (
    <Card pad="tight" level="quiet">
      <div className="between wrap" style={{ gap: "var(--s3)" }}>
        <span className="sm">{action.label}</span>
        {action.requires_confirmation && !done && (
          <Chip tone="warn">{t("actions.requiresConfirmation")}</Chip>
        )}
        {action.status === "completed" && <Chip tone="positive">{t("actions.completed")}</Chip>}
        {action.status === "rejected" && <Chip outline>{t("actions.rejected")}</Chip>}
        {action.status === "failed" && <Chip tone="danger">{t("actions.failed")}</Chip>}
      </div>

      {!done && (
        <div className="row" style={{ marginTop: "var(--s3)", gap: "var(--s2)" }}>
          <Button variant="primary" size="sm" onClick={onRun} disabled={busy}>
            {action.requires_confirmation ? t("actions.confirm") : t("common.ok")}
          </Button>
          <Button variant="ghost" size="sm" onClick={onReject} disabled={busy}>
            {t("actions.reject")}
          </Button>
        </div>
      )}
    </Card>
  );
}
