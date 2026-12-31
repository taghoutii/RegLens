import { useTexts } from "@/lib/i18n";
import type { Turn } from "@/lib/types";
import { AnswerText } from "./AnswerText";
import styles from "./Thread.module.css";
import ui from "./ui.module.css";

/**
 * The turns before the one on screen, oldest first: what a follow-up refers to, kept
 * visible so the question being read ("and the deadlines?") makes sense on its own.
 *
 * The answers are shown as text, not with working citations: the Sources panel holds the
 * current turn's sources only, so a chip here would open a card that is no longer there.
 * `AnswerText` is given no labels, which renders every "[S1]" as the plain text it is.
 */
export function Thread({ turns }: { turns: Turn[] }) {
  const t = useTexts();
  if (turns.length === 0) return null;
  return (
    <section className={styles.thread} aria-label={t.earlier}>
      <h2 className={ui.srOnly}>{t.earlier}</h2>
      {turns.map((turn, i) => (
        <article key={i} className={styles.turn}>
          <h3 className={styles.question}>{turn.question}</h3>
          <div className={styles.answer}>
            <AnswerText text={turn.answer} sources={[]} picked={null} onPick={() => {}} />
          </div>
        </article>
      ))}
    </section>
  );
}
