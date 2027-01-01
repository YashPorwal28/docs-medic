import { proxy } from "@/lib/proxy";

export const dynamic = "force-dynamic";

async function handle(request: Request, { params }: { params: Promise<{ path: string[] }> }) {
  const { path } = await params;
  return proxy(request, path.join("/"), {
    apiUrl: process.env.API_URL ?? "http://127.0.0.1:8102",
    appToken: process.env.APP_TOKEN ?? "",
    allowedHosts: (process.env.ALLOWED_HOSTS ?? "localhost:3102,127.0.0.1:3102").split(","),
  });
}

export const GET = handle;
export const POST = handle;
