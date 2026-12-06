"""Import an existing text/VTT/SRT transcript into work_dir structures for direct BN MoM formatting."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

VTT_TIMING_RE = re.compile(
    r"(?P<start>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})\s*-->\s*(?P<end>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})"
)
BRACKET_SPEAKER_RE = re.compile(
    r"^\[(?P<start>\d{1,2}:\d{2}(?::\d{2})?)\s*(?:-\s*(?P<end>\d{1,2}:\d{2}(?::\d{2})?))?\]\s*(?P<speaker>[^:]{1,60}):\s*(?P<text>.+)$"
)
PLAIN_SPEAKER_RE = re.compile(r"^(?P<speaker>[A-Za-z][A-Za-z0-9 .()_-]{1,45}):\s+(?P<text>.+)$")


def _parse_ts_seconds(ts: str) -> float:
    clean = ts.replace(",", ".").strip()
    parts = clean.split(":")
    if len(parts) == 2:
        m, s = parts
        return int(m) * 60 + float(s)
    if len(parts) == 3:
        h, m, s = parts
        return int(h) * 3600 + int(m) * 60 + float(s)
    return 0.0


def _fmt_hhmmss(sec: float) -> str:
    total = max(0, int(sec))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def parse_transcript_content(raw_text: str) -> list[dict[str, Any]]:
    """Parse VTT, SRT, timestamped speaker logs, or plain paragraphs into segments."""
    lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    segments: list[dict[str, Any]] = []

    i = 0
    synthetic_sec = 0.0
    while i < len(lines):
        line = lines[i].strip()
        if not line or line.upper() == "WEBVTT" or line.isdigit():
            i += 1
            continue

        vtt_m = VTT_TIMING_RE.search(line)
        if vtt_m:
            start_s = _parse_ts_seconds(vtt_m.group("start"))
            end_s = _parse_ts_seconds(vtt_m.group("end"))
            i += 1
            cue_lines: list[str] = []
            while i < len(lines) and lines[i].strip():
                cue_lines.append(re.sub(r"<[^>]+>", "", lines[i].strip()))
                i += 1
            body = " ".join(cue_lines).strip()
            speaker = ""
            pm = PLAIN_SPEAKER_RE.match(body)
            if pm:
                speaker = pm.group("speaker").strip()
                body = pm.group("text").strip()
            if body:
                segments.append(
                    {
                        "start": start_s,
                        "end": max(start_s, end_s),
                        "start_str": _fmt_hhmmss(start_s),
                        "end_str": _fmt_hhmmss(max(start_s, end_s)),
                        "speaker": speaker,
                        "text": body,
                    }
                )
            continue

        bm = BRACKET_SPEAKER_RE.match(line)
        if bm:
            start_s = _parse_ts_seconds(bm.group("start"))
            end_s = _parse_ts_seconds(bm.group("end") or bm.group("start"))
            segments.append(
                {
                    "start": start_s,
                    "end": max(start_s, end_s),
                    "start_str": _fmt_hhmmss(start_s),
                    "end_str": _fmt_hhmmss(max(start_s, end_s)),
                    "speaker": bm.group("speaker").strip(),
                    "text": bm.group("text").strip(),
                }
            )
            synthetic_sec = max(synthetic_sec, end_s + 2.0)
            i += 1
            continue

        speaker = ""
        text = line
        pm = PLAIN_SPEAKER_RE.match(line)
        if pm:
            speaker = pm.group("speaker").strip()
            text = pm.group("text").strip()

        start_s = synthetic_sec
        end_s = start_s + max(4.0, min(30.0, len(text.split()) * 0.45))
        synthetic_sec = end_s + 1.0
        segments.append(
            {
                "start": start_s,
                "end": end_s,
                "start_str": _fmt_hhmmss(start_s),
                "end_str": _fmt_hhmmss(end_s),
                "speaker": speaker,
                "text": text,
            }
        )
        i += 1

    return segments


def import_transcript_file(source_path: Path, work_dir: Path) -> None:
    raw = source_path.read_text(encoding="utf-8", errors="replace")
    segments = parse_transcript_content(raw)
    duration_sec = segments[-1]["end"] if segments else 0.0
    duration_str = _fmt_hhmmss(duration_sec)

    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "manifest.json").write_text(
        json.dumps(
            {
                "has_audio": bool(segments),
                "duration_sec": duration_sec,
                "duration_str": duration_str,
                "source_type": "transcript",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (work_dir / "transcript.json").write_text(
        json.dumps({"language": "text", "segments": segments}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (work_dir / "ocr.json").write_text(json.dumps({"frames": []}, indent=2), encoding="utf-8")

    txt_lines = [
        f"[{s['start_str']} - {s['end_str']}] "
        + (f"{s['speaker']}: " if s.get("speaker") else "")
        + s["text"]
        for s in segments
    ]
    (work_dir / "transcript.txt").write_text("\n".join(txt_lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Import text/VTT/SRT transcript into BN-MOM-Tool work_dir.")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    args = parser.parse_args()
    import_transcript_file(args.source, args.work_dir)


if __name__ == "__main__":
    main()
