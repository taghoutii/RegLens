import { useTexts } from "@/lib/i18n";
import styles from "./States.module.css";
import ui from "./ui.module.css";

interface Props {
  examples: string[];
  onExample: (question: string) => void;
}

export function Empty({ examples, onExample }: Props) {
  const t = useTexts();
  return (
    <div className={`${ui.card} ${ui.state}`}>
      <h1 className={ui.heading}>{t.emptyTitle}</h1>
      <p className={styles.scope}>{t.scope}</p>
      <div className={styles.tryOne}>{t.tryOne}</div>
      <div className={styles.examples}>
        {examples.map((example) => (
          <button key={example} type="button" onClick={() => onExample(example)}>
            {example}
          </button>
        ))}
      </div>
    </div>
  );
}
