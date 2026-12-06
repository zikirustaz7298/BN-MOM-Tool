"""Render Bright Nexus Minutes of Meeting into JSON-normalized structures, Markdown, A4 HTML, and DOCX."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from app.brand import BrandProfile, generate_default_logo_png, get_logo_data_uri, get_logo_path

CANONICAL_STATUSES = {
    "completed": "Completed",
    "done": "Completed",
    "closed": "Completed",
    "resolved": "Completed",
    "in progress": "In Progress",
    "in-progress": "In Progress",
    "ongoing": "In Progress",
    "wip": "In Progress",
    "active": "In Progress",
    "pending": "Pending",
    "open": "Pending",
    "todo": "Pending",
    "tbd": "Pending",
    "tbc": "Pending",
    "kiv": "KIV",
    "on hold": "KIV",
    "n/a": "N/A",
    "na": "N/A",
}

ACTION_VERB_STARTERS = {
    "address", "advise", "align", "allocate", "analyze", "analyse", "arrange",
    "assess", "assist", "attach", "audit", "build", "check", "circulate",
    "clarify", "clean", "close", "collect", "communicate", "complete", "conduct",
    "confirm", "consolidate", "consult", "contact", "continue", "coordinate",
    "create", "define", "deliver", "deploy", "design", "develop", "discuss",
    "distribute", "document", "draft", "email", "engage", "ensure", "escalate",
    "evaluate", "examine", "expedite", "explain", "export", "facilitate",
    "finalize", "finalise", "fix", "follow", "gather", "generate", "grant",
    "handover", "highlight", "host", "identify", "implement", "inform",
    "initiate", "inspect", "install", "integrate", "investigate", "invite",
    "issue", "keep", "liaise", "list", "log", "maintain", "make", "manage",
    "map", "measure", "meet", "migrate", "monitor", "notify", "obtain",
    "organize", "organise", "outline", "oversee", "perform", "plan",
    "prepare", "present", "prioritize", "proceed", "process", "produce",
    "propose", "provide", "publish", "reach", "recheck", "recommend",
    "record", "rectify", "refine", "register", "release", "remind", "remove",
    "reopen", "replace", "report", "request", "require", "resolve", "respond",
    "restart", "restore", "retest", "review", "revise", "run", "schedule",
    "secure", "send", "set", "setup", "share", "sign", "start", "submit",
    "suggest", "summarize", "summarise", "support", "sync", "take", "test",
    "track", "train", "transfer", "troubleshoot", "update", "upgrade",
    "upload", "validate", "verify", "walk", "work", "write",
}


def parse_people_list(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    seen: set[str] = set()
    people: list[str] = []
    for part in re.split(r"[,;\n]+", raw):
        clean = re.sub(r"^\s*\d+\.\s*", "", part).strip()
        clean = " ".join(clean.split())
        if clean and clean.lower() not in {"n/a", "none", "-"} and clean.lower() not in seen:
            seen.add(clean.lower())
            people.append(clean)
    return people


def normalize_status(raw: str) -> str:
    clean = " ".join(str(raw or "").split()).strip()
    if not clean:
        return "In Progress"
    mapped = CANONICAL_STATUSES.get(clean.lower())
    if mapped:
        return mapped
    return clean.title() if len(clean) <= 24 else "In Progress"


def normalize_deadline(raw: str) -> str:
    clean = " ".join(str(raw or "").split()).strip()
    if not clean or clean.lower() in {"tbd", "unknown", "none", "unassigned", "-"}:
        return "TBC"
    return clean


def normalize_pic(raw: str) -> str:
    clean = " ".join(str(raw or "").split()).strip()
    if not clean or clean.lower() in {"unassigned", "unknown", "none", "-"}:
        return "TBC"
    return clean


def format_action_sentence(raw: str) -> str:
    """Ensure Bright Nexus infinitive phrasing ('To <verb>...') and trailing punctuation."""
    text = " ".join(str(raw or "").split()).strip().lstrip("•-*").strip()
    if not text or text.lower() in {"n/a", "none", "-"}:
        return "N/A"

    if not re.match(r"^to\s+", text, flags=re.IGNORECASE):
        # Handle patterns like "BN to follow up..." or "Client to confirm..."
        actor_to = re.match(r"^([A-Za-z0-9 &/()._-]{2,40}?)\s+to\s+([a-zA-Z].+)$", text)
        if actor_to:
            text = f"To {actor_to.group(2)}"
        else:
            first_word = re.split(r"\s+", text, maxsplit=1)[0].strip(",.:;").lower()
            if first_word in ACTION_VERB_STARTERS:
                text = "To " + text[0].lower() + text[1:]
            else:
                text = "To follow up on: " + text[0].lower() + text[1:] if len(text) > 1 else f"To {text}"
    else:
        # Normalize capitalization: "To <lowercase verb>..."
        rest = re.sub(r"^to\s+", "", text, flags=re.IGNORECASE).strip()
        if rest:
            if len(rest) > 1 and not rest[:2].isupper():
                rest = rest[0].lower() + rest[1:]
            text = f"To {rest}"

    if not text.endswith((".", "!", "?")):
        text += "."
    return text


def format_conclusion_sentence(raw: str) -> str:
    text = " ".join(str(raw or "").split()).strip().lstrip("•-*").strip()
    if not text or text.lower() in {"n/a", "none", "-"}:
        return "N/A"
    text = text[0].upper() + text[1:]
    if not text.endswith((".", "!", "?")):
        text += "."
    return text


def build_attendee_groups(
    metadata: dict[str, Any],
    detected_attendees: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build grouped Attendees and Absentees blocks matching the Bright Nexus Page 1 table."""
    client_label = (metadata.get("client_org") or "").strip() or "Client"
    bn_list = parse_people_list(metadata.get("bn_attendees", ""))
    client_list = parse_people_list(metadata.get("client_attendees", ""))
    internal_list = parse_people_list(metadata.get("internal_attendees", ""))

    # Merge any unassigned/detected attendees that aren't already in a group
    already = {p.lower() for p in (bn_list + client_list + internal_list)}
    extra_pool = parse_people_list(metadata.get("attendees", ""))
    for name in detected_attendees or []:
        clean = " ".join(str(name).split()).strip()
        if clean and clean.lower() not in already:
            extra_pool.append(clean)
            already.add(clean.lower())

    extra_unique: list[str] = []
    seen_extra: set[str] = set()
    for p in extra_pool:
        if p.lower() not in {x.lower() for x in (bn_list + client_list + internal_list)} and p.lower() not in seen_extra:
            seen_extra.add(p.lower())
            extra_unique.append(p)

    # Distribute prefixed items if present, otherwise place in Internal / Attendees
    for p in extra_unique:
        low = p.lower()
        if low.startswith(("bn:", "bn -", "bright nexus:")):
            bn_list.append(re.sub(r"^(bn|bright nexus)\s*[:\-]\s*", "", p, flags=re.IGNORECASE).strip())
        elif low.startswith(("client:", f"{client_label.lower()}:")):
            client_list.append(re.sub(r"^[^:]+:\s*", "", p).strip())
        else:
            internal_list.append(p)

    attendees_groups: list[dict[str, Any]] = []
    if bn_list or not (client_list or internal_list):
        attendees_groups.append({"group": "Bright Nexus", "members": bn_list})
    if client_list or (metadata.get("client_org") or "").strip():
        attendees_groups.append({"group": client_label, "members": client_list})
    if internal_list:
        attendees_groups.append({"group": "Internal / Others", "members": internal_list})

    raw_abs = parse_people_list(metadata.get("absentees", ""))
    abs_bn: list[str] = []
    abs_client: list[str] = []
    abs_internal: list[str] = []
    for p in raw_abs:
        low = p.lower()
        if low.startswith(("bn:", "bn -", "bright nexus:")):
            abs_bn.append(re.sub(r"^(bn|bright nexus)\s*[:\-]\s*", "", p, flags=re.IGNORECASE).strip())
        elif low.startswith(("client:", f"{client_label.lower()}:")):
            abs_client.append(re.sub(r"^[^:]+:\s*", "", p).strip())
        else:
            abs_internal.append(p)

    absentees_groups: list[dict[str, Any]] = []
    if abs_bn or abs_client or abs_internal:
        if abs_bn:
            absentees_groups.append({"group": "Bright Nexus", "members": abs_bn})
        if abs_client:
            absentees_groups.append({"group": client_label, "members": abs_client})
        if abs_internal:
            absentees_groups.append({"group": "Others", "members": abs_internal})
    else:
        absentees_groups = [
            {"group": "Bright Nexus", "members": []},
            {"group": client_label, "members": []},
        ]

    return attendees_groups, absentees_groups


