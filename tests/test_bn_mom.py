"""Unit tests for BN-MOM-Tool (Bright Nexus Minutes of Meeting Generator)."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.brand import BrandProfile, get_logo_data_uri, load_brand_profile, save_brand_profile
from app.db import claim_next_queued_job, create_job, get_job, init_db, update_job_progress
from app.pipeline.import_transcript import import_transcript_file, parse_transcript_content
from app.pipeline.render_bn import (
    build_attendee_groups,
    format_action_sentence,
    group_action_rows,
    normalize_bn_mom,
    normalize_status,
    render_bn_a4_html,
    render_bn_markdown,
)
from app.pipeline.summarize import build_timeline_entries, chunk_timeline_entries, run_summarization

HAS_FASTAPI = importlib.util.find_spec("fastapi") is not None
HAS_DOCX = importlib.util.find_spec("docx") is not None


class BnMomToolTests(unittest.TestCase):
    def test_db_queue_and_bn_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "jobs.db"
            init_db(db_path)
            create_job(
                db_path,
                "bn001",
                "sync.vtt",
                "/data/uploads/sync.vtt",
                source_type="transcript",
                meeting_title="Monthly Project Sync",
                meeting_date="22 April 2026",
                start_time="10:00 AM",
                end_time="11:30 AM",
                venue="Microsoft Teams",
                ref_no="BN/MOM/2026-01",
                prepared_by="Eren",
                recorded_by="Mikasa",
                next_meeting_date="6 May 2026",
                client_org="Acme Corp",
                bn_attendees="Eren, Mikasa",
                client_attendees="Gojo, Nanami",
                absentees="BN: Levi",
                agenda="Licensing & UAT",
            )

            claimed = claim_next_queued_job(db_path)
            self.assertIsNotNone(claimed)
            assert claimed is not None
            self.assertEqual(claimed["source_type"], "transcript")
            self.assertEqual(claimed["client_org"], "Acme Corp")
            self.assertEqual(claimed["bn_attendees"], "Eren, Mikasa")
            self.assertIn("Eren", claimed["attendees"])
            self.assertIn("Gojo", claimed["attendees"])

            init_db(db_path)
            requeued = get_job(db_path, "bn001")
            assert requeued is not None
            self.assertEqual(requeued["status"], "queued")

            update_job_progress(db_path, "bn001", status="done", progress=100, message="BN MoM ready")
            done = get_job(db_path, "bn001")
            assert done is not None
            self.assertEqual(done["status"], "done")

    def test_brand_profile_and_logo_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "brand"
            profile = BrandProfile(
                company_legal="BRIGHT NEXUS SDN. BHD.",
                company_reg="201801020064",
                website="www.brightnexus.com",
            )
            save_brand_profile(bdir, profile)
            loaded = load_brand_profile(bdir)
            self.assertEqual(loaded.company_legal, "BRIGHT NEXUS SDN. BHD.")
            self.assertEqual(loaded.company_reg, "201801020064")
            uri = get_logo_data_uri(bdir, loaded)
            self.assertTrue(uri.startswith("data:image/svg+xml;base64,"))

    def test_transcript_importer_vtt_and_bracket_logs(self) -> None:
        vtt = (
            "WEBVTT\n\n"
            "00:00:02.000 --> 00:00:06.500\n"
            "Eren: Bright Nexus will deploy the UAT build by Friday.\n\n"
            "00:00:07.000 --> 00:00:12.000\n"
            "Gojo: Please follow up on firewall whitelisting.\n"
        )
        segs = parse_transcript_content(vtt)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0]["speaker"], "Eren")
        self.assertIn("UAT build", segs[0]["text"])

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "meeting.txt"
            src.write_text("[00:01:00 - 00:01:08] Nanami: Confirm the cutover date.\n", encoding="utf-8")
            wdir = Path(tmp) / "work"
            import_transcript_file(src, wdir)
            manifest = json.loads((wdir / "manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(manifest["has_audio"])
            self.assertTrue((wdir / "transcript.json").is_file())
            self.assertTrue((wdir / "transcript.txt").is_file())

    def test_bn_wording_normalization_and_grouping(self) -> None:
        self.assertEqual(format_action_sentence("Follow up with client on UAT"), "To follow up with client on UAT.")
        self.assertEqual(format_action_sentence("BN to confirm deployment date"), "To confirm deployment date.")
        self.assertEqual(format_action_sentence("To review server logs."), "To review server logs.")
        self.assertEqual(format_action_sentence("N/A"), "N/A")

        self.assertEqual(normalize_status("done"), "Completed")
        self.assertEqual(normalize_status("wip"), "In Progress")
        self.assertEqual(normalize_status("tbd"), "Pending")
        self.assertEqual(normalize_status("kiv"), "KIV")

        att, abs_ = build_attendee_groups(
            {
                "client_org": "Acme Corp",
                "bn_attendees": "Eren, Mikasa",
                "client_attendees": "Gojo",
                "absentees": "BN: Levi, Client: Megumi",
            }
        )
        self.assertEqual(att[0], {"group": "Bright Nexus", "members": ["Eren", "Mikasa"]})
        self.assertEqual(att[1], {"group": "Acme Corp", "members": ["Gojo"]})
        self.assertEqual(abs_[0], {"group": "Bright Nexus", "members": ["Levi"]})
        self.assertEqual(abs_[1], {"group": "Acme Corp", "members": ["Megumi"]})

        grouped = group_action_rows(
            [
                {"action": "To review API spec.", "pic": "BN (Eren)", "deadline": "May 15, 2026", "status": "In Progress"},
                {"action": "To share UAT credentials.", "pic": "BN (Eren)", "deadline": "May 15, 2026", "status": "In Progress"},
                {"action": "To approve firewall rule.", "pic": "Client (Gojo)", "deadline": "May 18, 2026", "status": "Pending"},
            ]
        )
        self.assertEqual(len(grouped), 2)
        self.assertEqual(len(grouped[0]["actions"]), 2)
        self.assertEqual(grouped[1]["pic"], "Client (Gojo)")

    def test_bn_markdown_and_a4_html_rendering(self) -> None:
        brand = BrandProfile()
        bn_mom = normalize_bn_mom(
            {
                "discussions": [
                    {
                        "title": "UAT & Deployment Readiness",
                        "conclusions": ["Bright Nexus will deploy the patched release to UAT"],
                        "action_items": [
                            {
                                "action": "Follow up with Acme Corp on UAT sign-off",
                                "pic": "BN (Eren)",
                                "deadline": "May 15, 2026",
                                "status": "wip",
                            }
                        ],
                    }
                ],
                "action_plan": {"discussion": "N/A", "conclusions": ["N/A"], "action_items": []},
            },
            {
                "meeting_title": "Project Steering Committee",
                "meeting_date": "22 April 2026",
                "start_time": "10:00 AM",
                "end_time": "11:00 AM",
                "client_org": "Acme Corp",
                "bn_attendees": "Eren",
                "client_attendees": "Gojo",
            },
            brand,
        )

        md = render_bn_markdown(bn_mom, brand)
        self.assertIn("# Minutes of Meeting", md)
        self.assertIn("## A. Meeting Notes", md)
        self.assertIn("### Discussion 1: UAT & Deployment Readiness", md)
        self.assertIn("To follow up with Acme Corp on UAT sign-off.", md)
        self.assertIn("## B. Action Plan", md)

        with tempfile.TemporaryDirectory() as tmp:
            html_out = render_bn_a4_html("job123", bn_mom, brand, Path(tmp))
            self.assertIn("CONFIDENTIAL", html_out)
            self.assertIn("bn-meta-table", html_out)
            self.assertIn("A. Meeting Notes", html_out)
            self.assertIn("B. Action Plan", html_out)
            self.assertIn("The meeting adjourned at 11:00 AM", html_out)

    def test_end_to_end_summarization_with_mock_llm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_dir = root / "work"
            report_dir = root / "reports"
            brand_dir = root / "brand"
            work_dir.mkdir(parents=True)

            (work_dir / "manifest.json").write_text(
                json.dumps({"has_audio": True, "duration_str": "00:10:00"}),
                encoding="utf-8",
            )
            (work_dir / "transcript.json").write_text(
                json.dumps(
                    {
                        "language": "en",
                        "segments": [
                            {
                                "start": 0.0,
                                "end": 5.0,
                                "start_str": "00:00:00",
                                "end_str": "00:00:05",
                                "speaker": "Eren",
                                "text": "Bright Nexus will complete the API integration by 15 May 2026.",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            (work_dir / "ocr.json").write_text(json.dumps({"frames": []}), encoding="utf-8")

            timeline = build_timeline_entries(
                json.loads((work_dir / "transcript.json").read_text(encoding="utf-8")),
                {"frames": []},
            )
            self.assertEqual(len(chunk_timeline_entries(timeline)), 1)

            chunk_resp = {
                "topics": [
                    {
                        "start_time": "00:00:00",
                        "end_time": "00:00:05",
                        "topic": "API Integration Progress",
                        "discussion_points": ["Bright Nexus confirmed API integration timeline."],
                        "decisions": ["Bright Nexus will complete API integration by 15 May 2026."],
                        "action_items": [
                            {
                                "action": "Complete API integration testing",
                                "pic": "BN (Eren)",
                                "deadline": "15 May 2026",
                                "status": "In Progress",
                            }
                        ],
                    }
                ],
                "participants_mentioned": ["Eren"],
                "chunk_carryover_summary": "Reviewed API integration.",
            }
            final_resp = {
                "discussions": [
                    {
                        "title": "API Integration Progress",
                        "conclusions": ["Bright Nexus will complete the API integration by 15 May 2026."],
                        "action_items": [
                            {
                                "action": "Complete API integration testing",
                                "pic": "BN (Eren)",
                                "deadline": "15 May 2026",
                                "status": "In Progress",
                            }
                        ],
                    }
                ],
                "action_plan": {"discussion": "N/A", "conclusions": ["N/A"], "action_items": []},
                "attendees_detected": ["Eren"],
            }

            llm_cfg = {
                "llm_provider": "ollama",
                "ollama_url": "http://ollama:11434",
                "model": "qwen3:4b",
                "num_ctx": 4096,
                "cpu_threads": 4,
                "openai_api_base": "",
                "openai_api_key": "",
                "openai_model": "",
            }
            with mock.patch("app.pipeline.summarize.call_llm_json", side_effect=[chunk_resp, final_resp]):
                outputs = run_summarization(
                    work_dir=work_dir,
                    report_dir=report_dir,
                    brand_dir=brand_dir,
                    job_id="job_test",
                    video_name="sync.mp4",
                    llm_cfg=llm_cfg,
                    metadata={"meeting_title": "API Sync", "bn_attendees": "Eren"},
                )

            self.assertTrue(outputs["md"].is_file())
            self.assertTrue(outputs["html"].is_file())
            self.assertTrue(outputs["json"].is_file())
            saved = json.loads(outputs["json"].read_text(encoding="utf-8"))
            self.assertEqual(
                saved["bn_mom"]["discussions"][0]["action_items"][0]["action"],
                "To complete API integration testing.",
            )

    @unittest.skipUnless(HAS_DOCX, "python-docx not installed in local Python environment")
    def test_docx_export(self) -> None:
        from docx import Document
        from app.pipeline.render_bn import render_bn_docx

        brand = BrandProfile()
        bn_mom = normalize_bn_mom(
            {
                "discussions": [
                    {
                        "title": "Architecture Review",
                        "conclusions": ["Bright Nexus confirmed the deployment topology."],
                        "action_items": [
                            {"action": "To prepare deployment checklist.", "pic": "BN", "deadline": "TBC", "status": "Pending"}
                        ],
                    }
                ],
                "action_plan": {"discussion": "N/A", "conclusions": ["N/A"], "action_items": []},
            },
            {"meeting_title": "Architecture Sync"},
            brand,
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_docx = Path(tmp) / "test.docx"
            render_bn_docx(bn_mom, brand, Path(tmp), out_docx)
            self.assertTrue(out_docx.is_file())
            doc = Document(str(out_docx))
            full_text = "\n".join(p.text for p in doc.paragraphs)
            self.assertIn("Minutes of Meeting", full_text)
            self.assertIn("A. Meeting Notes", full_text)
            self.assertIn("B. Action Plan", full_text)

    @unittest.skipUnless(HAS_FASTAPI, "fastapi not installed in local Python environment")
    def test_web_app_routes(self) -> None:
        from fastapi.testclient import TestClient
        from app.config import Settings
        from app.main import create_app

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(
                data_dir=root,
                inbox_dir=root / "inbox",
                work_dir=root / "work",
                reports_dir=root / "reports",
                brand_dir=root / "brand",
                db_path=root / "jobs.db",
                app_port=8082,
                llm_provider="ollama",
                ollama_url="http://localhost:11434",
                ollama_model="qwen3:4b",
                ollama_num_ctx=4096,
                openai_api_base="",
                openai_api_key="",
                openai_model="gpt-4o-mini",
                whisper_model="base",
                default_language="auto",
                enable_diarization=False,
                diarization_threshold=0.5,
                diarization_cache_dir=root / "cache",
                cpu_threads=2,
                sample_fps=0.5,
                max_keyframes=30,
                admin_user="admin",
                admin_password="secret",
                session_secret="test-secret",
                max_upload_mb=100,
            )
            app = create_app(custom_settings=settings, start_worker=False)
            client = TestClient(app)
            self.assertEqual(client.get("/health").status_code, 200)


if __name__ == "__main__":
    unittest.main()
