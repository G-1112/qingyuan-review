import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, clearSessionToken, setSessionToken } from "./api";

const memory = new Map<string, string>();
function stubStorage() {
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => memory.get(key) ?? null,
    setItem: (key: string, value: string) => memory.set(key, String(value)),
    removeItem: (key: string) => memory.delete(key),
    clear: () => memory.clear(),
  });
}
stubStorage();
beforeEach(stubStorage);

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  clearSessionToken();
  vi.unstubAllGlobals();
});

describe("api client", () => {
  it("attaches session token to requests", async () => {
    setSessionToken("tok-123");
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      expect(headers.get("X-Review-Session")).toBe("tok-123");
      return jsonResponse({ app: "清源审校" });
    });
    vi.stubGlobal("fetch", fetchMock);
    await api.meta();
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("maps FastAPI detail into ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ detail: "需要评审访问凭证" }, 401))
    );
    await expect(api.meta()).rejects.toMatchObject({
      status: 401,
      message: "需要评审访问凭证",
    });
  });

  it("supports caller abort without leaking a timeout error", async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async (_input: RequestInfo | URL, init?: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () =>
              reject(new DOMException("Aborted", "AbortError"))
            );
          })
      )
    );
    const pending = api.analyzeSample("S01", controller.signal);
    controller.abort();
    await expect(pending).rejects.toMatchObject({ status: 0 });
  });
});
