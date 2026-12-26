import { useTexts } from "@/lib/i18n";
import type { Language, Stage } from "@/lib/types";
import { Check } from "./icons";
import styles from "./States.module.css";
import ui from "./ui.module.css";

interface Props {
  question: string;
  language: Language;
  stage: Stage;
}

/**
 * The API sends two stages. "retrieve" starts with the masking (about 10 ms), shown as
 * done; "generate" covers the writing and the check, which has no event of its own.
 */
export function Working({ question, language, stage }: Props) {
  const t = useTexts();
  const labels = [t.masking, t.searching, t.writing, t.checking];
  const current = stage === "retrieve" ? 1 : 2;
  return (
    <div className={`${ui.card} ${ui.state}`}>
      <h1 lang={language} className={ui.heading}>{question}</h1>
      <ol className={styles.steps}>
        {labels.map((label, i) => (
          <li
            key={label}
            data-state={i < current ? "done" : i === current ? "current" : "pending"}
            aria-current={i === current ? "step" : undefined}
          >
            {i < current ? <Check /> : <span className={styles.dot} />}
            <span>{label}</span>
          </li>
        ))}
      </ol>
      <p className={styles.wait}>{t.wait}</p>
    </div>
  );
}
