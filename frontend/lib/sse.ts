/**
 * Server-sent events read from a fetch response. The browser's EventSource only sends GET
 * requests, and a question is a POST.
 *
 * The network cuts the stream anywhere: in the middle of an event, of a line, or of an
 * accented letter. The parser keeps what is not finished until the next piece arrives.
 */

interface SseMessage {
  event: string;
  data: string;
}

/** Returns a function that takes each piece of text and gives the events it completes. */
export function createSseParser(): (chunk: string) => SseMessage[] {
  let buffer = "";
  return (chunk) => {
    buffer += chunk;
    const blocks = buffer.split(/\r?\n\r?\n/); // a blank line ends an event
    buffer = blocks.pop() ?? "";
    return blocks.map(parseBlock).filter((m) => m !== null);
  };
}

function parseBlock(block: string): SseMessage | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split(/\r?\n/)) {
    const [, field, value] = /^(\w+): ?(.*)$/.exec(line) ?? [];
    if (field === "event") event = value ?? "";
    if (field === "data") data.push(value ?? "");
  }
  return data.length > 0 ? { event, data: data.join("\n") } : null;
}

/** The events of a response body, each as soon as it is complete. */
export async function* readSse(body: ReadableStream<Uint8Array>): AsyncGenerator<SseMessage> {
  const parse = createSseParser();
  const decoder = new TextDecoder(); // keeps a letter cut between two pieces
  const reader = body.getReader();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      yield* parse(decoder.decode(value, { stream: true }));
    }
  } finally {
    await reader.cancel().catch(() => undefined); // left early: close the connection
  }
}
