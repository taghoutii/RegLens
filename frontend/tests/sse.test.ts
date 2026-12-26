import { describe, expect, it } from "vitest";
import { createSseParser, readSse } from "@/lib/sse";

const STREAM =
  'event: status\ndata: {"stage":"retrieve"}\n\n' +
  'event: answer\ndata: {"text":"Délai : 4 heures\\n"}\n\n' +
  'event: done\ndata: {"cache":"miss"}\n\n';
const EXPECTED = [
  { event: "status", data: '{"stage":"retrieve"}' },
  { event: "answer", data: '{"text":"Délai : 4 heures\\n"}' },
  { event: "done", data: '{"cache":"miss"}' },
];

describe("createSseParser", () => {
  it("reads several events from one piece", () => {
    expect(createSseParser()(STREAM)).toEqual(EXPECTED);
  });

  it("gives the same events wherever the stream is cut", () => {
    for (let cut = 0; cut <= STREAM.length; cut++) {
      const parse = createSseParser();
      expect([...parse(STREAM.slice(0, cut)), ...parse(STREAM.slice(cut))]).toEqual(EXPECTED);
    }
  });

  it("keeps an unfinished event until it is complete", () => {
    const parse = createSseParser();
    expect(parse('event: status\ndata: {"stage":')).toEqual([]);
    expect(parse('"generate"}\n')).toEqual([]);
    expect(parse("\n")).toEqual([{ event: "status", data: '{"stage":"generate"}' }]);
  });

  it("accepts CRLF, ignores comments and joins data lines", () => {
    expect(createSseParser()(": ping\r\n\r\ndata: a\r\ndata: b\r\n\r\n")).toEqual([
      { event: "message", data: "a\nb" },
    ]);
  });
});

describe("readSse", () => {
  it("decodes an accented letter cut between two network pieces", async () => {
    const bytes = new TextEncoder().encode(STREAM);
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const byte of bytes) controller.enqueue(new Uint8Array([byte]));
        controller.close();
      },
    });
    const out = [];
    for await (const message of readSse(body)) out.push(message);
    expect(out).toEqual(EXPECTED);
  });
});
