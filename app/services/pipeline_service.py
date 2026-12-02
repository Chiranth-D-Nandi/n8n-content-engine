import os
import time
import json
import asyncio
import threading
from pathlib import Path
from typing import Dict, Any, List
from datetime import datetime

from app.core.config import settings
from app.core.logging import logger
from app.schemas.job import JobStatus, PipelineStage
from app.repositories.job_repository import JobRepository
from app.repositories.channel_repository import ChannelRepository
from services.whisper_service.client import WhisperClient
from services.video_gateway.gateway import VideoGenerationGateway
from database.db import ContentEngineDatabase
from research.aggregator import TrendAggregator
from pipeline.llm import GeminiClient
from pipeline.generator import ContentGenerator
from pipeline.editor import VideoEditor, EditJob
from pipeline.reel_styles import get_style
from observability.tracing import get_tracer
from observability.metrics import (
    STAGE_DURATION_SECONDS,
    JOB_DURATION_SECONDS,
    JOBS_COMPLETED_TOTAL,
    JOBS_FAILED_TOTAL,
    JOBS_RUNNING_GAUGE,
    JOBS_QUEUED_GAUGE,
    JOB_RETRIES_TOTAL,
)


_gauge_lock = threading.Lock()


def _safe_dec_gauge(gauge) -> None:
    """Decrement a Prometheus Gauge without ever dropping below 0."""
    with _gauge_lock:
        current = gauge._value.get()
        gauge.set(max(0.0, current - 1.0))


