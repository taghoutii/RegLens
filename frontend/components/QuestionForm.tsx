import { type KeyboardEvent, type RefObject, type SubmitEvent, useState } from "react";
import { useTexts } from "@/lib/i18n";
import styles from "./QuestionForm.module.css";

interface Props {
  busy: boolean;
  inputRef: RefObject<HTMLTextAreaElement | null>;
  followUp: boolean; // an answer is on screen: the next question may refer back to it
  onAsk: (question: string) => void;
}

// The limits of the API (docs/api_contract.md).
const MIN_LENGTH = 3;
const MAX_LENGTH = 1000;

export function QuestionForm({ busy, inputRef, followUp, onAsk }: Props) {
  const t = useTexts();
  const [question, setQuestion] = useState("");
  const valid = question.trim().length >= MIN_LENGTH;

  const submit = (e: SubmitEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (busy || !valid) return;
    onAsk(question.trim());
    setQuestion("");
  };
  const keyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault(); // Enter sends, Shift+Enter starts a new line
    e.currentTarget.form?.requestSubmit();
  };

  return (
    <form className={styles.form} onSubmit={submit}>
      <label htmlFor="question">{t.askLabel}</label>
      <textarea
        id="question"
        ref={inputRef}
        rows={2}
        maxLength={MAX_LENGTH}
        placeholder={followUp ? t.followUpPlaceholder : t.placeholder}
        aria-describedby="question-hint"
        value={question}
        onChange={(e) => setQuestion(e.target.value)}
        onKeyDown={keyDown}
      />
      <div className={styles.actions}>
        <span id="question-hint">{t.hint}</span>
        <button type="submit" disabled={busy}>
          {t.ask}
        </button>
      </div>
    </form>
  );
}
