"""Stage 4: Merge meeting transcript + slide OCR, extract Bright Nexus MoM via LLM, and render DOCX/HTML/MD."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from app.brand import load_brand_profile
from app.pipeline.render_bn import (
    normalize_bn_mom,
    render_bn_a4_html,
    render_bn_docx,
    render_bn_markdown,
)

CHUNK_SCHEMA = {
    "type": "object",
    "properties": {
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start_time": {"type": "string"},
                    "end_time": {"type": "string"},
                    "topic": {"type": "string"},
                    "discussion_points": {"type": "array", "items": {"type": "string"}},
                    "decisions": {"type": "array", "items": {"type": "string"}},
                    "action_items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string"},
                                "pic": {"type": "string"},
                                "deadline": {"type": "string"},
                                "status": {"type": "string"},
                            },
                            "required": ["action", "pic", "deadline", "status"],
                        },
                    },
                    "evidence_frame": {"type": "string"},
                },
                "required": [
                    "start_time",
                    "end_time",
                    "topic",
                    "discussion_points",
                    "decisions",
                    "action_items",
                ],
            },
        },
        "participants_mentioned": {"type": "array", "items": {"type": "string"}},
        "chunk_carryover_summary": {"type": "string"},
    },
    "required": ["topics", "participants_mentioned", "chunk_carryover_summary"],
}

BN_MOM_SCHEMA = {
    "type": "object",
    "properties": {
        "discussions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "conclusions": {"type": "array", "items": {"type": "string"}},
                    "action_items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string"},
                                "pic": {"type": "string"},
                                "deadline": {"type": "string"},
                                "status": {"type": "string"},
                            },
                            "required": ["action", "pic", "deadline", "status"],
                        },
                    },
                    "start_time": {"type": "string"},
                    "end_time": {"type": "string"},
                    "evidence_frame": {"type": "string"},
                },
                "required": ["title", "conclusions", "action_items"],
            },
        },
        "action_plan": {
            "type": "object",
            "properties": {
                "discussion": {"type": "string"},
                "conclusions": {"type": "array", "items": {"type": "string"}},
                "action_items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string"},
                            "pic": {"type": "string"},
                            "deadline": {"type": "string"},
                            "status": {"type": "string"},
                        },
                        "required": ["action", "pic", "deadline", "status"],
                    },
                },
            },
            "required": ["discussion", "conclusions", "action_items"],
        },
        "attendees_detected": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["discussions", "action_plan", "attendees_detected"],
}


def build_timeline_entries(transcript_data: dict[str, Any], ocr_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Merge speech segments and slide/screen OCR deltas into a single chronological timeline."""
    entries: list[dict[str, Any]] = []

    for seg in transcript_data.get("segments", []):
        entries.append(
            {
                "kind": "speech",
                "ts": float(seg["start"]),
                "ts_str": seg["start_str"],
                "end_str": seg["end_str"],
                "speaker": seg.get("speaker", ""),
                "text": seg["text"],
            }
        )

    for frame in ocr_data.get("frames", []):
        delta = frame.get("delta_lines") or []
        visual_only = bool(frame.get("visual_change_no_text"))
        if not delta and not visual_only and frame.get("index", 0) != 1:
            continue
        entries.append(
            {
                "kind": "screen",
                "ts": float(frame["timestamp_sec"]),
                "ts_str": frame["timestamp_str"],
                "image_file": frame["image_file"],
                "window_header": frame.get("window_header", ""),
                "delta_lines": delta,
                "visual_change_no_text": visual_only,
            }
        )

    entries.sort(key=lambda e: (e["ts"], 0 if e["kind"] == "screen" else 1))
    return entries


def format_timeline_entry(entry: dict[str, Any]) -> str:
    if entry["kind"] == "speech":
        spk = (entry.get("speaker") or "").strip()
        if spk:
            return f"[{entry['ts_str']}-{entry['end_str']}] SPEECH ({spk}): {entry['text']}"
        return f"[{entry['ts_str']}-{entry['end_str']}] SPEECH: {entry['text']}"

    lines = [f"[{entry['ts_str']}] SLIDE_OR_SCREEN: {entry['image_file']}"]
    if entry.get("window_header"):
        lines.append(f"[{entry['ts_str']}] WINDOW_TITLE: {entry['window_header']}")
    if entry.get("delta_lines"):
        body = "\n  ".join(entry["delta_lines"])
        lines.append(f"[{entry['ts_str']}] SCREEN_TEXT:\n  {body}")
    elif entry.get("visual_change_no_text"):
        lines.append(f"[{entry['ts_str']}] VISUAL_CHANGE: Slide/diagram changed without new OCR text")
    return "\n".join(lines)


