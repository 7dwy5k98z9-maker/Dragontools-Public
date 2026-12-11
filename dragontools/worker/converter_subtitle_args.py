from __future__ import annotations

from ..core.models import normalize_override_dict
from ..core.lang_codes import mkv_language_tags
from ..rules.subtitle_storage import mp4_internal_subtitle_encoder


def _subtitle_disposition(stream) -> str:
    flags: list[str] = []
    if bool(getattr(stream, "default", False)):
        flags.append("default")
    if bool(getattr(stream, "forced", False)):
        flags.append("forced")
    return "+".join(flags) if flags else "0"


def build_subtitle_args(worker, input_path, mi, ov, *, container: str, subtitle_rules: dict,
                        exclude_mkv_stream_indices: set[int] | None = None, audio_plan=None):
    ov = normalize_override_dict(ov)
    from ..rules import subtitle_rules as subtitle_module
    plan = subtitle_module.compute_subtitle_plan(
        mi.subtitle_streams, audio_streams=mi.audio_streams, file_override=ov,
        subtitle_rules=subtitle_rules, container_copy_supported=True,
        media_duration_s=getattr(mi, "duration_s", None),
        audio_plan=audio_plan, container=container,
    )
    burn_sub = plan.burn_sub
    keep = list(plan.keep_streams)
    for warning in getattr(plan, "burn_warnings", ()) or ():
        worker.log(f"⚠️ {warning}", "warn")
    if str(container or "mkv").lower() in {"mp4", "m4v", "mov"}:
        return _mp4_args(worker, plan, burn_sub, subtitle_rules)
    return _mkv_args(worker, burn_sub, keep, subtitle_rules=subtitle_rules, exclude_stream_indices=exclude_mkv_stream_indices,
                     keep_forced=bool(ov.get("_autocrop_keep_forced")))


def _mp4_args(worker, plan, burn_sub, rules):
    from ..rules import subtitle_rules as subtitle_module
    storage = subtitle_module.build_mp4_subtitle_storage_plan(plan, subtitle_rules=rules)
    if burn_sub:
        worker._logger.decision(f"Sub #{burn_sub.index} ({burn_sub.language},forced={burn_sub.forced})→burn-in")
    if subtitle_module.mp4_sidecars_enabled(rules):
        if storage.external_streams:
            worker._logger.decision("MP4-Sidecars aktiv: ausgewählte nicht eingebrannte Untertitel werden extern gespeichert")
        return (burn_sub if burn_sub else []), ["-sn"]
    args: list[str] = []
    for out_idx, stream in enumerate(storage.internal_streams):
        encoder = mp4_internal_subtitle_encoder(getattr(stream, "codec", None))
        args += ["-map", f"0:{stream.index}", f"-c:s:{out_idx}", encoder]
        if getattr(stream, "language", None):
            args += [f"-metadata:s:s:{out_idx}", f"language={mkv_language_tags(stream.language)[0]}"]
        title = str(getattr(stream, "title", "") or "").replace("\n", " ").strip()
        if title:
            args += [f"-metadata:s:s:{out_idx}", f"title={title}",
                     f"-metadata:s:s:{out_idx}", f"handler_name={title}"]
        args += [f"-disposition:s:{out_idx}", _subtitle_disposition(stream)]
        worker._logger.decision(f"Sub #{stream.index} ({stream.language}, {stream.codec}, forced={stream.forced})→{encoder} intern")
    for stream in storage.external_streams:
        worker._logger.decision(f"Sub #{stream.index} ({stream.language}, {stream.codec})→Sidecar (MP4-Kompatibilität)")
    return (burn_sub if burn_sub else []), (args or ["-sn"])


def _mkv_args(worker, burn_sub, keep, *, subtitle_rules: dict | None = None, exclude_stream_indices: set[int] | None = None,
              keep_forced=False):
    """Build Matroska subtitle mappings.

    mov_text/tx3g is converted directly to SubRip inside Matroska.  The caller
    may exclude individual streams after a failed conversion so the original
    timed-text track can be preserved separately as a lossless subtitle-only
    MP4 fallback.
    """
    if burn_sub:
        worker._logger.decision(f"Sub #{burn_sub.index} ({burn_sub.language},forced={burn_sub.forced})→burn-in")
    mov_text_codecs = {"mov_text", "tx3g"}
    from ..rules.subtitle_storage import mkv_internal_subtitle_streams
    internal = mkv_internal_subtitle_streams(keep, subtitle_rules=subtitle_rules,
        excluded_indices=exclude_stream_indices or (), keep_forced=keep_forced)

    if not internal:
        if not burn_sub:
            worker._logger.decision("Keine intern kompatiblen Untertitel - keine Subs in MKV übernommen")
        return (burn_sub if burn_sub else []), ["-sn"]

    args: list[str] = []
    for out_idx, stream in enumerate(internal):
        codec = str(getattr(stream, "codec", "") or "").strip().lower()
        args += ["-map", f"0:{stream.index}"]
        if codec in mov_text_codecs:
            args += [f"-c:s:{out_idx}", "srt"]
            worker._logger.decision(
                f"Sub #{stream.index} ({stream.language},{codec},forced={stream.forced})→SRT intern (MKV-Kompatibilität)"
            )
        else:
            args += [f"-c:s:{out_idx}", "copy"]
            worker._logger.decision(f"Sub #{stream.index} ({stream.language},forced={stream.forced})→stream copy")
        if getattr(stream, "language", None):
            args += [f"-metadata:s:s:{out_idx}", f"language={mkv_language_tags(stream.language)[0]}"]
        title = str(getattr(stream, "title", "") or "").replace("\n", " ").strip()
        if title:
            args += [f"-metadata:s:s:{out_idx}", f"title={title}"]
        args += [f"-disposition:s:{out_idx}", _subtitle_disposition(stream)]
    return (burn_sub if burn_sub else []), args
