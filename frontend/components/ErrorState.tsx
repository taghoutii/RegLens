import { errorText, useTexts } from "@/lib/i18n";
import type { Language } from "@/lib/types";
import styles from "./States.module.css";
import ui from "./ui.module.css";

interface Props {
  question: string;
  language: Language;
  message: string;
  onRetry: () => void;
}

export function ErrorState({ question, language, message, onRetry }: Props) {
  const t = useTexts();
  return (
    <div className={`${ui.card} ${ui.state}`}>
      <h1 lang={language} className={ui.heading}>{question}</h1>
      <div className={styles.error}>
        <div className={styles.errorTitle}>{t.failed}</div>
        <p>
          {errorText(message, t)} {t.nothingShown}
        </p>
      </div>
      <button type="button" className={`${ui.secondary} ${styles.retry}`} onClick={onRetry}>
        {t.retry}
      </button>
    </div>
  );
}
