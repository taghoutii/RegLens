import { useTexts } from "@/lib/i18n";
import type { Language } from "@/lib/types";
import styles from "./Header.module.css";
import { Logo } from "./icons";

interface Props {
  ready: boolean | null; // null until the first health check has answered
  language: Language;
  onLanguage: (language: Language) => void;
  onNew: () => void;
  inConversation: boolean; // the button clears the thread, not just the answer
}

export function Header({ ready, language, onLanguage, onNew, inConversation }: Props) {
  const t = useTexts();
  return (
    <header className={styles.header}>
      <div className={styles.inner}>
        <div className={styles.brand}>
          <span className={styles.name}>
            <Logo />
            RegLens
          </span>
          <span className={styles.rule} />
          <span className={styles.tagline}>{t.tagline}</span>
        </div>
        <div className={styles.controls}>
          <span role="status">
            {ready !== null && (
              <span className={styles.service} data-ready={ready}>
                {ready ? t.ready : t.unavailable}
              </span>
            )}
          </span>
          <div role="group" aria-label={t.language} className={styles.languages}>
            {(["en", "fr"] as const).map((code) => (
              <button key={code} type="button" aria-pressed={language === code} onClick={() => onLanguage(code)}>
                {code.toUpperCase()}
              </button>
            ))}
          </div>
          <button type="button" className={styles.newQuestion} onClick={onNew}>
            {inConversation ? t.newConversation : t.newQuestion}
          </button>
        </div>
      </div>
    </header>
  );
}
