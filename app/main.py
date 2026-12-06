"""FastAPI Web GUI and API for BN-MOM-Tool (Bright Nexus Minutes of Meeting)."""

from __future__ import annotations

import json
import re
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.auth import SESSION_COOKIE_NAME, create_session_token, is_authenticated, verify_credentials
from app.brand import BrandProfile, get_logo_data_uri, load_brand_profile, save_brand_profile
from app.config import Settings, ensure_data_dirs, load_settings
from app.db import create_job, delete_job, get_job, init_db, list_jobs, update_job_progress
from app.pipeline.render_bn import normalize_bn_mom, render_bn_docx
from app.pipeline.summarize import write_all_mom_outputs
from app.worker import JobWorker

MEDIA_EXTENSIONS = {".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".mp3", ".wav", ".m4a"}
TRANSCRIPT_EXTENSIONS = {".txt", ".vtt", ".srt", ".md"}
ALLOWED_EXTENSIONS = MEDIA_EXTENSIONS | TRANSCRIPT_EXTENSIONS
LOGO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".svg"}
SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def sanitize_filename(name: str) -> str:
    base = Path(name).name
    cleaned = SAFE_NAME_RE.sub("_", base).strip("._")
    return cleaned or "meeting.mp4"


def create_app(custom_settings: Settings | None = None, start_worker: bool = True) -> FastAPI:
    settings = custom_settings or load_settings()
    ensure_data_dirs(settings)
    uploads_dir = settings.data_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    init_db(settings.db_path)

    worker = JobWorker(settings)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if start_worker:
            worker.start()
        try:
            yield
        finally:
            if start_worker:
                worker.stop()

    app = FastAPI(title="BN-MOM-Tool — Bright Nexus Minutes of Meeting", lifespan=lifespan)

    def require_page_auth(request: Request) -> RedirectResponse | None:
        if not is_authenticated(request, settings.session_secret, settings.admin_user):
            return RedirectResponse(url="/login", status_code=303)
        return None

    def require_api_auth(request: Request) -> None:
        if not is_authenticated(request, settings.session_secret, settings.admin_user):
            raise HTTPException(status_code=401, detail="Authentication required")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        if is_authenticated(request, settings.session_secret, settings.admin_user):
            return RedirectResponse(url="/", status_code=303)
        return templates.TemplateResponse(request, "login.html", {"error": None})

    @app.post("/login")
    def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
        if not verify_credentials(username, password, settings.admin_user, settings.admin_password):
            return templates.TemplateResponse(
                request,
                "login.html",
                {"error": "Invalid username or password."},
                status_code=401,
            )
        token = create_session_token(settings.admin_user, settings.session_secret)
        resp = RedirectResponse(url="/", status_code=303)
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=60 * 60 * 24 * 7,
        )
        return resp

    @app.post("/logout")
    def logout():
        resp = RedirectResponse(url="/login", status_code=303)
        resp.delete_cookie(SESSION_COOKIE_NAME)
        return resp

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        redir = require_page_auth(request)
        if redir:
            return redir
        inbox_files = sorted(
            f.name
            for f in settings.inbox_dir.iterdir()
            if f.is_file() and f.suffix.lower() in ALLOWED_EXTENSIONS
        )
        jobs = list_jobs(settings.db_path)
        active_llm = (
            settings.openai_model
            if settings.llm_provider == "openai_compat" and settings.openai_api_base
            else settings.ollama_model
        )
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "user": settings.admin_user,
                "inbox_files": inbox_files,
                "jobs": jobs,
                "active_llm": active_llm,
                "whisper_model": settings.whisper_model,
                "diarization_enabled": settings.enable_diarization,
                "app_port": settings.app_port,
            },
        )

    @app.get("/brand", response_class=HTMLResponse)
    def brand_settings_page(request: Request):
        redir = require_page_auth(request)
        if redir:
            return redir
        brand = load_brand_profile(settings.brand_dir)
        return templates.TemplateResponse(
            request,
            "brand.html",
            {
                "brand": brand,
                "logo_uri": get_logo_data_uri(settings.brand_dir, brand),
            },
        )

    @app.get("/api/brand")
    def api_get_brand(request: Request):
        require_api_auth(request)
        brand = load_brand_profile(settings.brand_dir)
        return JSONResponse({"brand": brand.__dict__, "logo_uri": get_logo_data_uri(settings.brand_dir, brand)})

    @app.post("/api/brand")
    def api_save_brand(request: Request, payload: dict[str, Any] = Body(...)):
        require_api_auth(request)
        current = load_brand_profile(settings.brand_dir)
        for field in (
            "classification",
            "company_short",
            "company_legal",
            "company_reg",
            "address",
            "phone",
            "fax",
            "email",
            "website",
            "closing_note",
        ):
            if field in payload and isinstance(payload[field], str):
                setattr(current, field, payload[field].strip())
        save_brand_profile(settings.brand_dir, current)
        return JSONResponse({"saved": True, "brand": current.__dict__})

    @app.post("/api/brand/logo")
    async def api_upload_logo(request: Request, file: UploadFile = File(...)):
        require_api_auth(request)
        safe_name = sanitize_filename(file.filename or "logo.png")
        ext = Path(safe_name).suffix.lower()
        if ext not in LOGO_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"Unsupported logo type: {ext}")
        dest_name = f"custom_logo{ext}"
        dest = settings.brand_dir / dest_name
        data = await file.read()
        if len(data) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Logo exceeds 5 MB limit")
        settings.brand_dir.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

        brand = load_brand_profile(settings.brand_dir)
        brand.custom_logo_filename = dest_name
        save_brand_profile(settings.brand_dir, brand)
        return JSONResponse({"saved": True, "logo_uri": get_logo_data_uri(settings.brand_dir, brand)})

    @app.get("/api/jobs")
    def api_list_jobs(request: Request):
        require_api_auth(request)
        return JSONResponse({"jobs": list_jobs(settings.db_path)})

    @app.get("/api/inbox")
    def api_list_inbox(request: Request):
        require_api_auth(request)
        files = []
        for f in sorted(settings.inbox_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in ALLOWED_EXTENSIONS:
                files.append({"name": f.name, "size_mb": round(f.stat().st_size / (1024 * 1024), 1)})
        return JSONResponse({"files": files})

    @app.post("/api/upload")
    async def api_upload(
        request: Request,
        file: UploadFile = File(...),
        meeting_title: str = Form(""),
        meeting_date: str = Form(""),
        start_time: str = Form(""),
        end_time: str = Form(""),
        venue: str = Form(""),
        ref_no: str = Form(""),
        prepared_by: str = Form(""),
        recorded_by: str = Form(""),
        next_meeting_date: str = Form(""),
        client_org: str = Form(""),
        bn_attendees: str = Form(""),
        client_attendees: str = Form(""),
        internal_attendees: str = Form(""),
        absentees: str = Form(""),
        attendees: str = Form(""),
        agenda: str = Form(""),
        language: str = Form("auto"),
        expected_speakers: int = Form(0),
    ):
        require_api_auth(request)
        safe_name = sanitize_filename(file.filename or "meeting.mp4")
        ext = Path(safe_name).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"Unsupported file type: {ext}")

        source_type = "transcript" if ext in TRANSCRIPT_EXTENSIONS else "media"
        job_id = uuid.uuid4().hex[:12]
        dest = uploads_dir / f"{job_id}_{safe_name}"
        max_bytes = settings.max_upload_mb * 1024 * 1024
        written = 0

        try:
            with dest.open("wb") as out:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > max_bytes:
                        raise HTTPException(status_code=413, detail="Upload exceeds MAX_UPLOAD_MB limit")
                    out.write(chunk)
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        finally:
            await file.close()

        create_job(
            settings.db_path,
            job_id,
            safe_name,
            str(dest),
            source_type=source_type,
            meeting_title=meeting_title,
            meeting_date=meeting_date,
            start_time=start_time,
            end_time=end_time,
            venue=venue,
            ref_no=ref_no,
            prepared_by=prepared_by,
            recorded_by=recorded_by,
            next_meeting_date=next_meeting_date,
            client_org=client_org,
            bn_attendees=bn_attendees,
            client_attendees=client_attendees,
            internal_attendees=internal_attendees,
            absentees=absentees,
            attendees=attendees,
            agenda=agenda,
            language=language,
            expected_speakers=expected_speakers,
        )
        return JSONResponse({"job_id": job_id, "filename": safe_name, "source_type": source_type})

    @app.post("/api/transcript-paste")
    def api_paste_transcript(
        request: Request,
        transcript_text: str = Form(...),
        meeting_title: str = Form(""),
        meeting_date: str = Form(""),
        start_time: str = Form(""),
        end_time: str = Form(""),
        venue: str = Form(""),
        ref_no: str = Form(""),
        prepared_by: str = Form(""),
        recorded_by: str = Form(""),
        next_meeting_date: str = Form(""),
        client_org: str = Form(""),
        bn_attendees: str = Form(""),
        client_attendees: str = Form(""),
        internal_attendees: str = Form(""),
        absentees: str = Form(""),
        attendees: str = Form(""),
        agenda: str = Form(""),
    ):
        require_api_auth(request)
        cleaned = transcript_text.strip()
        if not cleaned:
            raise HTTPException(status_code=400, detail="Transcript text cannot be empty")

        job_id = uuid.uuid4().hex[:12]
        safe_title = sanitize_filename((meeting_title or "pasted_transcript")[:50])
        safe_name = f"{Path(safe_title).stem}.txt"
        dest = uploads_dir / f"{job_id}_{safe_name}"
        dest.write_text(cleaned, encoding="utf-8")

        create_job(
            settings.db_path,
            job_id,
            safe_name,
            str(dest),
            source_type="transcript",
            meeting_title=meeting_title,
            meeting_date=meeting_date,
            start_time=start_time,
            end_time=end_time,
            venue=venue,
            ref_no=ref_no,
            prepared_by=prepared_by,
            recorded_by=recorded_by,
            next_meeting_date=next_meeting_date,
            client_org=client_org,
            bn_attendees=bn_attendees,
            client_attendees=client_attendees,
            internal_attendees=internal_attendees,
            absentees=absentees,
            attendees=attendees,
            agenda=agenda,
        )
        return JSONResponse({"job_id": job_id, "filename": safe_name, "source_type": "transcript"})

    @app.post("/api/jobs/from-inbox")
    def api_from_inbox(
        request: Request,
        filename: str = Form(...),
        meeting_title: str = Form(""),
        meeting_date: str = Form(""),
        start_time: str = Form(""),
        end_time: str = Form(""),
        venue: str = Form(""),
        ref_no: str = Form(""),
        prepared_by: str = Form(""),
        recorded_by: str = Form(""),
        next_meeting_date: str = Form(""),
        client_org: str = Form(""),
        bn_attendees: str = Form(""),
        client_attendees: str = Form(""),
        internal_attendees: str = Form(""),
        absentees: str = Form(""),
        attendees: str = Form(""),
        agenda: str = Form(""),
        language: str = Form("auto"),
        expected_speakers: int = Form(0),
    ):
        require_api_auth(request)
        safe_name = Path(filename).name
        candidate = (settings.inbox_dir / safe_name).resolve()
        if not candidate.is_file() or candidate.parent != settings.inbox_dir.resolve():
            raise HTTPException(status_code=404, detail="File not found in inbox")
        ext = candidate.suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(status_code=400, detail="Unsupported file extension")

        source_type = "transcript" if ext in TRANSCRIPT_EXTENSIONS else "media"
        job_id = uuid.uuid4().hex[:12]
        create_job(
            settings.db_path,
            job_id,
            safe_name,
            str(candidate),
            source_type=source_type,
            meeting_title=meeting_title,
            meeting_date=meeting_date,
            start_time=start_time,
            end_time=end_time,
            venue=venue,
            ref_no=ref_no,
            prepared_by=prepared_by,
            recorded_by=recorded_by,
            next_meeting_date=next_meeting_date,
            client_org=client_org,
            bn_attendees=bn_attendees,
            client_attendees=client_attendees,
            internal_attendees=internal_attendees,
            absentees=absentees,
            attendees=attendees,
            agenda=agenda,
            language=language,
            expected_speakers=expected_speakers,
        )
        return JSONResponse({"job_id": job_id, "filename": safe_name, "source_type": source_type})

    @app.delete("/api/jobs/{job_id}")
    def api_delete_job(request: Request, job_id: str):
        require_api_auth(request)
        job = get_job(settings.db_path, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        if job["status"] == "running":
            raise HTTPException(status_code=409, detail="Cannot delete a running job")

        video_path = Path(job["video_path"])
        if video_path.parent == uploads_dir and video_path.exists():
            video_path.unlink(missing_ok=True)
        shutil.rmtree(settings.reports_dir / job_id, ignore_errors=True)
        shutil.rmtree(settings.work_dir / job_id, ignore_errors=True)
        delete_job(settings.db_path, job_id)
        return JSONResponse({"deleted": job_id})

    @app.get("/reports/{job_id}", response_class=HTMLResponse)
    def view_report(request: Request, job_id: str):
        redir = require_page_auth(request)
        if redir:
            return redir
        job = get_job(settings.db_path, job_id)
        if not job or job["status"] != "done" or not job.get("report_html_path"):
            raise HTTPException(status_code=404, detail="MoM report not ready")
        html_path = Path(job["report_html_path"])
        if not html_path.is_file():
            raise HTTPException(status_code=404, detail="MoM HTML missing")
        return templates.TemplateResponse(
            request,
            "report.html",
            {"job": job, "report_body": html_path.read_text(encoding="utf-8")},
        )

    @app.get("/api/jobs/{job_id}/mom")
    def api_get_mom(request: Request, job_id: str):
        require_api_auth(request)
        job = get_job(settings.db_path, job_id)
        if not job or not job.get("report_json_path"):
            raise HTTPException(status_code=404, detail="MoM JSON not found")
        json_path = Path(job["report_json_path"])
        if not json_path.is_file():
            raise HTTPException(status_code=404, detail="JSON file missing")
        data = json.loads(json_path.read_text(encoding="utf-8"))
        return JSONResponse(data)

    @app.put("/api/jobs/{job_id}/mom")
    def api_update_mom(request: Request, job_id: str, payload: dict[str, Any] = Body(...)):
        require_api_auth(request)
        job = get_job(settings.db_path, job_id)
        if not job or not job.get("report_json_path"):
            raise HTTPException(status_code=404, detail="MoM job not found")
        json_path = Path(job["report_json_path"])
        if not json_path.is_file():
            raise HTTPException(status_code=404, detail="MoM JSON file missing")

        existing = json.loads(json_path.read_text(encoding="utf-8"))
        brand = load_brand_profile(settings.brand_dir)
        incoming_mom = payload.get("bn_mom") if isinstance(payload.get("bn_mom"), dict) else payload
        normalized = normalize_bn_mom(incoming_mom, incoming_mom.get("metadata") or {}, brand)

        report_dir = settings.reports_dir / job_id
        outputs = write_all_mom_outputs(
            report_dir=report_dir,
            job_id=job_id,
            bn_mom=normalized,
            brand_dir=settings.brand_dir,
            transcript_segments=existing.get("transcript_segments") or [],
            visual_flags=existing.get("visual_flags") or [],
            warning_banner=existing.get("warning_banner") or "",
        )
        update_job_progress(
            settings.db_path,
            job_id,
            report_md_path=str(outputs["md"]),
            report_html_path=str(outputs["html"]),
            report_json_path=str(outputs["json"]),
            report_docx_path=str(outputs["docx"]) if "docx" in outputs else None,
            message="BN MoM updated",
        )
        return JSONResponse({"updated": True, "bn_mom": normalized, "has_docx": "docx" in outputs})

    @app.get("/api/jobs/{job_id}/report.docx")
    def download_docx(request: Request, job_id: str):
        require_api_auth(request)
        job = get_job(settings.db_path, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")

        docx_path = Path(job["report_docx_path"]) if job.get("report_docx_path") else (settings.reports_dir / job_id / "mom.docx")
        if not docx_path.is_file():
            json_path = Path(job["report_json_path"]) if job.get("report_json_path") else None
            if not json_path or not json_path.is_file():
                raise HTTPException(status_code=404, detail="DOCX MoM not found")
            data = json.loads(json_path.read_text(encoding="utf-8"))
            brand = load_brand_profile(settings.brand_dir)
            try:
                render_bn_docx(data["bn_mom"], brand, settings.brand_dir, docx_path)
            except ImportError as exc:
                raise HTTPException(status_code=501, detail="python-docx is not installed on this server") from exc

        stem = sanitize_filename(job.get("meeting_title") or Path(job["filename"]).stem)
        return FileResponse(
            path=docx_path,
            filename=f"{stem}_MoM.docx",
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    @app.get("/api/jobs/{job_id}/report.md")
    def download_markdown(request: Request, job_id: str):
        require_api_auth(request)
        job = get_job(settings.db_path, job_id)
        if not job or not job.get("report_md_path"):
            raise HTTPException(status_code=404, detail="Markdown MoM not found")
        md_path = Path(job["report_md_path"])
        if not md_path.is_file():
            raise HTTPException(status_code=404, detail="Markdown file missing")
        stem = sanitize_filename(job.get("meeting_title") or Path(job["filename"]).stem)
        return FileResponse(path=md_path, filename=f"{stem}_MoM.md", media_type="text/markdown")

    @app.get("/api/jobs/{job_id}/report.json")
    def download_json(request: Request, job_id: str):
        require_api_auth(request)
        job = get_job(settings.db_path, job_id)
        if not job or not job.get("report_json_path"):
            raise HTTPException(status_code=404, detail="JSON MoM not found")
        json_path = Path(job["report_json_path"])
        if not json_path.is_file():
            raise HTTPException(status_code=404, detail="JSON file missing")
        stem = sanitize_filename(job.get("meeting_title") or Path(job["filename"]).stem)
        return FileResponse(path=json_path, filename=f"{stem}_MoM.json", media_type="application/json")

    @app.get("/api/jobs/{job_id}/transcript.txt")
    def download_transcript(request: Request, job_id: str):
        require_api_auth(request)
        job = get_job(settings.db_path, job_id)
        if not job or not job.get("transcript_txt_path"):
            raise HTTPException(status_code=404, detail="Transcript not found")
        txt_path = Path(job["transcript_txt_path"])
        if not txt_path.is_file():
            raise HTTPException(status_code=404, detail="Transcript file missing")
        stem = sanitize_filename(job.get("meeting_title") or Path(job["filename"]).stem)
        return FileResponse(path=txt_path, filename=f"{stem}_transcript.txt", media_type="text/plain")

    @app.get("/reports/{job_id}/frames/{frame_name}")
    def serve_frame(request: Request, job_id: str, frame_name: str):
        require_api_auth(request)
        safe_frame = Path(frame_name).name
        frames_dir = (settings.reports_dir / job_id / "frames").resolve()
        frame_path = (frames_dir / safe_frame).resolve()
        if frame_path.parent != frames_dir or not frame_path.is_file():
            raise HTTPException(status_code=404, detail="Frame not found")
        return FileResponse(path=frame_path, media_type="image/png")

    return app