class PipelineService:
    def __init__(
        self,
        job_repo: JobRepository = None,
        channel_repo: ChannelRepository = None,
    ):
        self.job_repo = job_repo or JobRepository()
        self.channel_repo = channel_repo or ChannelRepository()
        self.whisper_client = WhisperClient()
        self.video_gateway = VideoGenerationGateway()
        self.tracer = get_tracer()

    def execute_job(self, job_id: str, payload: dict, task_instance=None) -> Dict[str, Any]:
        """
        Executes complete asynchronous reel pipeline for job_id.
        """
        start_time = time.time()
        channel_id = payload.get("channel_id")
        _safe_dec_gauge(JOBS_QUEUED_GAUGE)
        JOBS_RUNNING_GAUGE.inc()
        
        self.job_repo.update_job_status(
            job_id=job_id,
            status=JobStatus.RUNNING,
            stage=PipelineStage.INIT,
            progress=5,
            backend_used=settings.VIDEO_BACKEND
        )
        if settings.VIDEO_BACKEND == "MOCK":
            logger.info(f"[MOCK] Job {job_id} executing with VIDEO_BACKEND=MOCK (simulated video output, no GPU inference).")
        if settings.LOW_MEMORY_MODE:
            logger.info(f"[HEURISTIC_FALLBACK] Job {job_id} running with LOW_MEMORY_MODE=true (heuristic subtitle timing instead of live Whisper).")
        
        try:
            # 1. Resolve Channel
            channel = self.channel_repo.get_channel(channel_id)
            if not channel:
                raise ValueError(f"Channel '{channel_id}' not found in configuration or genres.")
                
            # Apply payload overrides
            if payload.get("reel_count"):
                channel["reels_per_day"] = int(payload["reel_count"])
                
            custom_style = payload.get("subtitle_style")
            if custom_style:
                style_name = f"custom_{job_id[:8]}"
                self.channel_repo.save_caption_style(style_name, custom_style)
                channel["caption_style"] = style_name

            topic_override = payload.get("topic_override", "").strip()

            # 2. Stage: Research & Script
            topic, script = self._stage_research_and_script(
                job_id=job_id,
                channel=channel,
                topic_override=topic_override
            )

            # 3. Stage: Audio (TTS)
            audio_path = self._stage_audio_generation(
                job_id=job_id,
                channel=channel,
                script=script
            )

            # 4. Stage: Video Generation (Pluggable Gateway)
            video_path, video_meta = self._stage_video_generation(
                job_id=job_id,
                channel=channel,
                script=script
            )

            # 5. Stage: Subtitles (Whisper BentoML Microservice / Aligned)
            subtitles_path = self._stage_subtitles_generation(
                job_id=job_id,
                channel=channel,
                audio_path=audio_path,
                script=script
            )

            # 6. Stage: Video Composition (FFmpeg)
            final_path = self._stage_composition(
                job_id=job_id,
                channel=channel,
                audio_path=audio_path,
                video_path=video_path,
                subtitles_path=subtitles_path,
                topic=topic,
                script=script
            )

            total_duration = time.time() - start_time
            size_mb = round(final_path.stat().st_size / 1024 / 1024, 2) if final_path.exists() else 0.0

            outputs = [{
                "topic": topic,
                "file": str(final_path),
                "size_mb": size_mb,
                "errors": []
            }]

            self.job_repo.complete_job(
                job_id=job_id,
                outputs=outputs,
                failed_reels=[],
                duration_seconds=round(total_duration, 2),
                backend_used=video_meta.get("backend", settings.VIDEO_BACKEND)
            )

            JOBS_COMPLETED_TOTAL.labels(
                channel_id=channel_id,
                backend=video_meta.get("backend", settings.VIDEO_BACKEND)
            ).inc()
            JOB_DURATION_SECONDS.labels(
                channel_id=channel_id,
                backend=video_meta.get("backend", settings.VIDEO_BACKEND)
            ).observe(total_duration)

            actual_backend = video_meta.get("backend", settings.VIDEO_BACKEND)
            mode_tags = []
            if actual_backend == "MOCK":
                mode_tags.append("[MOCK]")
            if settings.LOW_MEMORY_MODE:
                mode_tags.append("[HEURISTIC_FALLBACK]")
            tag_prefix = f"{' '.join(mode_tags)} " if mode_tags else ""
            logger.info(
                f"{tag_prefix}Job {job_id} completed in {total_duration:.2f}s "
                f"(video_backend={actual_backend})! Output: {final_path}"
            )
            return self.job_repo.get_job(job_id)

        except Exception as e:
            total_duration = time.time() - start_time
            error_msg = str(e)
            error_type = type(e).__name__
            
            logger.error(f"Job {job_id} failed: {error_msg}", exc_info=True)
            self.job_repo.update_job_status(
                job_id=job_id,
                status=JobStatus.FAILED,
                stage=PipelineStage.FAILED,
                error=error_msg,
                error_type=error_type,
            )
            
            JOBS_FAILED_TOTAL.labels(channel_id=channel_id or "unknown", error_type=error_type).inc()
            
            # Check if retryable by Celery
            if task_instance and hasattr(task_instance, "request") and task_instance.request.retries < task_instance.max_retries:
                # Do not retry permanent validation errors
                if not isinstance(e, (ValueError, FileNotFoundError)):
                    JOB_RETRIES_TOTAL.labels(stage="pipeline_retry").inc()
                    JOBS_QUEUED_GAUGE.inc()
                    raise task_instance.retry(exc=e)
                    
            return self.job_repo.get_job(job_id)

        finally:
            _safe_dec_gauge(JOBS_RUNNING_GAUGE)

    def _stage_research_and_script(self, job_id: str, channel: dict, topic_override: str) -> tuple[str, dict]:
        stage_start = time.time()
        self.job_repo.update_job_status(job_id=job_id, status=JobStatus.RUNNING, stage=PipelineStage.RESEARCH, progress=15)
        
        with self.tracer.start_as_current_span("stage.research_and_script") as span:
            span.set_attribute("stage", "research_and_script")
            try:
                apis = {
                    "gemini_api_key": settings.GEMINI_API_KEY,
                    "youtube_api_key": settings.YOUTUBE_API_KEY,
                }
                config = {"apis": apis, "channels": [channel], "caption_styles": self.channel_repo.list_caption_styles()}
                
                db = ContentEngineDatabase(settings.DATABASE_PATH)
                aggregator = TrendAggregator(config, db)
                llm = GeminiClient(api_key=settings.GEMINI_API_KEY or "dummy_key")
                generator = ContentGenerator(llm, db, aggregator)
                
                # Execute async topic & script generation
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    if topic_override:
                        topic = topic_override
                        topic_data = {
                            "topic": topic,
                            "angle": "Direct user requested topic",
                            "hook_type": "curiosity_gap",
                            "inspired_by": "User Input"
                        }
                    else:
                        topics = loop.run_until_complete(
                            generator.generate_topics_for_channel(channel, user_keyword="")
                        )
                        topic_data = topics[0] if topics else {
                            "topic": f"The hidden truth about {channel['niche']}",
                            "angle": "Insider perspective",
                            "hook_type": "curiosity_gap"
                        }
                        topic = topic_data["topic"]

                    self.job_repo.update_job_status(job_id=job_id, status=JobStatus.RUNNING, stage=PipelineStage.SCRIPT, progress=30)
                    try:
                        script = loop.run_until_complete(
                            asyncio.wait_for(
                                generator.generate_script(channel, topic_data, user_keyword=topic_override),
                                timeout=15.0
                            )
                        )
                    except Exception as gen_err:
                        logger.warning(f"Script generation fallback triggered ({gen_err}). Generating fallback script...")
                        script = generator._fallback_script(
                            topic=topic,
                            duration=channel.get("duration_seconds", 60),
                            reel_style_name=channel.get("reel_style", "documentary")
                        )
                        try:
                            script_id = generator.db.store_script(
                                channel_id=channel["id"],
                                topic=topic,
                                script=script
                            )
                            script["id"] = script_id
                        except Exception:
                            pass
                finally:
                    loop.close()

                duration = time.time() - stage_start
                STAGE_DURATION_SECONDS.labels(stage="research_and_script").observe(duration)
                self.job_repo.record_stage(job_id, "research_and_script", "complete", duration)
                return topic, script

            except Exception as e:
                duration = time.time() - stage_start
                self.job_repo.record_stage(job_id, "research_and_script", "failed", duration, str(e))
                raise

    def _stage_audio_generation(self, job_id: str, channel: dict, script: dict) -> Path:
        stage_start = time.time()
        self.job_repo.update_job_status(job_id=job_id, status=JobStatus.RUNNING, stage=PipelineStage.AUDIO, progress=45)
        
        with self.tracer.start_as_current_span("stage.audio_generation") as span:
            span.set_attribute("stage", "audio_generation")
            output_path = Path("temp") / f"{job_id}_audio.mp3"
            output_path.parent.mkdir(parents=True, exist_ok=True)

            try:
                import edge_tts
                voice = channel.get("voice_preset", "en-US-ChristopherNeural")
                full_text = script.get("full_script") or (
                    f"{script.get('hook', '')}. {script.get('body', '')}. {script.get('cta', '')}."
                )

                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    communicate = edge_tts.Communicate(full_text, voice)
                    loop.run_until_complete(
                        asyncio.wait_for(communicate.save(str(output_path)), timeout=12.0)
                    )
                finally:
                    loop.close()

                duration = time.time() - stage_start
                STAGE_DURATION_SECONDS.labels(stage="audio_generation").observe(duration)
                self.job_repo.record_stage(job_id, "audio_generation", "complete", duration)
                return output_path

            except Exception as e:
                logger.warning(f"Edge TTS synthesis error ({e}). Generating fallback audio...")
                try:
                    import subprocess
                    cmd = [
                        "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                        "-t", "10", "-q:a", "9", "-acodec", "libmp3lame", str(output_path)
                    ]
                    subprocess.run(cmd, check=True, capture_output=True)
                    duration = time.time() - stage_start
                    self.job_repo.record_stage(job_id, "audio_generation", "fallback", duration)
                    return output_path
                except Exception as fb_err:
                    duration = time.time() - stage_start
                    self.job_repo.record_stage(job_id, "audio_generation", "failed", duration, str(e))
                    raise

    def _stage_video_generation(self, job_id: str, channel: dict, script: dict) -> tuple[Path, dict]:
        stage_start = time.time()
        self.job_repo.update_job_status(job_id=job_id, status=JobStatus.RUNNING, stage=PipelineStage.VIDEO, progress=60)
        
        with self.tracer.start_as_current_span("stage.video_generation") as span:
            span.set_attribute("stage", "video_generation")
            try:
                video_prompt = script.get("video_prompt") or f"Cinematic scene representing {channel.get('niche')}"
                output_path = Path("temp") / f"{job_id}_video.mp4"
                output_path.parent.mkdir(parents=True, exist_ok=True)

                if self.video_gateway.backend_type == "MOCK":
                    logger.info(f"[MOCK] Job {job_id} generating simulated video (VIDEO_BACKEND=MOCK, no GPU inference).")

                result = self.video_gateway.generate_video(
                    prompt=video_prompt,
                    output_path=output_path,
                    num_frames=49,
                    num_inference_steps=30
                )

                duration = time.time() - stage_start
                STAGE_DURATION_SECONDS.labels(stage="video_generation").observe(duration)
                self.job_repo.record_stage(job_id, "video_generation", "complete", duration)
                return Path(result.video_path), result.dict()

            except Exception as e:
                if settings.ALLOW_VIDEO_FALLBACK:
                    logger.warning(
                        f"[MOCK] Video generation via {self.video_gateway.backend_type} failed ({e}). "
                        f"Falling back to simulated MockVideoBackend canvas..."
                    )
                    try:
                        from services.video_gateway.backends.mock_backend import MockVideoBackend
                        fallback_backend = MockVideoBackend()
                        result = fallback_backend.generate(
                            prompt=video_prompt,
                            output_path=output_path,
                            num_frames=49,
                            num_inference_steps=30
                        )
                        duration = time.time() - stage_start
                        STAGE_DURATION_SECONDS.labels(stage="video_generation").observe(duration)
                        self.job_repo.record_stage(
                            job_id, "video_generation", "fallback", duration,
                            f"Fell back from {self.video_gateway.backend_type}: {e}"
                        )
                        return Path(result.video_path), result.dict()
                    except Exception as fb_err:
                        duration = time.time() - stage_start
                        self.job_repo.record_stage(job_id, "video_generation", "failed", duration, str(fb_err))
                        raise
                else:
                    duration = time.time() - stage_start
                    self.job_repo.record_stage(job_id, "video_generation", "failed", duration, str(e))
                    raise

    def _stage_subtitles_generation(self, job_id: str, channel: dict, audio_path: Path, script: dict = None) -> Path:
        stage_start = time.time()
        self.job_repo.update_job_status(job_id=job_id, status=JobStatus.RUNNING, stage=PipelineStage.SUBTITLES, progress=75)
        
        with self.tracer.start_as_current_span("stage.subtitles_generation") as span:
            span.set_attribute("stage", "subtitles_generation")
            try:
                # Transcribe via Whisper BentoML Microservice or heuristic even-duration alignment
                if settings.LOW_MEMORY_MODE:
                    logger.info(f"[HEURISTIC_FALLBACK] Job {job_id} using heuristic subtitle alignment (LOW_MEMORY_MODE=true; live Whisper skipped).")
                text_hint = None
                if script:
                    text_hint = script.get("full_script") or f"{script.get('hook', '')}. {script.get('body', '')}. {script.get('cta', '')}."
                words = self.whisper_client.transcribe(audio_path=audio_path, language="en", text_hint=text_hint)
                
                subtitle_path = Path("temp") / f"{job_id}_subs.ass"
                subtitle_path.parent.mkdir(parents=True, exist_ok=True)

                styles = self.channel_repo.list_caption_styles()
                style_name = channel.get("caption_style", "bold_white")
                style = styles.get(style_name, {
                    "font": "Arial Black", "font_size": 80, "primary_color": "#FFFFFF",
                    "stroke_color": "#000000", "stroke_width": 4, "position": "center",
                    "bold": True, "italic": False
                })

                editor = VideoEditor({"caption_styles": styles})
                chunks = editor._build_chunks(words, chunk_size=3)
                editor._write_ass_file(chunks, subtitle_path, style)

                duration = time.time() - stage_start
                STAGE_DURATION_SECONDS.labels(stage="subtitles_generation").observe(duration)
                self.job_repo.record_stage(job_id, "subtitles_generation", "complete", duration)
                return subtitle_path

            except Exception as e:
                logger.warning(f"Subtitles generation skipped or failed ({e}). Proceeding without subtitles.")
                duration = time.time() - stage_start
                self.job_repo.record_stage(job_id, "subtitles_generation", "skipped", duration, str(e))
                return None

    def _stage_composition(
        self,
        job_id: str,
        channel: dict,
        audio_path: Path,
        video_path: Path,
        subtitles_path: Path,
        topic: str,
        script: dict
    ) -> Path:
        stage_start = time.time()
        self.job_repo.update_job_status(job_id=job_id, status=JobStatus.RUNNING, stage=PipelineStage.COMPOSITION, progress=90)
        
        with self.tracer.start_as_current_span("stage.composition") as span:
            span.set_attribute("stage", "composition")
            try:
                output_dir = Path("outputs") / channel["id"]
                output_dir.mkdir(parents=True, exist_ok=True)
                output_path = output_dir / f"reel_{job_id}.mp4"

                styles = self.channel_repo.list_caption_styles()
                editor = VideoEditor({"caption_styles": styles})

                edit_job = EditJob(
                    job_id=job_id,
                    channel_id=channel["id"],
                    topic=topic,
                    script=script,
                    audio_path=audio_path,
                    video_path=video_path,
                    subtitle_path=subtitles_path
                )

                # Execute FFmpeg composition safely
                edit_job = editor._compose_with_video(edit_job, output_path)

                duration = time.time() - stage_start
                STAGE_DURATION_SECONDS.labels(stage="composition").observe(duration)
                self.job_repo.record_stage(job_id, "composition", "complete", duration)
                return output_path

            except Exception as e:
                duration = time.time() - stage_start
                self.job_repo.record_stage(job_id, "composition", "failed", duration, str(e))
                raise
