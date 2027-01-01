const ID = "[a-z0-9-]{1,64}";

const ROUTES: Record<"GET" | "POST", RegExp[]> = {
  GET: [
    /^meta$/,
    /^fixtures$/,
    /^benchmarks$/,
    /^runs$/,
    new RegExp(`^runs/${ID}$`),
    new RegExp(`^runs/${ID}/events$`),
    new RegExp(`^runs/${ID}/export/(patch|pr)$`),
  ],
  POST: [/^runs$/, new RegExp(`^runs/${ID}/(decision|cancel)$`)],
};

const MAX_BODY_BYTES = 16 * 1024;

export interface ProxyConfig {
  apiUrl: string;
  appToken: string;
  /** Host headers this app answers API calls for. */
  allowedHosts: string[];
}

function refuse(status: number, detail: string): Response {
  return Response.json({ detail }, { status });
}

export function sameOrigin(origin: string | null, host: string | null): boolean {
  if (!origin || !host) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

export async function proxy(
  request: Request,
  path: string,
  config: ProxyConfig,
): Promise<Response> {
  const method = request.method === "POST" ? "POST" : "GET";
  if (!ROUTES[method].some((route) => route.test(path))) return refuse(404, "not found");

  // Reads are checked too: a site whose DNS name was repointed at this machine is
  // same-origin to the browser and could otherwise read every run.
  const host = request.headers.get("host");
  if (!host || !config.allowedHosts.includes(host)) return refuse(403, "unknown host");

  const headers = new Headers();
  let body: string | undefined;
  if (method === "POST") {
    const origin = request.headers.get("origin");
    if (!sameOrigin(origin, host)) {
      return refuse(403, "request did not come from this app");
    }
    const type = request.headers.get("content-type")?.split(";")[0]?.trim().toLowerCase();
    if (type !== "application/json") return refuse(415, "content type must be application/json");
    body = await request.text();
    if (Buffer.byteLength(body) > MAX_BODY_BYTES) return refuse(413, "request body too large");
    headers.set("content-type", "application/json");
    headers.set("authorization", `Bearer ${config.appToken}`);
  }
  const lastEventId = request.headers.get("last-event-id");
  if (lastEventId) headers.set("last-event-id", lastEventId);

  let upstream: Response;
  try {
    upstream = await fetch(`${config.apiUrl}/api/${path}`, {
      method,
      headers,
      body,
      cache: "no-store",
      redirect: "manual",
      // Ends the upstream request, event streams included, when the browser goes away.
      signal: request.signal,
    });
  } catch (error) {
    if (request.signal.aborted) return new Response(null, { status: 499 });
    console.error("API unreachable", error);
    return refuse(502, "The Docs Medic API is not reachable. Check that it is running.");
  }

  const contentType = upstream.headers.get("content-type") ?? "application/octet-stream";
  const out = new Headers({ "content-type": contentType, "cache-control": "no-store" });
  if (contentType.startsWith("text/event-stream")) {
    out.set("cache-control", "no-cache, no-transform");
    out.set("x-accel-buffering", "no");
  }
  return new Response(upstream.body, { status: upstream.status, headers: out });
}
