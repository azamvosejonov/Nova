/** Ask NOVA.
 *
 * A focused surface, not the product. NOVA's value is what it does while
 * nobody is looking; this is for the moments you want to ask it directly.
 *
 * Answers come only from stored state via tools, so "I haven't seen anything
 * about that" is a valid — and honest — reply.
 */

import { useEffect, useRef, useState } from "react";
import { ArrowUp, MessageCircle } from "lucide-react";

import { api } from "../api";
import type { AgentRunView } from "../api";
import { useI18n } from "../i18n";
import { Banner, EmptyState } from "./ui";

interface Turn {
  question: string;
  answer?: string;
  highlights?: string[];
  run?: AgentRunView;
  error?: string;
}

const SUGGESTIONS = [
  "ask.suggestions.whatChanged",
  "ask.suggestions.upcoming",
  "ask.suggestions.subscriptions",
  "ask.suggestions.deadlines",
  "ask.suggestions.quiet",
] as const;

/** Working messages that describe the shape of the work, without pretending to
 *  narrate a model's reasoning. */
const WORKING = ["states.checkingContext", "states.connectingDots", "ask.working"] as const;

export function Ask() {
  const { t } = useI18n();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState(0);
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns, busy]);

  // Cycle the working line so a slow answer doesn't look stuck.
  useEffect(() => {
    if (!busy) return;
    setPhase(0);
    const timer = setInterval(() => setPhase((p) => (p + 1) % WORKING.length), 1400);
    return () => clearInterval(timer);
  }, [busy]);

  const send = async (question: string) => {
    const text = question.trim();
    if (!text || busy) return;
    setDraft("");
    setBusy(true);
    setTurns((prev) => [...prev, { question: text }]);

    try {
      const result = await api.ask(text);
      setTurns((prev) =>
        prev.map((turn, i) =>
          i === prev.length - 1
            ? { ...turn, answer: result.answer, highlights: result.highlights, run: result.agent_run }
            : turn,
        ),
      );
    } catch (e) {
      const kind = (e as { kind?: string }).kind ?? "error";
      setTurns((prev) => prev.map((turn, i) => (i === prev.length - 1 ? { ...turn, error: kind } : turn)));
    } finally {
      setBusy(false);
      inputRef.current?.focus();
    }
  };

  return (
    <div className="page" data-narrow="true">
      <header className="page-head">
        <h1 className="display">{t("ask.title")}</h1>
        <p className="body">{t("ask.subtitle")}</p>
      </header>

      {turns.length === 0 && (
        <div style={{ marginBottom: "var(--s5)" }}>
          <EmptyState icon={<MessageCircle size={20} />} title={t("ask.empty")} />
          <div className="row wrap" style={{ gap: "var(--s2)", justifyContent: "center" }}>
            {SUGGESTIONS.map((key) => (
              <button key={key} className="btn" data-size="sm" onClick={() => send(t(key))}>
                {t(key)}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="ask-thread">
        {turns.map((turn, i) => (
          <div className="ask-turn" key={i}>
            <p className="ask-question">{turn.question}</p>

            {turn.answer && (
              <div>
                <p className="ask-answer">{turn.answer}</p>

                {turn.highlights && turn.highlights.length > 0 && (
                  <ul className="evidence" style={{ marginTop: "var(--s4)" }}>
                    {turn.highlights.map((line, j) => (
                      <li className="evidence-item" key={j}>
                        <span className="evidence-num" aria-hidden="true">·</span>
                        <span>{line}</span>
                      </li>
                    ))}
                  </ul>
                )}

                {turn.run && turn.run.tool_calls.length > 0 && (
                  <div className="row wrap" style={{ gap: "var(--s2)", marginTop: "var(--s4)" }}>
                    <span className="micro">{t("ask.usedTools", { count: turn.run.tool_calls.length })}</span>
                    {turn.run.tool_calls.map((call) => (
                      <span className="tool-pill" key={call.name}>
                        {call.name}()
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}

            {turn.error && (
              <Banner tone="warn">
                {turn.error === "reasoning_unavailable"
                  ? t("states.aiUnavailableBody")
                  : t("states.errorBody")}
              </Banner>
            )}
          </div>
        ))}

        {busy && (
          <p className="meta" aria-live="polite">
            {t(WORKING[phase])}
          </p>
        )}
        <div ref={endRef} />
      </div>

      <form
        className="ask-form"
        onSubmit={(e) => {
          e.preventDefault();
          send(draft);
        }}
      >
        <div className="ask-input-wrap">
          <input
            ref={inputRef}
            className="ask-input"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={t("ask.placeholder")}
            aria-label={t("ask.title")}
            disabled={busy}
          />
          <button className="ask-send" type="submit" disabled={busy || !draft.trim()} aria-label={t("ask.send")}>
            <ArrowUp size={17} strokeWidth={2.2} />
          </button>
          <p className="micro" style={{ marginTop: "var(--s2)", textAlign: "center" }}>
            {t("ask.disclaimer")}
          </p>
        </div>
      </form>
    </div>
  );
}
