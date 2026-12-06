# BN-MOM-Tool (Bright Nexus Minutes of Meeting Generator)

Generate corporate **Bright Nexus Minutes of Meeting (MoM)** documents (`.docx`, print-ready A4 PDF view, `.md`, `.json`) from **meeting video/audio recordings** or **existing text/VTT/SRT transcripts**.

Runs on **port `8082`** by default (isolated `bn-mom-*` containers, `bn_mom_session` cookie, and dedicated Docker volumes) so it can coexist alongside `session-analyzer` (`8080`) and `mom-analyzer` (`8081`).

## Bright Nexus Template & Style Parity
- **Page Header & Footer (every page):**
  - Top-left `CONFIDENTIAL` classification + top-right **Bright Nexus** logo (built-in SVG/PNG emblem, or upload your official PNG/SVG logo in **Brand & Template Settings**).
  - Footer with `Minutes of Meeting | <Meeting Title>`, `Page X of Y` Word fields, company legal entity / registration / address / contact bar, and `BRIGHT NEXUS` / `www.brightnexus.com`.
- **Page 1 Metadata Grid:**
  - `Meeting Title`, `Meeting Date`, `Start Time`, `End Time`, `Prepared By`, `Recorded By`, `Ref. No.`, `Venue`, `Next Meeting Date`.
  - Grouped & numbered **Attendees** and **Absentees** (`Bright Nexus`, `<Client / Partner>`, `Internal / Others`).
- **Section `A. Meeting Notes`:**
  - Numbered `Discussion 1..N:` blocks, each with formal third-person `Conclusion:` bullets (`"Bright Nexus will..."`, `"<Client> confirmed that..."`) and a dedicated per-discussion table (`Action Items` | `PIC` | `Deadline` | `Status`).
  - Action items are normalized to Bright Nexus infinitive phrasing (`"To <verb>..."`) and consecutive items sharing `(PIC, Deadline, Status)` are cleanly grouped.
- **Section `B. Action Plan` & Closing Note:**
  - Structured follow-up block (or `N/A` table when none) plus formal meeting adjournment line.
- **Interactive Post-Generation MoM Editor:**
  - Review and edit any metadata field, grouped attendees, discussions, conclusions, PICs, deadlines, or statuses right in the browser and regenerate `.docx` / `.md` / A4 HTML in one click.

## Input Modes
1. **Video / Audio Upload** (`.mp4`, `.mkv`, `.webm`, `.mov`, `.avi`, `.mp3`, `.wav`, `.m4a`) — runs `extract -> faster-whisper -> sherpa-onnx diarization -> RapidOCR -> BN MoM LLM`.
2. **Transcript / Notes Upload or Paste** (`.txt`, `.vtt`, `.srt`, `.md` or paste directly in the UI) — skips ASR/OCR and formats directly into the Bright Nexus template in seconds.
3. **Server Inbox (`data/inbox/`)** — for large 1–4 hour recordings copied via `scp`.

## Quick Deploy (Docker)

```bash
cd BN-MOM-Tool
chmod +x setup.sh
./setup.sh
```

Or run locally with Python 3.10+:

```bash
pip install -r requirements.txt
DATA_DIR=./data uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8082
```

## Optional: Higher-Accuracy Cloud / Larger LLM
By default `BN-MOM-Tool` runs 100% locally with `OLLAMA_MODEL=qwen3:4b` (4 CPU / 8 GB RAM safe). To use a larger OpenAI-compatible endpoint for even sharper corporate wording, set in `.env`:

```env
LLM_PROVIDER=openai_compat
OPENAI_API_BASE=https://api.openai.com/v1
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o-mini
```
