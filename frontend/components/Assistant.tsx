"use client";

import { useEffect, useReducer, useRef, useState } from "react";
import { ask, isReady, MAX_HISTORY_TURNS } from "@/lib/api";
import { EXAMPLES } from "@/lib/examples";
import { TEXTS, TextsProvider } from "@/lib/i18n";
import { announcement, EMPTY, reduce } from "@/lib/state";
import type { Language, Turn } from "@/lib/types";
import { Answer } from "./Answer";
import styles from "./Assistant.module.css";
import { Empty } from "./Empty";
import { ErrorState } from "./ErrorState";
import { Header } from "./Header";
import { QuestionForm } from "./QuestionForm";
import { Refusal } from "./Refusal";
import { Thread } from "./Thread";
import { Counted } from "./Counted";
import { cardId, Sources } from "./Sources";
import ui from "./ui.module.css";
import { Working } from "./Working";

const HEALTH_CHECK_MS = 30_000;

/** The whole screen. Everything is kept in memory: a reload starts from nothing. */
export function Assistant() {
  const [view, dispatch] = useReducer(reduce, EMPTY);
  // The turns before the one on screen. The answer being shown joins them when the next
  // question is asked, so nothing is ever rendered twice and `reduce` stays unchanged.
  const [turns, setTurns] = useState<Turn[]>([]);
  const [language, setLanguage] = useState<Language>("en");
  const [picked, setPicked] = useState<string | null>(null);
  const running = useRef<AbortController | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const ready = useServiceReady();
  const texts = TEXTS[language];

  useEffect(() => () => running.current?.abort(), []);
  useEffect(() => {
    document.documentElement.lang = language;
  }, [language]);

  const send = async (question: string, lang: Language) => {
    running.current?.abort();
    const controller = new AbortController();
    running.current = controller;
    setPicked(null);
    // Only an answer becomes history: a refusal or an error carries nothing the next
    // question could refer to, and would spend the budget the API allows for turns.
    const history =
      view.phase === "answered" ? [...turns, { question: view.question, answer: view.text }] : turns;
    setTurns(history);
    dispatch({ type: "ask", asked: { question, language: lang } });
    for await (const event of ask(question, lang, controller.signal, history.slice(-MAX_HISTORY_TURNS))) {
      if (controller.signal.aborted) return;
      dispatch({ type: "event", event });
    }
  };

  const startOver = () => {
    running.current?.abort();
    setPicked(null);
    setTurns([]);
    dispatch({ type: "reset" });
    input.current?.focus();
  };

  const showSource = (label: string) => {
    setPicked(label);
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    requestAnimationFrame(() => // once the card is open
      document
        .getElementById(cardId(label))
        ?.scrollIntoView({ block: "nearest", behavior: calm ? "auto" : "smooth" }),
    );
  };

  const answered = view.phase === "answered" || view.phase === "refused";
  // A count puts its evidence where the sources go: by design it has none of the latter.
  const counted = answered ? view.aggregation : undefined;
  const hasSources = answered && counted === undefined;
  return (
    <TextsProvider value={texts}>
      <Header
        ready={ready}
        language={language}
        onLanguage={setLanguage}
        onNew={startOver}
        inConversation={turns.length > 0}
      />
      <main className={styles.main}>
        <div role="status" className={ui.srOnly}>
          {announcement(view, texts)}
        </div>
        <section className={styles.column}>
          <Thread turns={turns} />
          {view.phase === "empty" && (
            <Empty
              examples={EXAMPLES[language]}
              onExample={(question) => void send(question, language)}
            />
          )}
          {view.phase === "working" && <Working {...view} />}
          {view.phase === "answered" && <Answer {...view} picked={picked} onPick={showSource} />}
          {view.phase === "refused" && <Refusal {...view} />}
          {view.phase === "error" && (
            <ErrorState
              {...view}
              onRetry={() => void send(view.question, view.language)}
            />
          )}
          <QuestionForm
            busy={view.phase === "working"}
            inputRef={input}
            followUp={turns.length > 0 || view.phase === "answered"}
            onAsk={(question) => void send(question, language)}
          />
        </section>
        {counted !== undefined ? (
          <Counted aggregation={counted} />
        ) : hasSources ? (
          <Sources sources={view.sources} picked={picked} onPick={setPicked} />
        ) : (
          <div className={styles.reserved} /> // keeps the first column in place
        )}
      </main>
    </TextsProvider>
  );
}

/** Whether the API is ready: null before the first answer, then checked regularly. */
function useServiceReady(): boolean | null {
  const [ready, setReady] = useState<boolean | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const check = async () => {
      const ok = await isReady(controller.signal);
      if (!controller.signal.aborted) setReady(ok);
    };
    void check();
    const timer = setInterval(() => void check(), HEALTH_CHECK_MS);
    return () => {
      clearInterval(timer);
      controller.abort();
    };
  }, []);
  return ready;
}
