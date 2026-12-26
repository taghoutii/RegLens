import { afterEach, describe, expect, it, vi } from "vitest";
import { ask, INTERRUPTED, isReady, REJECTED, UNREACHABLE } from "@/lib/api";

const live = () => new AbortController().signal;
const reply = (body: string, status = 200) => vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status })));
async function collect(signal = live()) {
  const out = [];
  for await (const e of ask("When?", "fr", signal)) out.push(e);
  return out;
}
afterEach(() => vi.unstubAllGlobals());

describe("ask", () => {
  it("posts the question and gives the events", async () => {
    reply('event: status\ndata: {"stage":"retrieve"}\n\nevent: error\ndata: {"message":"Internal error."}\n\n');
    expect(await collect()).toEqual([
      { event: "status", data: { stage: "retrieve" } },
      { event: "error", data: { message: "Internal error." } },
    ]);
    const [url, init] = vi.mocked(fetch).mock.calls[0] ?? [];
    expect(url).toMatch(/\/api\/v1\/ask$/);
    expect(JSON.parse(String(init?.body))).toEqual({ question: "When?", language: "fr" });
  });

  it("reports a stream cut short, a refused request and a server that is down", async () => {
    reply('event: status\ndata: {"stage":"retrieve"}\n\n');
    expect((await collect()).at(-1)).toEqual({ event: "error", data: { message: INTERRUPTED } });
    reply("{}", 422);
    expect(await collect()).toEqual([{ event: "error", data: { message: REJECTED } }]);
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("failed"))));
    expect(await collect()).toEqual([{ event: "error", data: { message: UNREACHABLE } }]);
    expect(await isReady(live())).toBe(false);
  });

  it("stays silent when the question is abandoned", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new Error("aborted"))));
    expect(await collect(AbortSignal.abort())).toEqual([]);
  });
});
