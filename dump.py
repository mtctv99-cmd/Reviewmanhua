async def run(
        self,
        mode: str,
        engine: str,
        voice_id: str,
        *,
        ref_audio_path: str = "",
        ref_text: str = "",
        omnivoice_num_step: int | None = None,
        omnivoice_guidance_scale: float | None = None,
        skip_existing_per_frame_files: bool = False,
        progress_callback: ProgressCb | None = None,
        cancel_check=None,
    ):
        engine, voice_id, fallback_message = _resolve_available_tts_engine(engine, voice_id)
        root = _project_root(self._ps)
        tts_dir = root / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)

        frames = self._ps.list_frames()
        if not frames:
            raise ValueError("Không có dòng nào để đọc.")

        pipeline = self._ps.manager.get_pipeline_settings()
        tts_block = dict(pipeline.get("tts") or {})
        ref_audio = ref_text_resolved = ""
        if engine == "omnivoice":
            ref_audio, ref_text_resolved = self._resolve_voice_ref(
                voice_id, ref_audio_path, ref_text
            )
            omni_defaults = Settings.load_tts_tool_defaults()
            step_value = (
                omnivoice_num_step
                if omnivoice_num_step is not None
                else omni_defaults.get("omnivoice_num_step")
            )
            guidance_value = (
                omnivoice_guidance_scale
                if omnivoice_guidance_scale is not None
                else omni_defaults.get("omnivoice_guidance_scale")
            )
            self._omnivoice_num_step = Settings._clamp_omnivoice_num_step(step_value)
            self._omnivoice_guidance_scale = Settings._clamp_omnivoice_guidance(guidance_value)
            if not ref_audio or not ref_text_resolved:
                raise ValueError(
                    "OmniVoice: thiếu ref audio/text giọng. Mở TTS → chọn Vbee để app tạo ref, "
                    "hoặc đặt ref.mp3 + ref.txt vào data/vbee/f5_voice_refs/ngoc_huyen."
                )
            # Warm the cached OmniVoice model once before the first frame.
            # The adapter keeps this instance for the process lifetime so a
            # batch run does not reload model weights per frame.
            if progress_callback:
                progress_callback(
                    "OmniVoice đang load model lần đầu cho cả batch…",
                    3,
                    {"phase": "tts", "stage": "omnivoice_warmup", "progress": 3},
                )
            await asyncio.to_thread(get_omnivoice_model)

        if mode == "all":
            parts: list[str] = []
            for frame in frames:
                combined = _resolve_tts_source(frame)
                processed = _preprocess_tts_text(combined)
                if processed:
                    parts.append(processed)
            combined_text = "\n\n".join(parts)
            if not combined_text.strip():
                raise ValueError("Tất cả ô văn bản đang trống.")
            to_speak, truncated = soft_truncate(combined_text, MAX_COMBINED_TTS_CHARS)
            out_file = tts_dir / "combined.mp3"
            await self._synth_selected_engine(
                to_speak,
                engine,
                voice_id,
                out_file,
                ref_audio=ref_audio,
                ref_text=ref_text_resolved,
            )
            tts_block["combined"] = {
                "audio_path": _rel(out_file, root),
                "char_count": len(to_speak),
                "truncated": truncated,
                "engine": engine,
                "voice": DEFAULT_VBEE_VOICE_CODE if engine == "vbee" else voice_id,
            }
            pipeline["tts"] = tts_block
            self._ps.manager.project_settings["pipeline"] = pipeline
            self._ps.manager.mark_as_modified()
            self._ps.manager.save_project()
            yield {
                "mode": "all",
                "combined": tts_block["combined"],
                "frames": None,
                "engine_fallback": fallback_message,
            }
            return

        results: list[dict[str, Any]] = []
        reused_count = 0
        generated_count = 0
        skipped_count = 0
        metadata_changed = False
        total_frames = len(frames)
        for frame in frames:
            if callable(cancel_check) and cancel_check():
                raise asyncio.CancelledError()
            idx = int(frame.get("index", 0))
            combined = _resolve_tts_source(frame)
            txt = _preprocess_tts_text(combined)
            pct = 5 + int(((len(results) + 1) / max(1, total_frames)) * 25)
            if not txt:
                metadata_changed = self._set_frame_tts(idx, None) or metadata_changed
                skipped_count += 1
                res = {"frame_index": idx, "skipped": True, "reason": "empty"}
                results.append(res)
                yield res
                self._emit_tts_progress(
                    progress_callback,
                    message=f"TTS frame {idx + 1}/{total_frames}: bỏ qua vì trống.",
                    pct=pct,
                    frame_index=idx,
                    total_frames=total_frames,
                    reused_count=reused_count,
                    generated_count=generated_count,
                    skipped_count=skipped_count,
                    action="skipped",
                )
                continue

            out_file = tts_dir / f"frame_{idx:05d}.mp3"
            existing_meta = (
                self._existing_tts_meta(
                    idx,
                    txt,
                    out_file,
                    root=root,
                    engine=engine,
                    voice_id=voice_id,
                    ref_audio=ref_audio,
                    ref_text=ref_text_resolved,
                )
                if skip_existing_per_frame_files
                else None
            )
            if existing_meta is not None:
                metadata_changed = self._set_frame_tts(idx, existing_meta) or metadata_changed
                if hasattr(self._ps.manager, "get_project_data"):
                    rows = self._ps.manager.get_project_data()
                    if 0 <= idx < len(rows):
                        _im, _vr, _tr, _te, _zin = rows[idx]
                        new_sync = compute_frame_sync(
                            text=str(
                                _tr
                                or (frame.get("pipeline_state") or {}).get("narration_text")
                                or (frame.get("pipeline_state") or {}).get("caption")
                                or ""
                            ),
                            image_path=_im,
                            video_reup_path=_vr,
                            pipeline_state=dict(
                                frame.get("pipeline_state") or {}, tts=existing_meta
                            ),
                        )
                        self._ps.manager.update_frame_pipeline_state(
                            idx, {"sync": new_sync}, record_history=False, emit_change=False
                        )
                metadata_changed = (
                    self._write_manifest_if_changed(out_file, existing_meta) or metadata_changed
                )
                reused_count += 1
                res = {
                    "frame_index": idx,
                    "audio_path": existing_meta["audio_path"],
                    "skipped": False,
                    "reused_existing": True,
                }