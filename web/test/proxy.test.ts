import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { proxy, sameOrigin } from "@/lib/proxy";

const config = { apiUrl: "http://api:8102", appToken: "secret", allowedHosts: ["localhost:3102"] };
const upstream = vi.fn<typeof fetch>(async () => Response.json({ ok: true }));

beforeEach(() => vi.stubGlobal("fetch", upstream));
afterEach(() => {
  vi.unstubAllGlobals();
  upstream.mockClear();
});

const request = (method: string, headers: Record<string, string> = {}) =>
  new Request("http://localhost:3102/api/runs", {
    method,
    headers: { host: "localhost:3102", ...headers },
    body: method === "POST" ? "{}" : undefined,
  });
const good = { origin: "http://localhost:3102", "content-type": "application/json" };
const sent = () => new Headers(upstream.mock.calls[0]?.[1]?.headers);

describe("sameOrigin", () => {
  it.each([
    [null, "localhost:3102"],
    ["null", "localhost:3102"],
    ["http://evil.example", "localhost:3102"],
    ["http://localhost:3000", "localhost:3102"],
  ])("refuses origin %s with host %s", (origin, host) => {
    expect(sameOrigin(origin, host)).toBe(false);
  });
});

describe("proxy", () => {
  // A name repointed at this machine: Origin and Host agree but the host is not ours.
  it.each(["GET", "POST"])("refuses an unknown host on %s", async (method) => {
    const rebound = { ...good, host: "evil.example:3102", origin: "http://evil.example:3102" };
    expect((await proxy(request(method, rebound), "runs", config)).status).toBe(403);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("adds the token to a same-origin JSON post", async () => {
    await proxy(request("POST", good), "runs", config);
    expect(upstream).toHaveBeenCalledWith("http://api:8102/api/runs", expect.anything());
    expect(sent().get("authorization")).toBe("Bearer secret");
  });

  it.each([
    [403, { ...good, origin: "http://evil.example" }],
    [415, { ...good, "content-type": "text/plain" }],
  ])("answers %s without calling the API", async (status, headers) => {
    expect((await proxy(request("POST", headers), "runs", config)).status).toBe(status);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("forwards only listed paths and methods", async () => {
    for (const path of ["healthz", "runs/../meta", "runs/a/decision", "runs/a%2fb", "docs"]) {
      expect((await proxy(request("GET"), path, config)).status).toBe(404);
    }
    expect((await proxy(request("POST", good), "meta", config)).status).toBe(404);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("sends Last-Event-ID but never the token on reads", async () => {
    await proxy(
      request("GET", { "last-event-id": "7", authorization: "Bearer x", cookie: "c=1" }),
      "runs/abc/events",
      config,
    );
    expect([...sent().keys()]).toEqual(["last-event-id"]);
  });
});
