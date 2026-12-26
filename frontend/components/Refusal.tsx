import { useTexts } from "@/lib/i18n";
import type { DoneData, Language } from "@/lib/types";
import { Notice } from "./icons";
import styles from "./States.module.css";
import ui from "./ui.module.css";

interface Props {
  question: string;
  language: Language;
  text: string;
  done: DoneData;
}

export function Refusal({ question, language, text, done }: Props) {
  const t = useTexts();
  return (
    <div className={`${ui.card} ${ui.state}`}>
      <h1 lang={language} className={ui.heading}>{question}</h1>
      <div className={styles.refusal}>
        <div className={styles.refusalTitle}>
          <Notice />
          {t.refused}
        </div>
        <p lang={language} className={styles.refusalText}>
          {text}
        </p>
        {done.refused_by && (
          <p className={styles.reason}>
            {done.refused_by === "model" ? t.reasonModel : t.reasonGuard}
          </p>
        )}
      </div>
      <p className={styles.hint}>{t.refusedHint}</p>
    </div>
  );
}
