import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";
import { DEMO, REPO_URL, NeedsInstall, demoApi, demoFileUrl } from "./demo";

type Job = {
  id: string; created: number; status: string; stage: string; message: string; mode: string;
  settings: Record<string, any>; progress: Record<string, any>; error?: string; started?: number; finished?: number;
  updated?: number; state: Record<string, any>; files: string[]; segments_done: number; queue_position?: number | null; parent?: string;
};
type Preset = { label: string; description: string; settings: Record<string, any> };
type Health = { comfy: boolean; memory: { total_gb: number; used_gb: number; percent: number; swap_used_gb: number };
  hardware?: any; current_job?: string | null; queued: string[] };

const RUNNING = new Set(["queued", "preparing", "tracking", "generating", "decoding", "postprocessing"]);
const STAGE_LABEL: Record<string, string> = {
  new: "New", queued: "Queued", preparing: "Preparing input", tracking: "Tracking subject", mask_ready: "Mask ready",
  generating: "Generating segment", decoding: "Decoding video", postprocessing: "Post-processing",
  completed: "Completed", failed: "Failed", cancelled: "Cancelled", interrupted: "Interrupted",
};

const api = async (path: string, opts?: RequestInit) => {
  if (DEMO) return demoApi(path, opts);
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error((await r.text()) || r.statusText);
  return r.json();
};
const fileUrl = (id: string, name: string, v?: number) =>
  DEMO ? demoFileUrl(id, name) + (v ? `?v=${v}` : "") : `/api/jobs/${id}/file/${name}${v ? `?v=${v}` : ""}`;
const dl = (url: string) => (DEMO ? url.replace(/\?.*$/, "") : url + (url.includes("?") ? "&" : "?") + "download=true");

const ACTION_COPY: Record<string, string> = {
  generate: "Generating runs SCAIL‑2 14B on your own GPU.",
  upload: "Tracking and generating run SCAIL‑2 14B on your own GPU.",
  regenerate: "Re‑rolling a seed runs SCAIL‑2 14B on your own GPU.",
  cancel: "Jobs run on your own GPU.",
  explore: "You've seen what it makes.",
};

function CopyLine({ cmd }: { cmd: string }) {
  const [ok, setOk] = useState(false);
  return (
    <div className="cmd"><code>{cmd}</code>
      <button onClick={() => { navigator.clipboard?.writeText(cmd).then(() => { setOk(true); setTimeout(() => setOk(false), 1200); }).catch(() => {}); }}>{ok ? "Copied" : "Copy"}</button>
    </div>
  );
}

function InstallModal({ reason, onClose }: { reason: string; onClose: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="cta-title" onClick={(e) => e.stopPropagation()}>
        <button className="close" onClick={onClose} aria-label="Close">×</button>
        <span className="tag">This is a live demo</span>
        <h3 id="cta-title">Run it on <span className="mark sm">your Mac.</span></h3>
        <p>{ACTION_COPY[reason] || ACTION_COPY.explore} Install SCAIL Local and swap anyone for anyone. It's free, and it all runs locally.</p>
        <ol className="steps">
          <li><CopyLine cmd={`git clone ${REPO_URL}`} /></li>
          <li><CopyLine cmd="cd scail-local && ./scripts/install.sh" /></li>
          <li><CopyLine cmd="./scripts/start.sh" /></li>
        </ol>
        <ul className="reqs">
          <li>Apple Silicon Mac</li><li>48 GB memory recommended (tested)</li><li>~30 GB free disk</li><li>Homebrew</li>
        </ul>
        <div className="modal-actions">
          <a className="btn primary" href={REPO_URL} target="_blank" rel="noreferrer">View on GitHub →</a>
          <button className="btn" onClick={onClose}>Keep exploring</button>
        </div>
      </div>
    </div>
  );
}
const fmtTime = (s?: number) => (s == null ? "–" : s < 60 ? `${s.toFixed(0)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`);

