import { citedLabels } from "@/lib/citations";
import { formatMs, personalData } from "@/lib/footer";
import { useTexts } from "@/lib/i18n";
import type { DoneData, Language, SourceItem } from "@/lib/types";
import styles from "./Answer.module.css";
import { AnswerText } from "./AnswerText";
import { Shield } from "./icons";
import ui from "./ui.module.css";

interface Props {
  question: string;
  language: Language;
  text: string;
  sources: SourceItem[];
  done: DoneData;
  picked: string | null;
  onPick: (label: string) => void;
}

export function Answer({ question, language, text, sources, done, picked, onPick }: Props) {
  const t = useTexts();
  const cited = citedLabels(text, new Set(sources.map((s) => s.label))).size;
  return (
    <>
      <div className={`${ui.card} ${styles.question}`}>
        <div className={ui.eyebrow}>{t.question}</div>
        <h1 lang={language}>{question}</h1>
      </div>
      <article aria-label={t.answer} className={`${ui.card} ${styles.answer}`}>
        <div className={styles.head}>
          <div className={ui.eyebrow}>{t.answer}</div>
          {done.grounded && (
            <span className={styles.grounded}>
              <Shield />
              {t.grounded}
            </span>
          )}
        </div>
        <div lang={language}>
          <AnswerText text={text} sources={sources} picked={picked} onPick={onPick} />
        </div>
        <dl className={styles.footer}>
          <div>
            <dt>{t.sourcesUsed}</dt>
            <dd>{t.cited(cited, sources.length)}</dd>
          </div>
          <div>
            <dt>{t.personalData}</dt>
            <dd>{personalData(done, t)}</dd>
          </div>
          {done.cache === "hit" && (
            <div>
              <dt>{t.cache}</dt>
              <dd>{t.fromCache}</dd>
            </div>
          )}
          <div>
            <dt>{t.totalTime}</dt>
            <dd className={styles.total}>{formatMs(done.latency_ms.total ?? 0, t)}</dd>
          </div>
        </dl>
      </article>
    </>
  );
}