def normalize_bn_mom(
    raw_mom: dict[str, Any],
    metadata: dict[str, Any],
    brand: BrandProfile,
    detected_attendees: list[str] | None = None,
) -> dict[str, Any]:
    """Normalize LLM or user-edited MoM payload into canonical Bright Nexus structure."""
    meta_in = dict(metadata)
    if isinstance(raw_mom.get("metadata"), dict):
        for k, v in raw_mom["metadata"].items():
            if k not in meta_in or not meta_in[k]:
                meta_in[k] = v

    if isinstance(raw_mom.get("metadata"), dict) and raw_mom["metadata"].get("attendees_groups"):
        att_groups = raw_mom["metadata"]["attendees_groups"]
        abs_groups = raw_mom["metadata"].get("absentees_groups") or []
    else:
        att_groups, abs_groups = build_attendee_groups(meta_in, detected_attendees)

    discussions_out: list[dict[str, Any]] = []
    for idx, d in enumerate(raw_mom.get("discussions") or [], 1):
        title = " ".join(str(d.get("title") or f"Discussion {idx}").split()).strip()
        raw_concs = [format_conclusion_sentence(c) for c in (d.get("conclusions") or []) if str(c).strip()]
        conclusions = [c for c in raw_concs if c != "N/A"] or ["Noted for record."]

        actions_out: list[dict[str, str]] = []
        for act in d.get("action_items") or []:
            action_txt = format_action_sentence(act.get("action") or act.get("task") or "")
            if action_txt == "N/A":
                continue
            actions_out.append(
                {
                    "action": action_txt,
                    "pic": normalize_pic(act.get("pic") or act.get("owner") or ""),
                    "deadline": normalize_deadline(act.get("deadline") or act.get("due_date") or ""),
                    "status": normalize_status(act.get("status") or ""),
                }
            )
        if not actions_out:
            actions_out = [{"action": "N/A", "pic": "N/A", "deadline": "N/A", "status": "N/A"}]

        discussions_out.append(
            {
                "number": idx,
                "title": title,
                "conclusions": conclusions,
                "action_items": actions_out,
                "start_time": str(d.get("start_time") or "").strip(),
                "end_time": str(d.get("end_time") or "").strip(),
                "evidence_frame": str(d.get("evidence_frame") or "").strip(),
            }
        )

    ap_in = raw_mom.get("action_plan") or {}
    ap_discussion = " ".join(str(ap_in.get("discussion") or "N/A").split()).strip() or "N/A"
    ap_conclusions = [
        format_conclusion_sentence(c) for c in (ap_in.get("conclusions") or []) if str(c).strip()
    ]
    if not ap_conclusions:
        ap_conclusions = ["N/A"]

    ap_actions: list[dict[str, str]] = []
    for act in ap_in.get("action_items") or []:
        act_txt = format_action_sentence(act.get("action") or act.get("task") or "")
        if act_txt == "N/A":
            continue
        ap_actions.append(
            {
                "action": act_txt,
                "pic": normalize_pic(act.get("pic") or act.get("owner") or ""),
                "deadline": normalize_deadline(act.get("deadline") or act.get("due_date") or ""),
                "status": normalize_status(act.get("status") or ""),
            }
        )
    if not ap_actions:
        ap_actions = [{"action": "N/A", "pic": "N/A", "deadline": "N/A", "status": "N/A"}]

    end_time = (meta_in.get("end_time") or "").strip() or "meeting adjournment"
    default_closing = brand.closing_note.replace("{end_time}", end_time)
    closing_note = " ".join(str(raw_mom.get("closing_note") or default_closing).split()).strip()

    return {
        "metadata": {
            "meeting_title": (meta_in.get("meeting_title") or "Project Meeting").strip(),
            "meeting_date": (meta_in.get("meeting_date") or "TBC").strip(),
            "start_time": (meta_in.get("start_time") or "TBC").strip(),
            "end_time": (meta_in.get("end_time") or "TBC").strip(),
            "venue": (meta_in.get("venue") or "Online / Microsoft Teams").strip(),
            "ref_no": (meta_in.get("ref_no") or "N/A").strip(),
            "prepared_by": (meta_in.get("prepared_by") or brand.company_short).strip(),
            "recorded_by": (meta_in.get("recorded_by") or "BN-MOM-Tool").strip(),
            "next_meeting_date": (meta_in.get("next_meeting_date") or "TBC").strip(),
            "client_org": (meta_in.get("client_org") or "").strip(),
            "attendees_groups": att_groups,
            "absentees_groups": abs_groups,
        },
        "discussions": discussions_out,
        "action_plan": {
            "discussion": ap_discussion,
            "conclusions": ap_conclusions,
            "action_items": ap_actions,
        },
        "closing_note": closing_note,
    }


