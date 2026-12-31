import { TEXTS } from "./i18n";
import { readSse } from "./sse";
import type { AskEvent, Language, Turn } from "./types";

const API = `${process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000"}/api/v1`;

/** As many earlier turns as the API accepts (MAX_HISTORY_TURNS in reglens/api/schemas.py);
 * more is a 422, so the caller sends the last ones. */
export const MAX_HISTORY_TURNS = 4;

// In English like the messages of the API; the interface translates them all in one place.
export const { unreachable: UNREACHABLE, interrupted: INTERRUPTED, rejected: REJECTED } = TEXTS.en;

const failure = (message: string): AskEvent => ({ event: "error", data: { message } });

/**
 * One question, as the events of the API. Every failure (network, HTTP status, stream cut
 * short) comes out as an `error` event, so the interface has a single error path. Stops
 * silently when `signal` is aborted.
 *
 * `history` carries the earlier turns of the conversation, oldest first, so that a
 * follow-up ("and the deadlines?") is understood. The question being asked is never in it.
 */
export async function* ask(
  question: string,
  language: Language,
  signal: AbortSignal,
  history: Turn[] = [],
): AsyncGenerator<AskEvent> {
  let connected = false;
  try {
    const response = await fetch(`${API}/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(
        history.length ? { question, language, history } : { question, language },
      ),
      signal,
    });
    if (!response.ok || !response.body) {
      yield failure(response.status === 422 ? REJECTED : UNREACHABLE);
      return;
    }
    connected = true;
    for await (const message of readSse(response.body)) {
      const event = { event: message.event, data: JSON.parse(message.data) } as AskEvent;
      yield event;
      if (event.event === "done" || event.event === "error") return;
    }
  } catch {
    // reported below
  }
  if (!signal.aborted) yield failure(connected ? INTERRUPTED : UNREACHABLE);
}

/** True when the API answers and is ready (Qdrant and the models). */
export async function isReady(signal: AbortSignal): Promise<boolean> {
  try {
    return (await fetch(`${API}/health`, { cache: "no-store", signal })).ok;
  } catch {
    return false;
  }
}