const DEFAULT_PROMPT =
  "A sophisticated hand-drawn vintage cartoon gentleman wearing an elegant cream ski suit and dark sunglasses, skiing down a snowy alpine mountain. The illustrated character follows the original person's movements and interacts naturally with the existing environment. Preserve the original mountain scenery, camera movement, perspective and lighting.";

function Drop({ label, accept, file, onFile, kind }: { label: string; accept: string; file: File | null; onFile: (f: File) => void; kind: "video" | "image" }) {
  const [over, setOver] = useState(false);
  const url = useMemo(() => (file ? URL.createObjectURL(file) : null), [file]);
  const input = useRef<HTMLInputElement>(null);
  return (
    <div className={`drop ${over ? "over" : ""} ${file ? "has" : ""}`}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (f) onFile(f); }}
      onClick={() => input.current?.click()}>
      <input ref={input} type="file" accept={accept} hidden onChange={(e) => e.target.files?.[0] && onFile(e.target.files[0])} />
      {url ? (kind === "video" ? <video src={url} muted loop autoPlay playsInline /> : <img src={url} className="checker" />)
        : <div className="drop-hint"><div className="drop-icon">{kind === "video" ? "▶" : "☺"}</div><b>{label}</b><small>drag & drop or click</small></div>}
      {file && <div className="drop-name">{file.name}</div>}
    </div>
  );
}

function Num({ label, value, onChange, step = 1, min, max, hint }: { label: string; value: any; onChange: (v: any) => void; step?: number; min?: number; max?: number; hint?: string }) {
  return (
    <label className="field"><span>{label}{hint && <i title={hint}>?</i>}</span>
      <input type="number" step={step} min={min} max={max} value={value ?? ""} placeholder="auto"
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))} />
    </label>
  );
}