def chunk_timeline_entries(entries: list[dict[str, Any]], max_chars: int = 4800) -> list[str]:
    """Group formatted timeline entries into prompt-sized chunks."""
    chunks: list[str] = []
    current_blocks: list[str] = []
    current_len = 0

    for entry in entries:
        block = format_timeline_entry(entry)
        block_len = len(block) + 2
        if current_blocks and current_len + block_len > max_chars:
            chunks.append("\n\n".join(current_blocks))
            current_blocks = [block]
            current_len = block_len
        else:
            current_blocks.append(block)
            current_len += block_len

    if current_blocks:
        chunks.append("\n\n".join(current_blocks))
    return chunks


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
    cleaned = re.sub(r"^```json\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(0))


def call_llm_json(
    *,
    llm_provider: str,
    ollama_url: str,
    model: str,
    prompt: str,
    schema: dict[str, Any],
    num_ctx: int = 4096,
    cpu_threads: int = 4,
    keep_alive: str | int = "60s",
    openai_api_base: str = "",
    openai_api_key: str = "",
    openai_model: str = "",
) -> dict[str, Any]:
    if llm_provider == "openai_compat" and openai_api_base:
        import httpx

        headers = {"Content-Type": "application/json"}
        if openai_api_key:
            headers["Authorization"] = f"Bearer {openai_api_key}"
        payload = {
            "model": openai_model or model,
            "messages": [
                {
                    "role": "system",
                    "content": "Return ONLY valid JSON matching the requested schema.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }
        with httpx.Client(timeout=180.0) as client:
            resp = client.post(f"{openai_api_base}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            return _extract_json_object(content)

    import httpx

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "think": False,
        "stream": False,
        "format": schema,
        "keep_alive": keep_alive,
        "options": {
            "temperature": 0.1,
            "num_ctx": num_ctx,
            "num_thread": cpu_threads,
        },
    }
    with httpx.Client(timeout=300.0) as client:
        resp = client.post(f"{ollama_url}/api/chat", json=payload)
        resp.raise_for_status()
        data = resp.json()
        content = data.get("message", {}).get("content", "")
        return _extract_json_object(content)


def _format_meeting_context(metadata: dict[str, Any]) -> str:
    lines: list[str] = []
    for key, label in (
        ("meeting_title", "Meeting Title"),
        ("meeting_date", "Meeting Date"),
        ("client_org", "Client / Partner Organization"),
        ("venue", "Venue"),
        ("bn_attendees", "Bright Nexus Attendees"),
        ("client_attendees", "Client Attendees"),
        ("internal_attendees", "Internal Attendees"),
        ("attendees", "All Known Attendees"),
        ("agenda", "Agenda / Reference Terms"),
    ):
        val = str(metadata.get(key) or "").strip()
        if val:
            lines.append(f"{label}: {val}")
    return "\n".join(lines) if lines else "No pre-supplied metadata."


def summarize_chunk(
    chunk_text: str,
    prev_summary: str,
    metadata: dict[str, Any],
    llm_cfg: dict[str, Any],
) -> dict[str, Any]:
    meta_block = _format_meeting_context(metadata)
    client_org = (metadata.get("client_org") or "").strip() or "Client"
    prompt = (
        "You are an executive project secretary at Bright Nexus preparing formal Minutes of Meeting (MoM).\n"
        f"Meeting Metadata:\n{meta_block}\n\n"
        f"Previous Discussion Context: {prev_summary or 'Meeting start'}\n\n"
        "Extract each distinct topic discussed in this segment, its conclusions/decisions, and its action items.\n"
        "Strict Bright Nexus wording & accuracy rules:\n"
        "1. ONLY include facts, decisions, dates, numbers, and names explicitly supported by SPEECH or SCREEN_TEXT.\n"
        f"2. Write conclusions in formal third-person corporate style naming 'Bright Nexus', '{client_org}', or specific people (never 'we' or 'I').\n"
        "3. Every action item MUST start with 'To <verb>...' (e.g., 'To follow up with...', 'To prepare and share...', 'To confirm...').\n"
        "4. Set pic to 'BN (<Name>)', '<Client> (<Name>)', 'All', or 'TBC' if unstated. Set deadline to 'TBC' if unstated.\n"
        "5. Set status to 'Completed' if already done during/before the meeting, 'In Progress' if ongoing, 'Pending' if awaiting start, or 'KIV'.\n"
        "6. Include the nearest relevant SLIDE_OR_SCREEN filename as evidence_frame if applicable.\n"
        "7. If the segment is pure small talk or silence with no substance, return an empty topics list.\n\n"
        f"Timeline:\n{chunk_text}"
    )
    try:
        res = call_llm_json(
            llm_provider=llm_cfg["llm_provider"],
            ollama_url=llm_cfg["ollama_url"],
            model=llm_cfg["model"],
            prompt=prompt,
            schema=CHUNK_SCHEMA,
            num_ctx=llm_cfg["num_ctx"],
            cpu_threads=llm_cfg["cpu_threads"],
            keep_alive="60s",
            openai_api_base=llm_cfg["openai_api_base"],
            openai_api_key=llm_cfg["openai_api_key"],
            openai_model=llm_cfg["openai_model"],
        )
        res["chunk_error"] = None
        return res
    except Exception as exc:
        return {
            "topics": [
                {
                    "start_time": "?",
                    "end_time": "?",
                    "topic": "Chunk Extraction Warning",
                    "discussion_points": [
                        f"Automatic LLM extraction failed for this segment ({exc}). Raw excerpt: {chunk_text[:350]}"
                    ],
                    "decisions": [],
                    "action_items": [],
                    "evidence_frame": "",
                }
            ],
            "participants_mentioned": [],
            "chunk_carryover_summary": prev_summary,
            "chunk_error": str(exc),
        }


def generate_bn_mom_summary(
    topics: list[dict[str, Any]],
    mentioned_names: list[str],
    metadata: dict[str, Any],
    llm_cfg: dict[str, Any],
) -> dict[str, Any]:
    if not topics:
        return {
            "discussions": [
                {
                    "title": "General Session Summary",
                    "conclusions": ["No substantive meeting discussion or slide content was detected."],
                    "action_items": [{"action": "N/A", "pic": "N/A", "deadline": "N/A", "status": "N/A"}],
                }
            ],
            "action_plan": {
                "discussion": "N/A",
                "conclusions": ["N/A"],
                "action_items": [{"action": "N/A", "pic": "N/A", "deadline": "N/A", "status": "N/A"}],
            },
            "attendees_detected": mentioned_names,
        }

    condensed_lines: list[str] = []
    for t in topics[:100]:
        pts = "; ".join(t.get("discussion_points") or [])
        decs = "; ".join(t.get("decisions") or []) or "none"
        acts = "; ".join(
            f"{a.get('action')} (PIC: {a.get('pic')}, Deadline: {a.get('deadline')}, Status: {a.get('status')})"
            for a in (t.get("action_items") or [])
        ) or "none"
        frame = t.get("evidence_frame") or ""
        condensed_lines.append(
            f"- [{t.get('start_time')}-{t.get('end_time')}] {t.get('topic')}"
            + (f" [Frame: {frame}]" if frame else "")
            + f"\n  Points: {pts}\n  Decisions: {decs}\n  Actions: {acts}"
        )

    meta_block = _format_meeting_context(metadata)
    client_org = (metadata.get("client_org") or "").strip() or "Client"
    names_str = ", ".join(sorted(set(mentioned_names))) or "None detected"
    prompt = (
        "You are an executive secretary compiling formal Bright Nexus Minutes of Meeting (MoM).\n"
        f"Meeting Metadata:\n{meta_block}\n"
        f"Names Mentioned/Visible: {names_str}\n\n"
        "Synthesize the chronological topic extractions below into Bright Nexus MoM format:\n"
        "- Group related segments into clean numbered `discussions` (each with `title`, `conclusions`, and `action_items`).\n"
        "- `title`: concise corporate topic heading (e.g., 'Contractual, Commercial & Licensing Follow-Up').\n"
        "- `conclusions`: formal third-person bullet sentences stating what was briefed, confirmed, or agreed.\n"
        f"  Example: 'Bright Nexus will deploy the updated build to UAT and notify {client_org} upon completion.'\n"
        "- `action_items`: each item MUST start with 'To <verb>...' (infinitive corporate MoM style).\n"
        "  Example: 'To follow up with Client on the pending firewall approval.'\n"
        "- `pic`: e.g. 'BN (Eren)', 'Client (Gojo)', 'All', or 'TBC'.\n"
        "- `deadline`: e.g. 'May 15, 2026' or 'TBC'.\n"
        "- `status`: 'Completed', 'In Progress', 'Pending', or 'KIV'.\n"
        "- `action_plan` (Section B): cross-cutting next-meeting or executive follow-up; if none, set discussion='N/A', conclusions=['N/A'], action_items=[].\n\n"
        "Extracted Topics:\n" + "\n".join(condensed_lines)
    )
    try:
        return call_llm_json(
            llm_provider=llm_cfg["llm_provider"],
            ollama_url=llm_cfg["ollama_url"],
            model=llm_cfg["model"],
            prompt=prompt,
            schema=BN_MOM_SCHEMA,
            num_ctx=llm_cfg["num_ctx"],
            cpu_threads=llm_cfg["cpu_threads"],
            keep_alive=0,
            openai_api_base=llm_cfg["openai_api_base"],
            openai_api_key=llm_cfg["openai_api_key"],
            openai_model=llm_cfg["openai_model"],
        )
    except Exception:
        fallback_discussions: list[dict[str, Any]] = []
        for t in topics:
            concs = list(t.get("decisions") or []) or list(t.get("discussion_points") or [])[:4]
            acts = list(t.get("action_items") or [])
            fallback_discussions.append(
                {
                    "title": t.get("topic") or "Discussion",
                    "conclusions": concs,
                    "action_items": acts,
                    "start_time": t.get("start_time", ""),
                    "end_time": t.get("end_time", ""),
                    "evidence_frame": t.get("evidence_frame", ""),
                }
            )
        return {
            "discussions": fallback_discussions,
            "action_plan": {
                "discussion": "N/A",
                "conclusions": ["N/A"],
                "action_items": [],
            },
            "attendees_detected": mentioned_names,
        }


def write_all_mom_outputs(
    *,
    report_dir: Path,
    job_id: str,
    bn_mom: dict[str, Any],
    brand_dir: Path,
    transcript_segments: list[dict[str, Any]],
    visual_flags: list[dict[str, Any]],
    warning_banner: str = "",
) -> dict[str, Path]:
    """Write mom.json, mom.md, mom.html, and mom.docx (if python-docx is installed)."""
    brand = load_brand_profile(brand_dir)
    report_dir.mkdir(parents=True, exist_ok=True)

    md_text = render_bn_markdown(bn_mom, brand)
    html_text = render_bn_a4_html(
        job_id=job_id,
        bn_mom=bn_mom,
        brand=brand,
        brand_dir=brand_dir,
        transcript_segments=transcript_segments,
        visual_flags=visual_flags,
        warning_banner=warning_banner,
    )

    md_path = report_dir / "mom.md"
    html_path = report_dir / "mom.html"
    json_path = report_dir / "mom.json"
    docx_path = report_dir / "mom.docx"

    md_path.write_text(md_text, encoding="utf-8")
    html_path.write_text(html_text, encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {
                "bn_mom": bn_mom,
                "transcript_segments": transcript_segments,
                "visual_flags": visual_flags,
                "warning_banner": warning_banner,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    outputs = {"md": md_path, "html": html_path, "json": json_path}
    try:
        render_bn_docx(bn_mom, brand, brand_dir, docx_path)
        outputs["docx"] = docx_path
    except ImportError:
        pass
    return outputs


def run_summarization(
    work_dir: Path,
    report_dir: Path,
    brand_dir: Path,
    job_id: str,
    video_name: str,
    llm_cfg: dict[str, Any],
    metadata: dict[str, Any],
) -> dict[str, Path]:
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    transcript = json.loads((work_dir / "transcript.json").read_text(encoding="utf-8"))
    ocr = json.loads((work_dir / "ocr.json").read_text(encoding="utf-8"))

    if not metadata.get("meeting_title"):
        metadata["meeting_title"] = Path(video_name).stem

    entries = build_timeline_entries(transcript, ocr)
    chunks = chunk_timeline_entries(entries, max_chars=4800)

    all_topics: list[dict[str, Any]] = []
    mentioned_names: list[str] = []
    carryover = ""
    chunk_errors: list[str] = []
    for i, chunk in enumerate(chunks, 1):
        print(f"[summarize] Processing BN MoM chunk {i}/{len(chunks)}")
        res = summarize_chunk(chunk, carryover, metadata, llm_cfg)
        all_topics.extend(res.get("topics") or [])
        mentioned_names.extend(res.get("participants_mentioned") or [])
        carryover = res.get("chunk_carryover_summary") or carryover
        if res.get("chunk_error"):
            chunk_errors.append(str(res["chunk_error"]))

    if chunks and len(chunk_errors) == len(chunks):
        raise RuntimeError(f"LLM MoM summarization failed for all {len(chunks)} chunk(s): {chunk_errors[0]}")

    warning_banner = ""
    if chunk_errors:
        warning_banner = (
            f"{len(chunk_errors)} of {len(chunks)} timeline chunk(s) failed LLM extraction "
            "and fell back to raw excerpts."
        )

    raw_mom = generate_bn_mom_summary(all_topics, mentioned_names, metadata, llm_cfg)
    brand = load_brand_profile(brand_dir)
    detected = sorted(set(mentioned_names + list(raw_mom.get("attendees_detected") or [])))
    bn_mom = normalize_bn_mom(raw_mom, metadata, brand, detected_attendees=detected)

    visual_flags = [f for f in ocr.get("frames", []) if f.get("visual_change_no_text")]
    transcript_segments = transcript.get("segments") or []

    outputs = write_all_mom_outputs(
        report_dir=report_dir,
        job_id=job_id,
        bn_mom=bn_mom,
        brand_dir=brand_dir,
        transcript_segments=transcript_segments,
        visual_flags=visual_flags,
        warning_banner=warning_banner,
    )

    (report_dir / "summary_status.json").write_text(
        json.dumps(
            {
                "total_chunks": len(chunks),
                "failed_chunks": len(chunk_errors),
                "errors": chunk_errors,
                "duration_str": manifest.get("duration_str", ""),
                "has_audio": bool(manifest.get("has_audio")),
                "language": str(transcript.get("language") or "unknown"),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[summarize] Generated BN MoM with {len(bn_mom['discussions'])} discussions")
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize meeting timeline into Bright Nexus MoM outputs.")
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--report-dir", required=True, type=Path)
    parser.add_argument("--brand-dir", required=True, type=Path)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--video-name", required=True)
    parser.add_argument("--llm-provider", default="ollama")
    parser.add_argument("--ollama-url", default="http://ollama:11434")
    parser.add_argument("--model", default="qwen3:4b")
    parser.add_argument("--num-ctx", type=int, default=4096)
    parser.add_argument("--cpu-threads", type=int, default=4)
    parser.add_argument("--openai-api-base", default="")
    parser.add_argument("--openai-api-key", default="")
    parser.add_argument("--openai-model", default="")
    parser.add_argument("--metadata-json", required=True, type=Path)
    args = parser.parse_args()

    metadata = json.loads(args.metadata_json.read_text(encoding="utf-8"))
    llm_cfg = {
        "llm_provider": args.llm_provider,
        "ollama_url": args.ollama_url,
        "model": args.model,
        "num_ctx": args.num_ctx,
        "cpu_threads": args.cpu_threads,
        "openai_api_base": args.openai_api_base,
        "openai_api_key": args.openai_api_key,
        "openai_model": args.openai_model,
    }
    run_summarization(
        work_dir=args.work_dir,
        report_dir=args.report_dir,
        brand_dir=args.brand_dir,
        job_id=args.job_id,
        video_name=args.video_name,
        llm_cfg=llm_cfg,
        metadata=metadata,
    )


if __name__ == "__main__":
    main()