def group_action_rows(action_items: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Group consecutive action items sharing (pic, deadline, status) for clean BN-style table cells."""
    grouped: list[dict[str, Any]] = []
    for item in action_items:
        key = (item.get("pic", "TBC"), item.get("deadline", "TBC"), item.get("status", "In Progress"))
        if grouped and grouped[-1]["_key"] == key and item.get("action") != "N/A":
            grouped[-1]["actions"].append(item["action"])
        else:
            grouped.append(
                {
                    "_key": key,
                    "actions": [item.get("action", "N/A")],
                    "pic": key[0],
                    "deadline": key[1],
                    "status": key[2],
                }
            )
    for row in grouped:
        row.pop("_key", None)
    return grouped


def render_bn_markdown(bn_mom: dict[str, Any], brand: BrandProfile) -> str:
    meta = bn_mom["metadata"]
    lines: list[str] = [
        f"*{brand.classification}*",
        "",
        f"# Minutes of Meeting",
        "",
        "| Field | Value | Field | Value |",
        "|---|---|---|---|",
        f"| **Meeting Title** | {meta['meeting_title']} | **Ref. No.** | {meta['ref_no']} |",
        f"| **Meeting Date** | {meta['meeting_date']} | **Start Time** | {meta['start_time']} |",
        f"| **Prepared By** | {meta['prepared_by']} | **Recorded By** | {meta['recorded_by']} |",
        f"| **Venue** | {meta['venue']} | **End Time** | {meta['end_time']} |",
        f"| **Client / Partner** | {meta.get('client_org') or 'N/A'} | **Next Meeting Date** | {meta['next_meeting_date']} |",
        "",
        "## Attendees",
    ]
    for grp in meta.get("attendees_groups") or []:
        lines.append(f"**{grp['group']}**")
        members = grp.get("members") or []
        if members:
            for idx, m in enumerate(members, 1):
                lines.append(f"{idx}. {m}")
        else:
            lines.append("N/A")
        lines.append("")

    lines.append("## Absentees")
    for grp in meta.get("absentees_groups") or []:
        lines.append(f"**{grp['group']}**")
        members = grp.get("members") or []
        if members:
            for idx, m in enumerate(members, 1):
                lines.append(f"{idx}. {m}")
        else:
            lines.append("N/A")
        lines.append("")

    lines.extend(["---", "", "## A. Meeting Notes", ""])
    for d in bn_mom.get("discussions") or []:
        lines.append(f"### Discussion {d['number']}: {d['title']}")
        lines.append("**Conclusion:**")
        for c in d.get("conclusions") or []:
            lines.append(f"- {c}")
        lines.append("")
        lines.append("| Action Items | PIC | Deadline | Status |")
        lines.append("|---|---|---|---|")
        for row in group_action_rows(d.get("action_items") or []):
            acts = "<br>".join(f"&bull; {a}" if a != "N/A" else "N/A" for a in row["actions"])
            lines.append(f"| {acts} | {row['pic']} | {row['deadline']} | {row['status']} |")
        lines.append("")

    ap = bn_mom.get("action_plan") or {}
    lines.extend([
        "## B. Action Plan",
        "",
        f"**Discussion:** {ap.get('discussion', 'N/A')}",
        "",
        "**Conclusion:**",
    ])
    for c in ap.get("conclusions") or ["N/A"]:
        lines.append(f"- {c}" if c != "N/A" else "N/A")
    lines.extend(["", "| Action Items | PIC | Deadline | Status |", "|---|---|---|---|"])
    for row in group_action_rows(ap.get("action_items") or []):
        acts = "<br>".join(f"&bull; {a}" if a != "N/A" else "N/A" for a in row["actions"])
        lines.append(f"| {acts} | {row['pic']} | {row['deadline']} | {row['status']} |")

    if bn_mom.get("closing_note"):
        lines.extend(["", f"*{bn_mom['closing_note']}*"])
    return "\n".join(lines)


def _render_people_groups_html(groups: list[dict[str, Any]]) -> str:
    esc = html.escape
    blocks: list[str] = []
    for grp in groups:
        members = grp.get("members") or []
        if members:
            items = "".join(f"<li>{esc(m)}</li>" for m in members)
            list_html = f"<ol class='bn-num-list'>{items}</ol>"
        else:
            list_html = "<div class='bn-na'>N/A</div>"
        blocks.append(f"<div class='bn-group-block'><div class='bn-group-title'>{esc(grp['group'])}</div>{list_html}</div>")
    return "".join(blocks) if blocks else "<div class='bn-na'>N/A</div>"


def _render_action_table_html(action_items: list[dict[str, str]]) -> str:
    esc = html.escape
    rows_html: list[str] = []
    for row in group_action_rows(action_items):
        actions = row["actions"]
        if len(actions) == 1 and actions[0] == "N/A":
            action_cell = "<span>N/A</span>"
        else:
            action_cell = "<ul class='bn-bullet-list'>" + "".join(f"<li>{esc(a)}</li>" for a in actions) + "</ul>"
        rows_html.append(
            f"<tr>"
            f"<td class='col-action'>{action_cell}</td>"
            f"<td class='col-pic'>{esc(row['pic'])}</td>"
            f"<td class='col-deadline'>{esc(row['deadline'])}</td>"
            f"<td class='col-status'>{esc(row['status'])}</td>"
            f"</tr>"
        )
    return (
        "<table class='bn-action-table'>"
        "<thead><tr>"
        "<th class='col-action'>Action Items</th>"
        "<th class='col-pic'>PIC</th>"
        "<th class='col-deadline'>Deadline</th>"
        "<th class='col-status'>Status</th>"
        "</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        "</table>"
    )


def render_bn_a4_html(
    job_id: str,
    bn_mom: dict[str, Any],
    brand: BrandProfile,
    brand_dir: Path,
    transcript_segments: list[dict[str, Any]] | None = None,
    visual_flags: list[dict[str, Any]] | None = None,
    warning_banner: str = "",
) -> str:
    """Render an authentic A4 Bright Nexus corporate MoM view plus interactive editor & transcript drawer."""
    esc = html.escape
    meta = bn_mom["metadata"]
    logo_uri = get_logo_data_uri(brand_dir, brand)

    def chrome_header() -> str:
        return (
            "<div class='bn-page-header'>"
            f"<span class='bn-conf'>{esc(brand.classification)}</span>"
            f"<img class='bn-logo' src='{logo_uri}' alt='{esc(brand.company_short)}' />"
            "</div>"
        )

    def chrome_footer(page_label: str = "") -> str:
        contact_parts = []
        if brand.phone:
            contact_parts.append(f"Tel: {esc(brand.phone)}")
        if brand.fax:
            contact_parts.append(f"Fax: {esc(brand.fax)}")
        if brand.email:
            contact_parts.append(f"Email: {esc(brand.email)}")
        contact_line = " &nbsp;|&nbsp; ".join(contact_parts)
        reg_line = esc(brand.company_legal) + (f" ({esc(brand.company_reg)})" if brand.company_reg else "")
        return (
            "<div class='bn-page-footer'>"
            "<div class='bn-footer-top'>"
            f"<span>Minutes of Meeting | {esc(meta['meeting_title'])}</span>"
            f"<span>{esc(page_label)}</span>"
            "</div>"
            "<div class='bn-footer-bottom'>"
            "<div class='bn-footer-left'>"
            f"<div class='bn-legal'>{reg_line}</div>"
            + (f"<div>{esc(brand.address)}</div>" if brand.address else "")
            + (f"<div>{contact_line}</div>" if contact_line else "")
            + "</div>"
            "<div class='bn-footer-right'>"
            f"<div class='bn-footer-brand'>{esc(brand.company_short.upper())}</div>"
            f"<div class='bn-footer-web'>{esc(brand.website)}</div>"
            "</div>"
            "</div>"
            "</div>"
        )

    disc_blocks: list[str] = []
    for d in bn_mom.get("discussions") or []:
        concs_html = "".join(f"<li>{esc(c)}</li>" for c in (d.get("conclusions") or []))
        frame = d.get("evidence_frame") or ""
        frame_link = (
            f"<div class='no-print bn-evidence-tag'>Slide ref: "
            f"<a href='/reports/{esc(job_id)}/frames/{esc(frame)}' target='_blank'>{esc(frame)}</a></div>"
            if frame
            else ""
        )
        disc_blocks.append(
            f"<div class='bn-disc-block'>"
            f"<div class='bn-disc-head'>"
            f"<span class='bn-disc-label'>Discussion {int(d['number'])}:</span>"
            f"<span class='bn-disc-title'>{esc(d['title'])}</span>"
            f"</div>"
            f"<div class='bn-conc-row'>"
            f"<span class='bn-conc-label'>Conclusion:</span>"
            f"<div class='bn-conc-body'><ul class='bn-bullet-list'>{concs_html}</ul>{frame_link}</div>"
            f"</div>"
            f"{_render_action_table_html(d.get('action_items') or [])}"
            f"</div>"
        )

    ap = bn_mom.get("action_plan") or {}
    ap_concs = ap.get("conclusions") or ["N/A"]
    if len(ap_concs) == 1 and ap_concs[0] == "N/A":
        ap_concs_html = "<span>N/A</span>"
    else:
        ap_concs_html = "<ul class='bn-bullet-list'>" + "".join(f"<li>{esc(c)}</li>" for c in ap_concs) + "</ul>"

    transcript_rows = ""
    if transcript_segments:
        transcript_rows = "".join(
            "<div class='tr-line' data-text='{ta}'>"
            "<span class='mono time-chip'>{ts}</span>{spk}{txt}</div>".format(
                ta=esc((f"{seg.get('speaker', '')} {seg['text']}").lower()),
                ts=esc(seg["start_str"]),
                spk=f"<span class='speaker-tag'>{esc(seg['speaker'])}</span> " if seg.get("speaker") else "",
                txt=esc(seg["text"]),
            )
            for seg in transcript_segments
        )
    else:
        transcript_rows = "<p class='muted'>No raw transcript segments stored for this job.</p>"

    vf_html = ""
    if visual_flags:
        thumbs = "".join(
            f"<a class='vf-item' href='/reports/{esc(job_id)}/frames/{esc(vf['image_file'])}' target='_blank'>"
            f"<img src='/reports/{esc(job_id)}/frames/{esc(vf['image_file'])}' loading='lazy'/>"
            f"<span>{esc(vf['timestamp_str'])}</span></a>"
            for vf in visual_flags[:24]
        )
        vf_html = (
            "<section class='panel no-print' style='margin-top:18px;'>"
            "<h2>Slide / Screen Captures</h2>"
            f"<div class='vf-grid'>{thumbs}</div></section>"
        )

    banner_html = (
        f"<section class='panel warning-banner no-print'><strong>Warning:</strong> {esc(warning_banner)}</section>"
        if warning_banner
        else ""
    )

    return f"""
    <div class="report-wrap">
      <div class="report-top no-print">
        <div>
          <h1>{esc(meta['meeting_title'])}</h1>
          <p class="muted">
            Date: {esc(meta['meeting_date'])} &bull;
            Time: {esc(meta['start_time'])} – {esc(meta['end_time'])} &bull;
            Venue: {esc(meta['venue'])}
          </p>
        </div>
        <div class="toolbar">
          <a class="btn" href="/api/jobs/{esc(job_id)}/report.docx">Download .docx (Word)</a>
          <button class="btn btn-ghost" type="button" onclick="window.print()">Print / Save PDF</button>
          <button class="btn btn-ghost" type="button" onclick="toggleEditor()">Edit MoM</button>
          <button class="btn btn-ghost" type="button" onclick="copyMarkdown('{esc(job_id)}')">Copy .md</button>
          <a class="btn btn-ghost" href="/api/jobs/{esc(job_id)}/report.md">Download .md</a>
          <a class="btn btn-ghost" href="/api/jobs/{esc(job_id)}/report.json">Download .json</a>
          <a class="btn btn-ghost" href="/api/jobs/{esc(job_id)}/transcript.txt">Transcript</a>
        </div>
      </div>

      {banner_html}

      <!-- Interactive Structured Editor (hidden by default) -->
      <section id="momEditorPanel" class="panel no-print" style="display:none;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
          <h2 style="margin:0;">Edit Minutes of Meeting</h2>
          <div style="display:flex;gap:8px;">
            <button class="btn" type="button" onclick="saveMomEdits()">Save &amp; Regenerate DOCX / Preview</button>
            <button class="btn btn-ghost" type="button" onclick="toggleEditor()">Close</button>
          </div>
        </div>
        <div id="editorFormMount"></div>
        <p id="editorStatus" class="muted" style="margin-top:8px;"></p>
      </section>

      <!-- Authentic A4 Bright Nexus Corporate Document Preview -->
      <div class="bn-doc-canvas">
        <article class="bn-sheet bn-page-break">
          {chrome_header()}
          <div class="bn-sheet-body">
            <h2 class="bn-doc-title">Minutes of Meeting</h2>
            <table class="bn-meta-table">
              <tbody>
                <tr>
                  <td class="bn-meta-label">Meeting Title</td>
                  <td colspan="3">{esc(meta['meeting_title'])}</td>
                </tr>
                <tr>
                  <td class="bn-meta-label">Meeting Date</td>
                  <td>{esc(meta['meeting_date'])}</td>
                  <td class="bn-meta-label">Start Time</td>
                  <td>{esc(meta['start_time'])}</td>
                </tr>
                <tr>
                  <td class="bn-meta-label">Prepared By</td>
                  <td>{esc(meta['prepared_by'])}</td>
                  <td class="bn-meta-label">Recorded By</td>
                  <td>{esc(meta['recorded_by'])}</td>
                </tr>
                <tr>
                  <td class="bn-meta-label">Ref. No.</td>
                  <td>{esc(meta['ref_no'])}</td>
                  <td class="bn-meta-label">End Time</td>
                  <td>{esc(meta['end_time'])}</td>
                </tr>
                <tr>
                  <td class="bn-meta-label">Venue</td>
                  <td>{esc(meta['venue'])}</td>
                  <td class="bn-meta-label">Next Meeting Date</td>
                  <td>{esc(meta['next_meeting_date'])}</td>
                </tr>
                <tr>
                  <td class="bn-meta-label">Attendees</td>
                  <td colspan="3">{_render_people_groups_html(meta.get('attendees_groups') or [])}</td>
                </tr>
                <tr>
                  <td class="bn-meta-label">Absentees</td>
                  <td colspan="3">{_render_people_groups_html(meta.get('absentees_groups') or [])}</td>
                </tr>
              </tbody>
            </table>
          </div>
          {chrome_footer("Page 1")}
        </article>

        <article class="bn-sheet">
          {chrome_header()}
          <div class="bn-sheet-body">
            <h3 class="bn-section-heading">A. Meeting Notes</h3>
            {''.join(disc_blocks) if disc_blocks else "<p class='bn-na'>No discussion topics recorded.</p>"}

            <h3 class="bn-section-heading" style="margin-top:24px;">B. Action Plan</h3>
            <div class="bn-disc-block">
              <div class="bn-disc-head">
                <span class="bn-disc-label">Discussion:</span>
                <span class="bn-disc-title">{esc(ap.get('discussion', 'N/A'))}</span>
              </div>
              <div class="bn-conc-row">
                <span class="bn-conc-label">Conclusion:</span>
                <div class="bn-conc-body">{ap_concs_html}</div>
              </div>
              {_render_action_table_html(ap.get('action_items') or [])}
            </div>
            <p class="bn-closing-note">{esc(bn_mom.get('closing_note', ''))}</p>
          </div>
          {chrome_footer("Minutes of Meeting")}
        </article>
      </div>

      {vf_html}

      <section class="panel no-print" style="margin-top:18px;">
        <details>
          <summary style="cursor:pointer;font-weight:600;font-size:1.05rem;">
            Full Verbatim Transcript ({len(transcript_segments or [])} segments)
          </summary>
          <input type="text" id="trSearch" placeholder="Filter transcript keywords..." oninput="filterTranscript(this.value)" style="margin-top:12px;" />
          <div id="trBox" class="tr-box">{transcript_rows}</div>
        </details>
      </section>
    </div>
    """


def _set_cell_shading(cell: Any, fill_hex: str) -> None:
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_cell_margins(cell: Any, top: int = 70, bottom: int = 70, left: int = 110, right: int = 110) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _set_table_borders(table: Any, color: str = "9CA3AF", sz: str = "4", mode: str = "grid") -> None:
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    if mode == "none":
        xml = (
            f'<w:tblBorders {nsdecls("w")}>'
            '<w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/>'
            '<w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/>'
            "</w:tblBorders>"
        )
    elif mode == "horizontal":
        xml = (
            f'<w:tblBorders {nsdecls("w")}>'
            f'<w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
            f'<w:right w:val="none"/><w:insideH w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/><w:insideV w:val="none"/>'
            "</w:tblBorders>"
        )
    else:
        xml = (
            f'<w:tblBorders {nsdecls("w")}>'
            f'<w:top w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
            f'<w:left w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
            f'<w:bottom w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
            f'<w:right w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
            f'<w:insideH w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
            f'<w:insideV w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
            "</w:tblBorders>"
        )
    table._tbl.tblPr.append(parse_xml(xml))


def _add_page_number_fields(paragraph: Any) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def append_field(field_name: str) -> None:
        r_begin = OxmlElement("w:r")
        fld_begin = OxmlElement("w:fldChar")
        fld_begin.set(qn("w:fldCharType"), "begin")
        r_begin.append(fld_begin)

        r_instr = OxmlElement("w:r")
        instr = OxmlElement("w:instrText")
        instr.set(qn("xml:space"), "preserve")
        instr.text = f" {field_name} "
        r_instr.append(instr)

        r_sep = OxmlElement("w:r")
        fld_sep = OxmlElement("w:fldChar")
        fld_sep.set(qn("w:fldCharType"), "separate")
        r_sep.append(fld_sep)

        r_end = OxmlElement("w:r")
        fld_end = OxmlElement("w:fldChar")
        fld_end.set(qn("w:fldCharType"), "end")
        r_end.append(fld_end)

        p = paragraph._p
        p.append(r_begin)
        p.append(r_instr)
        p.append(r_sep)
        p.append(r_end)

    r1 = paragraph.add_run("Page ")
    r1.font.size = paragraph.runs[0].font.size if paragraph.runs else None
    append_field("PAGE")
    paragraph.add_run(" of ")
    append_field("NUMPAGES")


def _write_action_table_docx(doc: Any, action_items: list[dict[str, str]], Inches: Any, Pt: Any, RGBColor: Any) -> None:
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    rows_data = group_action_rows(action_items)
    tbl = doc.add_table(rows=1 + len(rows_data), cols=4)
    tbl.autofit = False
    _set_table_borders(tbl, color="CBD5E1", sz="4", mode="horizontal")

    widths = [Inches(4.35), Inches(1.15), Inches(0.95), Inches(0.75)]
    headers = ["Action Items", "PIC", "Deadline", "Status"]
    hdr_cells = tbl.rows[0].cells
    for idx, title in enumerate(headers):
        cell = hdr_cells[idx]
        cell.width = widths[idx]
        _set_cell_margins(cell, top=60, bottom=60, left=60, right=60)
        # Stronger bottom border on header row
        cell._tc.get_or_add_tcPr().append(
            parse_xml(f'<w:tcBorders {nsdecls("w")}><w:bottom w:val="single" w:sz="6" w:space="0" w:color="64748B"/></w:tcBorders>')
        )
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(2)
        run = p.add_run(title)
        run.bold = True
        run.font.name = "Calibri"
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x11, 0x18, 0x27)

    for r_idx, row in enumerate(rows_data, 1):
        cells = tbl.rows[r_idx].cells
        actions = row["actions"]
        c0 = cells[0]
        c0.width = widths[0]
        _set_cell_margins(c0, top=60, bottom=60, left=60, right=80)
        for a_idx, act in enumerate(actions):
            p = c0.paragraphs[0] if a_idx == 0 else c0.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(3)
            if act != "N/A":
                p.paragraph_format.left_indent = Inches(0.16)
                p.paragraph_format.first_line_indent = Inches(-0.16)
                run = p.add_run(f"\u2022  {act}")
            else:
                run = p.add_run("N/A")
            run.font.name = "Calibri"
            run.font.size = Pt(9)

        for c_idx, val in ((1, row["pic"]), (2, row["deadline"]), (3, row["status"])):
            cell = cells[c_idx]
            cell.width = widths[c_idx]
            _set_cell_margins(cell, top=60, bottom=60, left=60, right=60)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(2)
            run = p.add_run(val)
            run.font.name = "Calibri"
            run.font.size = Pt(9)


def render_bn_docx(
    bn_mom: dict[str, Any],
    brand: BrandProfile,
    brand_dir: Path,
    output_path: Path,
) -> Path:
    """Generate a corporate A4 Bright Nexus Word (.docx) document."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Mm, Pt, RGBColor

    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Mm(210)
    sec.page_height = Mm(297)
    sec.top_margin = Mm(22)
    sec.bottom_margin = Mm(22)
    sec.left_margin = Mm(15)
    sec.right_margin = Mm(15)
    sec.header_distance = Mm(9)
    sec.footer_distance = Mm(8)

    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(9.5)
    normal_style.font.color.rgb = RGBColor(0x1F, 0x29, 0x37)

    meta = bn_mom["metadata"]

    # Determine raster logo path for DOCX (Word doesn't reliably embed raw SVG without PNG fallback)
    logo_path = get_logo_path(brand_dir, brand)
    docx_logo: Path | None = None
    if logo_path is not None and logo_path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        docx_logo = logo_path
    else:
        fallback_png = brand_dir / "_generated_bn_logo.png"
        if not fallback_png.is_file():
            generate_default_logo_png(fallback_png)
        if fallback_png.is_file():
            docx_logo = fallback_png

    # Header: CONFIDENTIAL (left) + Bright Nexus Logo (right)
    hdr = sec.header
    htbl = hdr.add_table(rows=1, cols=2, width=Inches(7.05))
    _set_table_borders(htbl, mode="none")
    htbl.rows[0].cells[0].width = Inches(4.5)
    htbl.rows[0].cells[1].width = Inches(2.55)
    hp0 = htbl.rows[0].cells[0].paragraphs[0]
    hp0.paragraph_format.space_after = Pt(0)
    hrun0 = hp0.add_run(brand.classification)
    hrun0.font.name = "Calibri"
    hrun0.font.size = Pt(8.5)
    hrun0.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)

    hp1 = htbl.rows[0].cells[1].paragraphs[0]
    hp1.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    hp1.paragraph_format.space_after = Pt(0)
    if docx_logo is not None:
        hp1.add_run().add_picture(str(docx_logo), width=Inches(1.25))
    else:
        r_logo = hp1.add_run(brand.company_short)
        r_logo.bold = True
        r_logo.font.size = Pt(12)
        r_logo.font.color.rgb = RGBColor(0x1E, 0x3C, 0x72)

    # Footer: Title | Page X of Y + Legal / Website bar
    ftr = sec.footer
    ftbl = ftr.add_table(rows=2, cols=2, width=Inches(7.05))
    _set_table_borders(ftbl, mode="none")
    for row in ftbl.rows:
        row.cells[0].width = Inches(5.05)
        row.cells[1].width = Inches(2.0)

    fp00 = ftbl.rows[0].cells[0].paragraphs[0]
    fp00.paragraph_format.space_after = Pt(2)
    fr00 = fp00.add_run(f"Minutes of Meeting | {meta['meeting_title']}")
    fr00.font.size = Pt(7.5)
    fr00.font.color.rgb = RGBColor(0x4B, 0x55, 0x63)

    fp01 = ftbl.rows[0].cells[1].paragraphs[0]
    fp01.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    fp01.paragraph_format.space_after = Pt(2)
    _add_page_number_fields(fp01)
    for r in fp01.runs:
        r.font.size = Pt(7.5)
        r.font.color.rgb = RGBColor(0x4B, 0x55, 0x63)

    fp10 = ftbl.rows[1].cells[0].paragraphs[0]
    fp10.paragraph_format.space_before = Pt(3)
    fp10.paragraph_format.space_after = Pt(0)
    legal_str = brand.company_legal + (f" ({brand.company_reg})" if brand.company_reg else "")
    fr_legal = fp10.add_run(legal_str)
    fr_legal.bold = True
    fr_legal.font.size = Pt(7)
    fr_legal.font.color.rgb = RGBColor(0x1E, 0x3C, 0x72)
    if brand.address:
        fr_addr = fp10.add_run(f"\n{brand.address}")
        fr_addr.font.size = Pt(6.5)
        fr_addr.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
    contact_bits = [x for x in (
        f"Tel: {brand.phone}" if brand.phone else "",
        f"Fax: {brand.fax}" if brand.fax else "",
        f"Email: {brand.email}" if brand.email else "",
    ) if x]
    if contact_bits:
        fr_c = fp10.add_run("\n" + "   |   ".join(contact_bits))
        fr_c.font.size = Pt(6.5)
        fr_c.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)

    fp11 = ftbl.rows[1].cells[1].paragraphs[0]
    fp11.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    fp11.paragraph_format.space_before = Pt(3)
    fp11.paragraph_format.space_after = Pt(0)
    fr_b = fp11.add_run(brand.company_short.upper())
    fr_b.bold = True
    fr_b.font.size = Pt(8)
    fr_b.font.color.rgb = RGBColor(0xE6, 0x9F, 0x24)
    fr_w = fp11.add_run(f"\n{brand.website}")
    fr_w.font.size = Pt(7.5)
    fr_w.font.color.rgb = RGBColor(0x1E, 0x3C, 0x72)

    # Page 1: Title & Metadata Table
    p_title = doc.add_paragraph()
    p_title.paragraph_format.space_before = Pt(2)
    p_title.paragraph_format.space_after = Pt(8)
    rt = p_title.add_run("Minutes of Meeting")
    rt.bold = True
    rt.font.size = Pt(12.5)
    rt.font.color.rgb = RGBColor(0x11, 0x18, 0x27)

    meta_tbl = doc.add_table(rows=7, cols=4)
    meta_tbl.autofit = False
    _set_table_borders(meta_tbl, color="9CA3AF", sz="4", mode="grid")
    col_w = [Inches(1.15), Inches(2.55), Inches(1.25), Inches(2.10)]

    def fill_cell(cell: Any, text: str, bold: bool = False, shaded: bool = False) -> None:
        if shaded:
            _set_cell_shading(cell, "EDEDED")
        _set_cell_margins(cell, top=55, bottom=55, left=90, right=90)
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(text)
        r.bold = bold
        r.font.size = Pt(8.5)

    def fill_groups_cell(cell: Any, groups: list[dict[str, Any]]) -> None:
        _set_cell_margins(cell, top=70, bottom=70, left=95, right=95)
        first = True
        for grp in groups:
            p_hdr = cell.paragraphs[0] if first else cell.add_paragraph()
            first = False
            p_hdr.paragraph_format.space_before = Pt(4 if p_hdr is not cell.paragraphs[0] else 0)
            p_hdr.paragraph_format.space_after = Pt(2)
            rg = p_hdr.add_run(grp["group"])
            rg.bold = True
            rg.font.size = Pt(8.5)
            members = grp.get("members") or []
            if members:
                for idx, m in enumerate(members, 1):
                    pm = cell.add_paragraph()
                    pm.paragraph_format.space_before = Pt(0)
                    pm.paragraph_format.space_after = Pt(1)
                    pm.paragraph_format.left_indent = Inches(0.18)
                    pm.paragraph_format.first_line_indent = Inches(-0.18)
                    rm = pm.add_run(f"{idx}.  {m}")
                    rm.font.size = Pt(8.5)
            else:
                pna = cell.add_paragraph()
                pna.paragraph_format.space_before = Pt(0)
                pna.paragraph_format.space_after = Pt(2)
                rna = pna.add_run("N/A")
                rna.font.size = Pt(8.5)

    # Row 0: Meeting Title (merge cols 1..3)
    for idx, w in enumerate(col_w):
        meta_tbl.rows[0].cells[idx].width = w
    meta_tbl.rows[0].cells[1].merge(meta_tbl.rows[0].cells[3])
    fill_cell(meta_tbl.rows[0].cells[0], "Meeting Title", bold=True, shaded=True)
    fill_cell(meta_tbl.rows[0].cells[1], meta["meeting_title"], bold=False, shaded=False)

    pairs = [
        ("Meeting Date", meta["meeting_date"], "Start Time", meta["start_time"]),
        ("Prepared By", meta["prepared_by"], "Recorded By", meta["recorded_by"]),
        ("Ref. No.", meta["ref_no"], "End Time", meta["end_time"]),
        ("Venue", meta["venue"], "Next Meeting Date", meta["next_meeting_date"]),
    ]
    for r_idx, (l1, v1, l2, v2) in enumerate(pairs, 1):
        row = meta_tbl.rows[r_idx]
        for c_idx, w in enumerate(col_w):
            row.cells[c_idx].width = w
        fill_cell(row.cells[0], l1, bold=True, shaded=True)
        fill_cell(row.cells[1], v1)
        fill_cell(row.cells[2], l2, bold=True, shaded=True)
        fill_cell(row.cells[3], v2)

    # Row 5: Attendees, Row 6: Absentees
    for r_idx, label, groups in (
        (5, "Attendees", meta.get("attendees_groups") or []),
        (6, "Absentees", meta.get("absentees_groups") or []),
    ):
        row = meta_tbl.rows[r_idx]
        for c_idx, w in enumerate(col_w):
            row.cells[c_idx].width = w
        row.cells[1].merge(row.cells[3])
        fill_cell(row.cells[0], label, bold=True, shaded=True)
        fill_groups_cell(row.cells[1], groups)

    doc.add_page_break()

    # Section A. Meeting Notes
    p_sec_a = doc.add_paragraph()
    p_sec_a.paragraph_format.space_before = Pt(0)
    p_sec_a.paragraph_format.space_after = Pt(10)
    ra = p_sec_a.add_run("A. Meeting Notes")
    ra.bold = True
    ra.font.size = Pt(10.5)

    for d in bn_mom.get("discussions") or []:
        # Discussion header + Conclusion block
        info_tbl = doc.add_table(rows=2, cols=2)
        info_tbl.autofit = False
        _set_table_borders(info_tbl, mode="none")
        info_tbl.rows[0].cells[0].width = Inches(1.10)
        info_tbl.rows[0].cells[1].width = Inches(6.10)
        info_tbl.rows[1].cells[0].width = Inches(1.10)
        info_tbl.rows[1].cells[1].width = Inches(6.10)

        for r in info_tbl.rows:
            _set_cell_margins(r.cells[0], top=20, bottom=20, left=0, right=40)
            _set_cell_margins(r.cells[1], top=20, bottom=20, left=0, right=0)

        p_dl = info_tbl.rows[0].cells[0].paragraphs[0]
        p_dl.paragraph_format.space_after = Pt(2)
        rdl = p_dl.add_run(f"Discussion {int(d['number'])}:")
        rdl.bold = True
        rdl.font.size = Pt(9)

        p_dt = info_tbl.rows[0].cells[1].paragraphs[0]
        p_dt.paragraph_format.space_after = Pt(2)
        rdt = p_dt.add_run(d["title"])
        rdt.font.size = Pt(9)

        p_cl = info_tbl.rows[1].cells[0].paragraphs[0]
        p_cl.paragraph_format.space_after = Pt(2)
        rcl = p_cl.add_run("Conclusion:")
        rcl.bold = True
        rcl.font.size = Pt(9)

        ccell = info_tbl.rows[1].cells[1]
        for idx, c in enumerate(d.get("conclusions") or []):
            pc = ccell.paragraphs[0] if idx == 0 else ccell.add_paragraph()
            pc.paragraph_format.space_before = Pt(0)
            pc.paragraph_format.space_after = Pt(2)
            pc.paragraph_format.left_indent = Inches(0.16)
            pc.paragraph_format.first_line_indent = Inches(-0.16)
            rc = pc.add_run(f"\u2022  {c}")
            rc.font.size = Pt(9)

        _write_action_table_docx(doc, d.get("action_items") or [], Inches, Pt, RGBColor)

        spacer = doc.add_paragraph()
        spacer.paragraph_format.space_before = Pt(0)
        spacer.paragraph_format.space_after = Pt(8)

    # Section B. Action Plan
    p_sec_b = doc.add_paragraph()
    p_sec_b.paragraph_format.space_before = Pt(6)
    p_sec_b.paragraph_format.space_after = Pt(8)
    rb = p_sec_b.add_run("B. Action Plan")
    rb.bold = True
    rb.font.size = Pt(10.5)

    ap = bn_mom.get("action_plan") or {}
    ap_tbl = doc.add_table(rows=2, cols=2)
    ap_tbl.autofit = False
    _set_table_borders(ap_tbl, mode="none")
    for r in ap_tbl.rows:
        r.cells[0].width = Inches(1.10)
        r.cells[1].width = Inches(6.10)
        _set_cell_margins(r.cells[0], top=20, bottom=20, left=0, right=40)
        _set_cell_margins(r.cells[1], top=20, bottom=20, left=0, right=0)

    r_apd = ap_tbl.rows[0].cells[0].paragraphs[0].add_run("Discussion:")
    r_apd.bold = True
    r_apd.font.size = Pt(9)
    ap_tbl.rows[0].cells[1].paragraphs[0].add_run(ap.get("discussion", "N/A")).font.size = Pt(9)

    r_apc = ap_tbl.rows[1].cells[0].paragraphs[0].add_run("Conclusion:")
    r_apc.bold = True
    r_apc.font.size = Pt(9)
    ap_concs = ap.get("conclusions") or ["N/A"]
    for idx, c in enumerate(ap_concs):
        pc = ap_tbl.rows[1].cells[1].paragraphs[0] if idx == 0 else ap_tbl.rows[1].cells[1].add_paragraph()
        pc.paragraph_format.space_after = Pt(2)
        txt = f"\u2022  {c}" if c != "N/A" else "N/A"
        pc.add_run(txt).font.size = Pt(9)

    _write_action_table_docx(doc, ap.get("action_items") or [], Inches, Pt, RGBColor)

    if bn_mom.get("closing_note"):
        p_close = doc.add_paragraph()
        p_close.paragraph_format.space_before = Pt(12)
        rc = p_close.add_run(bn_mom["closing_note"])
        rc.italic = True
        rc.font.size = Pt(9)
        rc.font.color.rgb = RGBColor(0x37, 0x41, 0x51)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path
