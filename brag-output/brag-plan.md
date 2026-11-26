# SCAIL Local — brag plan

**What it is:** A free app that replaces a person in any video with a character from one image (full body, not a face swap) and runs entirely on an Apple Silicon Mac.
**For:** Creators making animated or character-driven short-form video who don't want cloud credits or uploads.
**Sets it apart:** It's SCAIL‑2 14B running *locally* on Metal. It keeps the original motion, camera, background and audio. You pick the subject with plain text (SAM3).
**Most impressive claim:** A 14B video model doing full-body character replacement on a laptop, with no cloud involved.
**Visual hook:** The real dancer, wiped into the generated character mid-move.
**Real UI / flow:** Inputs (video + character) → "Person to replace" + blue mask preview → result side by side → presets → install.
**Tone:** `default` (punchy, playful, clean) in the app's own neo-brutalist look.
**Share caption:** "Swap anyone for anyone — full-body character replacement that runs on your Mac. Try the demo."

## Visual identity (copied from the app's `frontend/src/style.css`)
Orange #ef6b32 hero with a 36px ink grid at 7%, cream #fff6ec canvas, ink #020202, yellow #ffc700, green #5cf1a4, purple #86318d, blue #69d3fa. Clash Display (headings) + Archivo (body), self-hosted from `frontend/public/fonts`. 3px ink borders, 4–6px hard offset shadows, tilted "sticker" cards, the yellow tilted `.mark` highlight. All footage is the real generated output from this Mac. The sample dancer and character are Comfy‑Org/workflow_templates (MIT).

## Format / music
Landscape 1920×1080, 30fps, **20.0s**. Music is synthesized at **120 BPM** (0.5s per beat, 2s per bar, 10 bars) in A minor: a bouncy funk-pop groove with kick/snare/hat, sub bass, a plucky lead hook, a riser into the reveal, and a soft "thock" on cuts tuned to A. Every cut lands on a beat.

## Storyboard
| # | t (s) | Scene | On screen | Motion | Sound |
|---|---|---|---|---|---|
| 1 Hook | 0–2.5 | Swap | Orange grid. A big 9:16 card shows the **real dancer**. At 1.0s a yellow bar sweeps down the card and leaves the **generated character** behind, mid-move. Text left: "Same dance." (0.2s) then "New dancer." (1.2s) | Card pops in; wipe on beat 2; text slams | Kick + pluck in; whoosh on wipe |
| 2 Reveal | 2.5–6 | Title | Logo + **"Swap anyone / for anyone."** with the yellow tilted mark; kicker "SCAIL‑2 CHARACTER REPLACEMENT · 100% LOCAL"; stickers 9:16 / 14B · GGUF / Metal / SAM3 pop in on beats | Words stagger in; stickers bounce on beats | Full groove drops |
| 3 Highlight | 6–10 | Pick who | App card "02 Describe the swap": the "Person to replace" field types *the dancing woman*, then the **mask preview** (blue tint) and character mask cards slide in. Caption: "Type who to replace. It tracks them." | Typing, card slide-ins, tilted "Check the mask" tag | Soft ticks on keystrokes (in key) |
| 4 Highlight | 10–14 | Result | The real **side-by-side** (original \| generated) in a framed card. Chips pop one per beat: Motion ✓ Camera ✓ Background ✓ Audio ✓. Caption: "Everything stays. Except them." | Chip pops on beats | Snare fills |
| 5 Highlight | 14–17 | Local | Three preset cards (Draft / Balanced / High Quality), Balanced tilts as selected; pills "SCAIL‑2 14B · Apple Silicon · No cloud · Free". Caption: "Runs on your Mac. Not someone's GPU." | Cards drop in, select animation | Groove |
| 6 Outro | 17–20 | CTA | Logo, "Try the live demo", **scail-local.vercel.app** in a yellow button, "github.com/ShazebA/scail-local" beneath | Button press; hold to the end | Final hit, ring out |

Reading time check: the longest captions run 6–7 words for 4s, and the URLs hold for 3s.
