/** Attention.
 *
 * The screen where NOVA states, plainly, how much it filtered out. That claim
 * is the product's whole pitch, so it has to be inspectable — "View what I
 * filtered" opens the actual list, with NOVA's reason for each one.
 *
 * Relief, not anxiety: the handled section is framed as work already done.
 */

import { useEffect, useState } from "react";
import { Check, Filter, Inbox } from "lucide-react";

import { api } from "../api";
import type { AttentionItem } from "../api";
import { useI18n } from "../i18n";
import { AttentionCard } from "./AttentionCard";
import { Button, Card, Chip, Drawer, EmptyState, ErrorState, LoadingCards, SectionHead } from "./ui";

interface FilteredRow {
  id: string;
  title: string;
  summary: string;
  sender: string;
  category: string;
  disposition: string;
  received_at: string;
}

export function Attention({ onOpenItem }: { onOpenItem: (id: string) => void }) {
  const { t, tp, fmt } = useI18n();
  const [needs, setNeeds] = useState<AttentionItem[] | null>(null);
  const [handled, setHandled] = useState<AttentionItem[]>([]);
  const [filtered, setFiltered] = useState<{ count: number; items: FilteredRow[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showFiltered, setShowFiltered] = useState(false);

  const load = () => {
    setError(null);
    api
      .attention("needs_attention")
      .then((r) => setNeeds(r.items))
      .catch((e) => setError(e.kind ?? "error"));
    api.attention("handled").then((r) => setHandled(r.items)).catch(() => undefined);
    api.filtered().then(setFiltered).catch(() => undefined);
  };

  useEffect(load, []);

  if (error) {
    return (
      <div className="page">
        <ErrorState kind={error} onRetry={load} />
      </div>
    );
  }

  const quietCount = handled.length + (filtered?.count ?? 0);

  return (
    <div className="page">
      <header className="page-head">
        <h1 className="display">{t("attention.title")}</h1>
        {needs && (
          <p className="body">
            {tp("attention.mattered", needs.length)}{" "}
            <span className="dimmer">{tp("attention.didnt", quietCount)}</span>
          </p>
        )}
      </header>

      <section>
        <SectionHead title={t("attention.needsYou")} />
        {!needs ? (
          <LoadingCards />
        ) : needs.length === 0 ? (
          <Card level="quiet">
            <EmptyState
              icon={<Check size={20} />}
              title={t("attention.empty")}
              body={t("attention.emptyBody")}
            />
          </Card>
        ) : (
          <div className="stack stack-3">
            {needs.map((item) => (
              <AttentionCard key={item.id} item={item} onOpen={() => onOpenItem(item.id)} />
            ))}
          </div>
        )}
      </section>

      {/* The relief section. */}
      <section>
        <SectionHead title={t("attention.quietlyTitle")} />
        <Card level="quiet">
          <div className="between-top wrap" style={{ gap: "var(--s4)" }}>
            <div className="stack stack-2 grow">
              <p className="body">{tp("attention.quietlyBody", quietCount)}</p>
              {handled.length > 0 && (
                <div className="row wrap" style={{ gap: "var(--s2)" }}>
                  {handled.slice(0, 6).map((item) => (
                    <Chip key={item.id} outline>
                      {item.title}
                    </Chip>
                  ))}
                </div>
              )}
            </div>
            <Button
              size="sm"
              onClick={() => setShowFiltered(true)}
              disabled={!filtered || filtered.count === 0}
              icon={<Filter size={14} />}
            >
              {t("attention.viewFiltered")}
            </Button>
          </div>
        </Card>
      </section>

      {showFiltered && filtered && (
        <Drawer label={t("attention.filteredTitle")} onClose={() => setShowFiltered(false)}>
          <h2 className="title">{t("attention.filteredTitle")}</h2>
          <p className="body" style={{ marginTop: "var(--s2)" }}>
            {t("attention.filteredBody")}
          </p>

          {filtered.items.length === 0 ? (
            <div style={{ marginTop: "var(--s6)" }}>
              <EmptyState icon={<Inbox size={20} />} title={t("attention.filteredEmpty")} />
            </div>
          ) : (
            <div className="stack stack-2" style={{ marginTop: "var(--s5)" }}>
              {filtered.items.map((row) => (
                <Card key={row.id} pad="tight" level="quiet">
                  <div className="between-top">
                    <div className="stack stack-1 grow">
                      <span className="sm strong">{row.title}</span>
                      <span className="meta">{row.sender}</span>
                    </div>
                    <Chip outline>{t(`categories.${row.category}`)}</Chip>
                  </div>
                  <p className="meta" style={{ marginTop: "var(--s2)" }}>
                    {row.summary}
                  </p>
                  <p className="micro" style={{ marginTop: "var(--s2)" }}>
                    {fmt.relative(row.received_at)}
                  </p>
                </Card>
              ))}
            </div>
          )}
        </Drawer>
      )}
    </div>
  );
}
