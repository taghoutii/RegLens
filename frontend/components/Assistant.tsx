"use client";

import { useEffect, useReducer, useRef, useState } from "react";
import { ask, isReady } from "@/lib/api";
import { EXAMPLES } from "@/lib/examples";
import { TEXTS, TextsProvider } from "@/lib/i18n";
import { announcement, EMPTY, reduce } from "@/lib/state";
import type { Language } from "@/lib/types";
import { Answer } from "./Answer";
import styles from "./Assistant.module.css";
import { Empty } from "./Empty";
import { ErrorState } from "./ErrorState";
import { Header } from "./Header";
import { QuestionForm } from "./QuestionForm";
import { Refusal } from "./Refusal";
import { cardId, Sources } from "./Sources";
import ui from "./ui.module.css";
import { Working } from "./Working";

const HEALTH_CHECK_MS = 30_000;

/** The whole screen. Everything is kept in memory: a reload starts from nothing. */
export function Assistant() {
  const [view, dispatch] = useReducer(reduce, EMPTY);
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
    dispatch({ type: "ask", asked: { question, language: lang } });
    for await (const event of ask(question, lang, controller.signal)) {
      if (controller.signal.aborted) return;
      dispatch({ type: "event", event });
    }
  };

  const startOver = () => {
    running.current?.abort();
    setPicked(null);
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

  const hasSources = view.phase === "answered" || view.phase === "refused";
  return (
    <TextsProvider value={texts}>
      <Header ready={ready} language={language} onLanguage={setLanguage} onNew={startOver} />
      <main className={styles.main}>
        <div role="status" className={ui.srOnly}>
          {announcement(view, texts)}
        </div>
        <section className={styles.column}>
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
            onAsk={(question) => void send(question, language)}
          />
        </section>
        {hasSources ? (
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
