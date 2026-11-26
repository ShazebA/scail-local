// Hosted demo mode (VITE_DEMO=1, e.g. on Vercel): there is no GPU backend, so the UI runs on
// real results generated locally and bundled in /public/demo. Anything that needs inference
// throws NEEDS_INSTALL, which the app turns into the "install it yourself" call to action.
export const DEMO = import.meta.env.VITE_DEMO === "1";
export const REPO_URL = "https://github.com/ShazebA/scail-local";
export class NeedsInstall extends Error {
  constructor(public action: string) { super(`NEEDS_INSTALL:${action}`); }
}

let jobsCache: any[] | null = null;
const json = (u: string) => fetch(u).then((r) => r.json());

export async function demoApi(path: string, opts?: RequestInit): Promise<any> {
  const method = (opts?.method || "GET").toUpperCase();
  if (method !== "GET") {
    const action = path.includes("cancel") ? "cancel" : path.includes("regenerate") ? "regenerate"
      : path.includes("generate") ? "generate" : "upload";
    throw new NeedsInstall(action);
  }
  if (path === "/api/presets") return json("/demo/presets.json");
  if (path === "/api/jobs") return (jobsCache ??= await json("/demo/jobs.json"));
  if (path.startsWith("/api/jobs/")) {
    const id = path.split("/")[3];
    return ((jobsCache ??= await json("/demo/jobs.json")) as any[]).find((j) => j.id === id);
  }
  if (path === "/api/health")
    return { comfy: true, demo: true, memory: { total_gb: 51.5, used_gb: 0, percent: 0, swap_used_gb: 0 },
             hardware: { chip: "Apple M5 Pro" }, queued: [] };
  throw new Error(`demo: no route for ${path}`);
}

export function demoFileUrl(id: string, name: string) {
  if (name === "source") return "/demo/source.mp4";
  if (name === "reference") return "/demo/reference.jpg";
  return `/demo/${id}/${name}`;
}