function App() {
  const [presets, setPresets] = useState<Record<string, Preset>>({});
  const [recommended, setRecommended] = useState("draft");
  const [preset, setPreset] = useState("draft");
  const [video, setVideo] = useState<File | null>(null);
  const [ref, setRef] = useState<File | null>(null);
  const [prompt, setPrompt] = useState(DEFAULT_PROMPT);
  const [neg, setNeg] = useState("");
  const [subject, setSubject] = useState("person");
  const [refSubject, setRefSubject] = useState("character");
  const [adv, setAdv] = useState<Record<string, any>>({});
  const [showAdv, setShowAdv] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [audioOn, setAudioOn] = useState(true);
  const [view, setView] = useState<"result" | "compare">("result");
  const [cta, setCta] = useState<string | null>(null);
  const [nudge, setNudge] = useState(false);
  const clicks = useRef(0);
  const ctaShown = useRef(false);
  const openCta = (reason: string) => { ctaShown.current = true; setNudge(false); setCta(reason); };

  // Demo: after a few interactions, nudge visitors toward installing (once), without blocking them.
  useEffect(() => {
    if (!DEMO) return;
    const onClick = (e: MouseEvent) => {
      if ((e.target as HTMLElement).closest(".modal, .nudge")) return;
      clicks.current += 1;
      if (clicks.current === 4 && !ctaShown.current) setNudge(true);
      if (clicks.current === 9 && !ctaShown.current) openCta("explore");
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, []);

  useEffect(() => {
    api("/api/presets").then((p) => { setPresets(p.presets); setRecommended(p.recommended); setPreset(p.recommended); }).catch((e) => setErr(String(e)));
    if (DEMO) api("/api/jobs").then((js) => js[0] && loadJob(js[0]));
  }, []);
  const refresh = useCallback(() => {
    if (DEMO && jobs.length) return;
    api("/api/jobs").then(setJobs).catch(() => {});
    api("/api/health").then(setHealth).catch(() => setHealth(null));
  }, []);
  useEffect(() => { refresh(); if (DEMO) return; const t = setInterval(refresh, 1500); return () => clearInterval(t); }, [refresh]);

  const job = jobs.find((j) => j.id === active) || null;
  const anyRunning = jobs.some((j) => RUNNING.has(j.status));
  const ps = presets[preset]?.settings || {};
  const val = (k: string) => (k in adv ? adv[k] : ps[k]);
  const setA = (k: string) => (v: any) => setAdv((a) => ({ ...a, [k]: v }));

  const settingsPayload = () => ({ prompt, negative_prompt: neg, subject, ref_subject: refSubject, ...adv });

  const submit = async (mode: "mask" | "full") => {
    setErr("");
    if (DEMO) return openCta(mode === "full" ? "generate" : "upload");
    if (!video || !ref) return setErr("Add a source video and a reference character image.");
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("video", video); fd.append("reference", ref);
      fd.append("preset", preset); fd.append("mode", mode);
      fd.append("settings", JSON.stringify(settingsPayload()));
      const r = await api("/api/jobs", { method: "POST", body: fd });
      setActive(r.id); refresh();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const act = async (path: string, body?: any) => {
    setErr("");
    try {
      const r = await api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
      if (r.id) setActive(r.id);
      refresh();
    } catch (e: any) { if (e instanceof NeedsInstall) openCta(e.action); else setErr(e.message); }
  };
  const loadJob = (j: Job) => {
    setActive(j.id);
    setPrompt(j.settings.prompt || ""); setNeg(j.settings.negative_prompt || "");
    setSubject(j.settings.subject || "person"); setRefSubject(j.settings.ref_subject || "character");
    if (j.settings.preset) setPreset(j.settings.preset);
  };

  const v = job?.finished || job?.updated;
  const prog = job?.progress || {};
  const elapsed = job && RUNNING.has(job.status) && job.started ? (Date.now() / 1000 - job.started) : prog.elapsed;
  const hasOut = job?.files.includes("output.mp4");

  const PRESET_TINT: Record<string, string> = { draft: "t-green", balanced: "t-yellow", high: "t-purple" };
  const PRESET_EMOJI: Record<string, string> = { draft: "Fast", balanced: "Best value", high: "Max detail" };

  return (
    <div className="app">
      <header className="top">
        <div className="brand">
          <span className="logo" aria-hidden><i /><i /></span>
          <b>SCAIL&nbsp;Local</b>
        </div>
        <nav className="sys">
          {DEMO ? <>
            <span className="pill ok"><span className="led" />Live demo · results made on an M5 Pro</span>
            <button className="btn primary small" onClick={() => openCta("explore")}>Install free →</button>
          </> : <>
            <span className={`pill ${health?.comfy ? "ok" : "bad"}`}><span className="led" />ComfyUI {health?.comfy ? "online" : "offline"}</span>
            {health && <span className="pill">RAM {health.memory.used_gb}/{health.memory.total_gb} GB</span>}
            {health && <span className="pill">Swap {health.memory.swap_used_gb} GB</span>}
          </>}
          {!DEMO && health?.hardware?.chip && <span className="pill dark">{health.hardware.chip}</span>}
        </nav>
      </header>

      <section className="hero">
        <div className="hero-inner">
          <div>
            <h1>Swap anyone<br />for <span className="mark">anyone.</span></h1>
            <p className="kicker">SCAIL‑2 character replacement · 100% local</p>
            <p className="lede">Drop in a clip and a character. The person you pick is replaced head‑to‑toe while the motion, camera, background and audio stay put. All on your Mac, no cloud.</p>
            {DEMO && <div className="hero-cta"><button className="btn primary" onClick={() => openCta("explore")}>Run it on your Mac →</button><a className="btn" href={REPO_URL} target="_blank" rel="noreferrer">GitHub</a></div>}
          </div>
          <div className="stickers" aria-hidden>
            <span className="sticker s1 t-yellow">9:16</span>
            <span className="sticker s2 t-green">14B · GGUF</span>
            <span className="sticker s3 t-purple">Metal</span>
            <span className="sticker s4 t-blue">SAM3</span>
          </div>
        </div>
      </section>

      <main>
        <section className="col inputs">
          <div className="card">
            <h2><span className="num">01</span>Drop your footage</h2>
            <div className="drops">
              <Drop label="Source video" accept="video/*,.mov,.mkv" file={video} onFile={setVideo} kind="video" />
              <Drop label="Character" accept="image/png,image/jpeg,image/webp" file={ref} onFile={setRef} kind="image" />
            </div>
          </div>

          <div className="card">
            <h2><span className="num">02</span>Describe the swap</h2>
            <label className="field wide"><span>Prompt — how the final video should look</span>
              <textarea rows={5} value={prompt} onChange={(e) => setPrompt(e.target.value)} /></label>
            <div className="row2">
              <label className="field"><span>Person to replace<i title="SAM3 text query on the source video, e.g. 'the man wearing a black ski jacket'">?</i></span>
                <input value={subject} onChange={(e) => setSubject(e.target.value)} placeholder="the man in the black ski jacket" /></label>
              <label className="field"><span>Character is<i title="SAM3 text query on the reference image">?</i></span>
                <input value={refSubject} onChange={(e) => setRefSubject(e.target.value)} placeholder="cartoon character" /></label>
            </div>
          </div>

          <div className="card">
            <h2><span className="num">03</span>Pick a speed</h2>
            <div className="presets">
              {Object.entries(presets).map(([k, p]) => (
                <button key={k} className={`preset ${PRESET_TINT[k] || "t-yellow"} ${preset === k ? "on" : ""}`} onClick={() => { setPreset(k); setAdv({}); }}>
                  {k === recommended && <em>Recommended</em>}
                  <b>{p.label}</b>
                  <span className="res">{p.settings.width}×{p.settings.height}</span>
                  <small>{PRESET_EMOJI[k] || ""} · {p.settings.frames} frames/segment</small>
                </button>
              ))}
            </div>

            <button className="link" onClick={() => setShowAdv((s) => !s)}>{showAdv ? "− Hide" : "+ Show"} advanced settings</button>
            {showAdv && (
              <div className="adv">
                <label className="field wide"><span>Negative prompt</span><input value={neg} onChange={(e) => setNeg(e.target.value)} /></label>
                <div className="group wide">Generation</div>
                <Num label="Width" value={val("width")} onChange={setA("width")} step={32} hint="multiple of 32" />
                <Num label="Height" value={val("height")} onChange={setA("height")} step={32} hint="multiple of 32" />
                <Num label="Frames / segment" value={val("frames")} onChange={setA("frames")} step={4} min={5} hint="4n+1; official 81" />
                <Num label="Segment overlap" value={val("overlap")} onChange={setA("overlap")} hint="official 5" />
                <Num label="Seed" value={val("seed") ?? 1} onChange={setA("seed")} />
                <Num label="Steps" value={val("steps")} onChange={setA("steps")} hint="blank = 6 turbo / 40 standard" />
                <Num label="CFG" value={val("cfg")} onChange={setA("cfg")} step={0.1} hint="blank = 1 turbo / 5 standard" />
                <Num label="Pose strength" value={val("pose_strength")} onChange={setA("pose_strength")} step={0.05} />
                <Num label="Pose start" value={val("pose_start")} onChange={setA("pose_start")} step={0.05} />
                <Num label="Pose end" value={val("pose_end")} onChange={setA("pose_end")} step={0.05} />
                <Num label="Distill LoRA" value={val("distill_lora_strength")} onChange={setA("distill_lora_strength")} step={0.05} />
                <Num label="DPO LoRA" value={val("dpo_lora_strength")} onChange={setA("dpo_lora_strength")} step={0.05} />
                <Num label="Relight LoRA" value={val("relight_lora_strength")} onChange={setA("relight_lora_strength")} step={0.05} hint="0 = off. Not in the official graph; tested once at 0.5" />
                <div className="group wide">Subject tracking</div>
                <Num label="Detect threshold" value={val("threshold") ?? 0.5} onChange={setA("threshold")} step={0.05} />
                <Num label="Max tracked people" value={val("max_objects") ?? 1} onChange={setA("max_objects")} hint="1 = only the best match" />
                <label className="field"><span>Person indices<i title="Comma list after left-to-right sort, e.g. '1' = second person from the left. Blank = all tracked.">?</i></span>
                  <input value={val("object_indices") ?? ""} onChange={(e) => setA("object_indices")(e.target.value)} /></label>
                <Num label="Mask dilation px" value={val("mask_dilate") ?? 0} onChange={setA("mask_dilate")} />
                <Num label="Detect every N frames" value={val("detect_interval") ?? 1} onChange={setA("detect_interval")} min={1} />
                <Num label="Composite feather px" value={val("feather") ?? 6} onChange={setA("feather")} hint="edge softness when restoring the background" />
                <Num label="Composite grow px" value={val("composite_grow") ?? 8} onChange={setA("composite_grow")} hint="extra margin kept around the character" />
                <div className="group wide">Clip</div>
                <Num label="Start (s)" value={val("start") ?? 0} onChange={setA("start")} step={0.1} />
                <Num label="Duration (s)" value={val("duration")} onChange={setA("duration")} step={0.1} hint="blank = whole video" />
                <Num label="Max FPS" value={val("max_fps")} onChange={setA("max_fps")} />
                <label className="field"><span>Aspect</span>
                  <select value={val("aspect") ?? "9:16"} onChange={(e) => setA("aspect")(e.target.value)}>
                    <option value="9:16">9:16 vertical (crop)</option><option value="source">Match source orientation</option></select></label>
                <label className="field"><span>Fit</span>
                  <select value={val("fit") ?? "crop"} onChange={(e) => setA("fit")(e.target.value)}>
                    <option value="crop">Center crop</option><option value="pad">Letterbox</option></select></label>
                <div className="group wide">Options</div>
                <div className="checks wide">
                  <label className="check"><input type="checkbox" checked={val("turbo") ?? true} onChange={(e) => setA("turbo")(e.target.checked)} /> Turbo (LightX2V)</label>
                  <label className="check"><input type="checkbox" checked={val("replace_mode") ?? true} onChange={(e) => setA("replace_mode")(e.target.checked)} /> Replacement mode</label>
                  <label className="check"><input type="checkbox" checked={val("color_match") ?? true} onChange={(e) => setA("color_match")(e.target.checked)} /> Segment colour match</label>
                  <label className="check"><input type="checkbox" checked={val("tiled_vae") ?? false} onChange={(e) => setA("tiled_vae")(e.target.checked)} /> Tiled VAE decode</label>
                  <label className="check"><input type="checkbox" checked={val("composite_background") ?? false} onChange={(e) => setA("composite_background")(e.target.checked)} /> Restore background</label>
                  <label className="check"><input type="checkbox" checked={val("split_shots") ?? true} onChange={(e) => setA("split_shots")(e.target.checked)} /> Split at scene cuts</label>
                  <label className="check"><input type="checkbox" checked={val("keep_audio") ?? true} onChange={(e) => setA("keep_audio")(e.target.checked)} /> Keep original audio</label>
                  <label className="check"><input type="checkbox" checked={!!val("post")?.deflicker} onChange={(e) => setA("post")({ ...(val("post") || {}), deflicker: e.target.checked })} /> Deflicker</label>
                  <label className="check"><input type="checkbox" checked={!!val("post")?.interpolate_fps} onChange={(e) => setA("post")({ ...(val("post") || {}), interpolate_fps: e.target.checked ? 48 : null })} /> Interpolate → 48 fps</label>
                  <label className="check"><input type="checkbox" checked={!!val("post")?.upscale} onChange={(e) => setA("post")({ ...(val("post") || {}), upscale: e.target.checked ? 2 : null })} /> Upscale 2×</label>
                </div>
              </div>
            )}
          </div>

          {err && <div className="error">{err}</div>}
          <div className="actions">
            <button className="btn" disabled={busy || (!DEMO && (!video || !ref))} onClick={() => submit("mask")}>Preview mask</button>
            <button className="btn primary" disabled={busy || (!DEMO && (!video || !ref))} onClick={() => submit("full")}>Generate →</button>
          </div>
          {anyRunning && <p className="note">One job runs at a time to protect unified memory — new jobs queue up.</p>}
        </section>

        <section className="col output">
          <div className="card stage">
            {!job && (
              <div className="empty">
                <div className="empty-art" aria-hidden><span className="t-yellow" /><span className="t-green" /><span className="t-purple" /></div>
                <h3>Nothing on the stage yet</h3>
                <p>Upload a video and a character, preview the mask, then hit Generate.</p>
              </div>
            )}
            {job && (
              <>
                <div className="jobhead">
                  <div className="jobtitle">
                    <span className={`status s-${job.status}`}>{STAGE_LABEL[job.status] || job.status}</span>
                    <code>{job.id}</code>
                  </div>
                  <div className="jobbtns">
                    {RUNNING.has(job.status) && <button className="btn danger" onClick={() => act(`/api/jobs/${job.id}/cancel`)}>Cancel</button>}
                    {job.status === "mask_ready" && <>
                      <button className="btn" onClick={() => act(`/api/jobs/${job.id}/generate`, { mode: "mask", settings: { subject, ref_subject: refSubject, ...adv } })}>Re-track</button>
                      <button className="btn primary" onClick={() => act(`/api/jobs/${job.id}/generate`, { mode: "full", preset, settings: settingsPayload() })}>Generate →</button>
                    </>}
                    {["failed", "cancelled", "interrupted"].includes(job.status) && <button className="btn primary" onClick={() => act(`/api/jobs/${job.id}/generate`, { mode: "full" })}>Resume</button>}
                    {job.status === "completed" && <button className="btn" onClick={() => act(`/api/jobs/${job.id}/regenerate`, { settings: { seed: Math.floor(Math.random() * 1e9) } })}>New seed ↻</button>}
                  </div>
                </div>

                <div className="progress">
                  <div className="msg">{job.message}</div>
                  {prog.steps && <div className="bar"><div style={{ width: `${(100 * prog.step) / prog.steps}%` }} /></div>}
                  <div className="meta">
                    {prog.segments && <span>Segment <b>{prog.segment}/{prog.segments}</b></span>}
                    {prog.steps && <span>Step <b>{prog.step}/{prog.steps}</b></span>}
                    {job.state?.plan && <span>Saved <b>{job.segments_done}/{job.state.plan.length}</b></span>}
                    <span>Elapsed <b>{fmtTime(elapsed)}</b></span>
                    {prog.memory && <span className={prog.memory.pressure >= 4 ? "hot" : ""}>Peak RAM <b>{prog.memory.used_gb} GB</b>{prog.memory.pressure >= 4 ? " · critical" : prog.memory.pressure >= 2 ? " · pressure" : ""}</span>}
                    {job.queue_position && <span>Queue <b>#{job.queue_position}</b></span>}
                    {job.state?.scene_cuts?.length > 0 && <span>{job.state.scene_cuts.length} scene cut(s) · {job.settings.split_shots === false ? "not split" : "shots split"}</span>}
                  </div>
                  {job.status === "failed" && job.error && <details className="trace"><summary>Error details</summary><pre>{job.error}</pre></details>}
                </div>

                {hasOut && (
                  <div className="result">
                    <div className="tabs">
                      <div className="seg">
                        <button className={view === "result" ? "on" : ""} onClick={() => setView("result")}>Result</button>
                        <button className={view === "compare" ? "on" : ""} onClick={() => setView("compare")}>Side by side</button>
                      </div>
                      <label className="check"><input type="checkbox" checked={audioOn} onChange={(e) => setAudioOn(e.target.checked)} /> Original audio</label>
                      <a className="btn primary small" download={DEMO ? `scail-${job.id}.mp4` : undefined} href={dl(fileUrl(job.id, audioOn || !job.files.includes("output_silent.mp4") ? "output.mp4" : "output_silent.mp4"))}>Download MP4 ↓</a>
                    </div>
                    {view === "result"
                      ? <div className="pair"><figure><video key={`o${v}`} src={fileUrl(job.id, "source")} controls muted loop playsInline /><figcaption>Original</figcaption></figure>
                        <figure className="hl"><video key={`r${v}${audioOn}`} src={fileUrl(job.id, audioOn ? "output.mp4" : (job.files.includes("output_silent.mp4") ? "output_silent.mp4" : "output.mp4"), v)} controls loop playsInline autoPlay muted={!audioOn} /><figcaption>Generated</figcaption></figure></div>
                      : <figure><video className="wide" key={`c${v}`} src={fileUrl(job.id, "comparison.mp4", v)} controls loop playsInline autoPlay muted /></figure>}
                  </div>
                )}

                {job.files.includes("mask_preview.mp4") && (
                  <div className="maskrow">
                    <figure><video key={`m${job.state?.track_key}`} src={fileUrl(job.id, "mask_preview.mp4", job.state?.track_key ? 1 : 0) + `&k=${job.state?.track_key}`} controls loop muted autoPlay playsInline /><figcaption>Subject mask</figcaption></figure>
                    {job.files.includes("refmask.png") && <figure><img src={fileUrl(job.id, "refmask.png") + `?k=${job.state?.track_key}`} /><figcaption>Character mask</figcaption></figure>}
                    <div className="maskinfo">
                      <span className="tag">Check the mask</span>
                      {job.state?.mask_empty_frames > 0 && <div className="warn">No subject found in {job.state.mask_empty_frames} sampled frames — try a different description.</div>}
                      <p><b>Blue</b> = the person being replaced. Wrong person? Change “Person to replace” (or Advanced → person indices) and hit Re-track.</p>
                    </div>
                  </div>
                )}

                <details className="settings"><summary>Generation settings</summary>
                  <pre>{JSON.stringify({ ...job.settings, resolved: { width: job.state?.width, height: job.state?.height, fps: job.state?.fps, segments: job.state?.plan?.length, segment_seconds: job.state?.segment_times } }, null, 2)}</pre></details>
              </>
            )}
          </div>
        </section>

        <aside className="col history">
          <div className="card">
            <h2><span className="num">✦</span>History</h2>
            {jobs.length === 0 && <p className="note">No jobs yet.</p>}
            <div className="hist-list">
              {jobs.map((j) => (
                <button key={j.id} className={`hist ${j.id === active ? "on" : ""}`} onClick={() => loadJob(j)}>
                  <span className={`dot s-${j.status}`} />
                  <div><b>{(j.settings.prompt || "").slice(0, 52) || j.id}</b>
                    <small>{new Date(j.created * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })} · {presets[j.settings.preset]?.label || j.settings.preset} · {STAGE_LABEL[j.status] || j.status}</small></div>
                </button>
              ))}
            </div>
          </div>
        </aside>
      </main>
      <footer>{DEMO ? <>Demo results generated locally on an M5 Pro · sample clip & character from Comfy‑Org/workflow_templates (MIT) · <a href={REPO_URL}>source on GitHub</a></> : "Runs entirely on this Mac · ComfyUI + SCAIL‑2 · nothing leaves localhost"}</footer>
      {nudge && !cta && (
        <div className="nudge" role="status">
          <span><b>Liking it?</b> Make your own swaps — it's free and runs on your Mac.</span>
          <button className="btn primary small" onClick={() => openCta("explore")}>Install it →</button>
          <button className="x" aria-label="Dismiss" onClick={() => { setNudge(false); ctaShown.current = true; }}>×</button>
        </div>
      )}
      {cta && <InstallModal reason={cta} onClose={() => setCta(null)} />}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
