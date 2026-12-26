import type { MouseEvent } from "react";
import { useTexts } from "@/lib/i18n";
import { card } from "@/lib/sources";
import type { SourceItem } from "@/lib/types";
import { Passage } from "./Masked";
import styles from "./Sources.module.css";

interface Props {
  sources: SourceItem[];
  picked: string | null;
  onPick: (label: string | null) => void;
}

export const cardId = (label: string) => `source-${label}`;

export function Sources({ sources, picked, onPick }: Props) {
  const t = useTexts();
  return (
    <aside aria-label={t.sources} className={styles.sources}>
      <h2 className={styles.title}>{t.sources}</h2>
      {sources.map((source) => (
        <SourceCard
          key={source.label}
          source={source}
          picked={picked === source.label}
          onToggle={() => onPick(picked === source.label ? null : source.label)}
        />
      ))}
      <p className={styles.note}>{t.sourcesNote}</p>
    </aside>
  );
}

/** The whole card is clickable; its header is the button that the keyboard reaches, so the
 * passage stays ordinary text that can be read and copied. */
function SourceCard({ source, picked, onToggle }: { source: SourceItem; picked: boolean; onToggle: () => void }) {
  const t = useTexts();
  const { kind, heading, ref, passage } = card(source, t);
  const click = (e: MouseEvent) => {
    const fromKeyboard = e.detail === 0;
    if (fromKeyboard || !window.getSelection()?.toString()) onToggle(); // not when selecting text
  };
  return (
    <div id={cardId(source.label)} className={styles.card} data-picked={picked} onClick={click}>
      <button type="button" aria-pressed={picked} className={styles.header}>
        <span className={styles.labels}>
          <span className={styles.badge}>{source.label}</span>
          <span className={styles.kind} data-regulation={kind === "regulation"}>
            {t[kind]}
          </span>
          {source.excerpt && <span className={styles.excerpt}>{t.excerpt}</span>}
        </span>
        <span className={styles.heading}>
          <Passage text={heading} />
        </span>
        {ref && <span className={styles.ref}>{ref}</span>}
      </button>
      <p className={styles.passage}>
        <Passage text={passage} />
      </p>
    </div>
  );
}
