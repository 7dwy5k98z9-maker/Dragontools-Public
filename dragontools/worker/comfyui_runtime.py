# -*- coding: utf-8 -*-
"""Readiness and optional auto-start for the local ComfyUI SDR->HDR backend."""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..core.comfyui_hdr_models import (
    HDRTVDM_PROFILE,
    comfyui_backend_label,
    node_classes_available,
    required_node_classes,
    resolve_comfyui_model_assets,
    resolve_comfyui_workflow,
)
from .comfyui_client import ComfyUIClient
from ..core.comfyui_hdr_resolution import PERFORMANCE, hdr_processing_mode
from ..core.comfyui_workflow import optional_video_input_available, post_hdr_filters_available
from ..core import comfyui_timeout_prompts as prompts
from ..core.timeout_settings import get_comfyui_timeout_action
from .hdr10plus_generator_client import generator_executable_available
from ..core.type_utils import _safe_bool
from .log_dispatch import dispatch_log


_COMFYUI_START_LOCK = threading.Lock()
_COMFYUI_START_ATTEMPTS: dict[str, float] = {}
_COMMON_PORTABLE_LAUNCHERS = (
    "run_nvidia_gpu.bat",
    "run_nvidia_gpu_fast_fp16_accumulation.bat",
    "run_cpu.bat",
)


@dataclass(frozen=True)
class ComfyUILaunch:
    process: subprocess.Popen
    log_path: Path


def configure_comfyui_runtime(worker, tools, options: dict) -> None:
    install_marker = str(getattr(tools, "comfyui", "") or "")
    options["_comfyui_installation_available"] = generator_executable_available(install_marker)

    base_url = str(options.get("comfyui_base_url") or "http://127.0.0.1:8188")
    client = ComfyUIClient(base_url, timeout_s=2.0)
    health = client.health()
    if not health.success and _safe_bool(options.get("comfyui_auto_start", True), True) and not bool(getattr(worker, "abort_requested", False)):
        health = _auto_start_and_wait(worker, tools, options, client, initial_health=health)

    options["_comfyui_api_available"] = bool(health.success)
    options["_comfyui_version"] = health.version
    options["_comfyui_device"] = health.device
    options["_comfyui_vram_total"] = health.vram_total

    profile = str(options.get("comfyui_model_profile") or HDRTVDM_PROFILE).strip().lower()
    options["_comfyui_model_profile"] = profile
    assets = resolve_comfyui_model_assets(
        profile,
        repository=options.get("comfyui_model_root"),
        checkpoint=options.get("comfyui_checkpoint"),
    )
    options["_comfyui_model_assets_ready"] = assets.ready
    options["_comfyui_model_repository"] = assets.repository
    options["_comfyui_model_checkpoint"] = assets.checkpoint
    options["_comfyui_model_error"] = assets.error

    workflow = resolve_comfyui_workflow(
        profile,
        workflow_path=options.get("comfyui_workflow_path"),
    )
    options["_comfyui_workflow_valid"] = workflow.ready
    options["_comfyui_workflow_error"] = workflow.error
    options["_comfyui_workflow_warning"] = workflow.warning
    options["_comfyui_workflow_source"] = workflow.source
    options["_comfyui_effective_workflow_path"] = (
        workflow.configured_path if workflow.source == "custom" else ""
    )

    nodes_ready = False
    missing_nodes: tuple[str, ...] = ()
    advanced = hdr_processing_mode(options) != PERFORMANCE
    supports_filters = False
    if health.success:
        required = required_node_classes(profile)
        if not required:
            nodes_ready = True
        else:
            info = client.object_info()
            if info.success:
                nodes_ready, missing_nodes = node_classes_available(info.payload, required)
                supports_filters = advanced and post_hdr_filters_available(info.payload, required)
                options["_comfyui_client_controls_timeout"] = optional_video_input_available(
                    info.payload, required, "manage_timeout_externally",
                )
            else:
                missing_nodes = required
    options["_comfyui_required_nodes_available"] = nodes_ready
    options["_comfyui_missing_nodes"] = missing_nodes
    options["_comfyui_backend_ready"] = bool(health.success and workflow.ready and assets.ready and nodes_ready)
    if advanced and options["_comfyui_backend_ready"] and not supports_filters:
        options["_comfyui_backend_ready"] = False
        options["_comfyui_model_error"] = "Die gewählte HDR-Verarbeitungsauflösung benötigt eine aktualisierte DragonTools-ComfyUI-Bridge."

    _log_readiness(
        worker,
        health,
        assets.error,
        workflow.error,
        workflow.warning,
        missing_nodes,
        options["_comfyui_backend_ready"],
        comfyui_backend_label(options),
    )


def _auto_start_and_wait(worker, tools, options: dict, client: ComfyUIClient, *, initial_health):
    """Start ComfyUI safely and wait up to the configured deadline.

    Parallel converter workers share this lock. A waiting worker re-checks the
    API before launching, and a short cooldown suppresses duplicate portable
    ComfyUI consoles while the first launch is still settling.
    """
    if not _acquire_start_lock(worker):
        return initial_health
    try:
        if bool(getattr(worker, 'abort_requested', False)):
            return initial_health
        # Another worker may have started ComfyUI while this worker waited.
        health = client.health()
        if health.success:
            return health

        launcher = _resolve_comfyui_launcher(tools, options)
        if launcher is None:
            configured = str(options.get("comfyui_start_file") or "").strip()
            detail = f": {configured}" if configured else ""
            dispatch_log(worker.log, 
                "⚠️ ComfyUI API nicht erreichbar und keine ausführbare Startdatei gefunden"
                f"{detail}. SDR→HDR fällt für betroffene Dateien sicher auf SDR zurück.",
                "warn",
            )
            return initial_health

        wait_seconds = _bounded_int(options.get("comfyui_start_wait_seconds"), 30, 5, 180)
        options["_comfyui_start_file_effective"] = str(launcher)
        launcher_key = str(launcher).casefold()
        last_attempt = _COMFYUI_START_ATTEMPTS.get(launcher_key, 0.0)
        now = time.monotonic()
        if last_attempt and now - last_attempt < 60.0:
            reason = "ComfyUI-API weiterhin nicht erreichbar. Ein Startversuch für diesen Launcher lief bereits."
            options["_comfyui_start_error"] = reason
            dispatch_log(worker.log, reason, "warn")
            return health
        _COMFYUI_START_ATTEMPTS[launcher_key] = now
        dispatch_log(worker.log, 
            f"🚀 ComfyUI API nicht erreichbar. Starte '{launcher.name}' und warte bis zu {wait_seconds} s auf die API …",
            "info",
        )
        try:
            launch = _launch_file(launcher)
        except Exception as exc:
            _COMFYUI_START_ATTEMPTS.pop(launcher_key, None)
            options["_comfyui_start_error"] = f"ComfyUI konnte nicht gestartet werden. {exc}"
            dispatch_log(worker.log, options["_comfyui_start_error"], "warn")
            return initial_health
        return _wait_for_comfyui_api(worker, client, launch, wait_seconds, options, health)

    finally:
        _COMFYUI_START_LOCK.release()


def _wait_for_comfyui_api(worker, client, launch, wait_seconds, options, last_health):
    start = time.monotonic()
    deadline = start + wait_seconds
    pending = None
    try:
        while True:
            if bool(getattr(worker, "abort_requested", False)):
                dispatch_log(worker.log, "ComfyUI-Startwartezeit wegen Abbruch beendet.", "warn")
                return last_health
            last_health = client.health()
            if last_health.success:
                elapsed = max(1, round(time.monotonic() - start))
                dispatch_log(worker.log, f"✅ ComfyUI API nach ca. {elapsed} s erreichbar.", "success")
                return last_health
            exit_code = launch.process.poll()
            if exit_code not in (None, 0):
                reason = f"ComfyUI-Launcher wurde vor Erreichen der API beendet (Exitcode {exit_code})."
                break
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(1.0, remaining))
                continue
            if pending is None and _ask_about_startup_timeout():
                pending = prompts.request(str(launch.process.pid), str(launch.log_path),
                                          "ComfyUI-Start", wait_seconds, "absolute")
            decision = prompts.get_decision(pending) if pending else "abort"
            if decision == "abort":
                reason = f"ComfyUI-API nach {round(time.monotonic() - start)} s weiterhin nicht erreichbar."
                if exit_code == 0:
                    reason += " Der Launcher wurde bereits beendet."
                break
            if decision == "continue":
                prompts.dismiss(pending)
                pending = None
                deadline = time.monotonic() + wait_seconds
            time.sleep(0.75)
    finally:
        if pending is not None:
            prompts.dismiss(pending)
    options["_comfyui_start_error"] = f"{reason} Startprotokoll: {launch.log_path}"
    dispatch_log(worker.log, options["_comfyui_start_error"], "warn")
    return last_health


def _ask_about_startup_timeout():
    return prompts.interactive_timeout_available() and get_comfyui_timeout_action() == "ask"


def _acquire_start_lock(worker):
    while not bool(getattr(worker, 'abort_requested', False)):
        if _COMFYUI_START_LOCK.acquire(timeout=0.25):
            return True
    return False


def _resolve_comfyui_launcher(tools, options: dict) -> Path | None:
    explicit = str(options.get("comfyui_start_file") or "").strip()
    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate.resolve() if candidate.is_file() and _supported_launcher(candidate) else None

    marker_text = str(getattr(tools, "comfyui", "") or "").strip()
    if not marker_text:
        return None
    marker = Path(marker_text).expanduser()
    try:
        if marker.is_file() and marker.suffix.lower() == ".exe":
            return marker.resolve()
    except OSError:
        return None

    # Portable layout: <root>/ComfyUI/main.py + <root>/run_nvidia_gpu.bat.
    roots: list[Path] = []
    current = marker.parent if marker.suffix else marker
    for _ in range(3):
        if current not in roots:
            roots.append(current)
        if current.parent == current:
            break
        current = current.parent
    for root in roots:
        for name in _COMMON_PORTABLE_LAUNCHERS:
            candidate = root / name
            try:
                if candidate.is_file():
                    return candidate.resolve()
            except OSError:
                continue
    return None


def _supported_launcher(path: Path) -> bool:
    return path.suffix.lower() in {".bat", ".cmd", ".exe"}


def _launch_file(path: Path) -> ComfyUILaunch:
    suffix = path.suffix.lower()
    cwd = str(path.parent)
    creationflags = 0
    if os.name == "nt":
        creationflags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) | int(
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    if suffix in {".bat", ".cmd"}:
        if os.name != "nt":
            raise RuntimeError(".bat/.cmd-Startdateien werden nur unter Windows unterstützt.")
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        command = [comspec, "/d", "/s", "/c", "call", str(path)]
    elif suffix == ".exe":
        command = [str(path)]
    else:
        raise RuntimeError("Unterstützt werden .bat, .cmd und .exe als ComfyUI-Startdatei.")

    log_dir = Path(tempfile.gettempdir()) / "DragonTools"
    log_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix="ComfyUI-Start-", suffix=".log", dir=log_dir, delete=False) as log:
        process = subprocess.Popen(
            command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            close_fds=True, creationflags=creationflags,
        )
    return ComfyUILaunch(process, Path(log.name))


def _bounded_int(value, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        parsed = default
    return max(minimum, min(maximum, parsed))


def _log_readiness(
    worker,
    health,
    asset_error: str,
    workflow_error: str,
    workflow_warning: str,
    missing_nodes: tuple[str, ...],
    ready: bool,
    backend_label: str,
) -> None:
    if not health.success:
        dispatch_log(worker.log, 
            "SDR→HDR Backend: ComfyUI gewählt, aber die lokale API ist nicht erreichbar; "
            "bestehende Standardpfade bleiben unverändert.", "warn",
        )
        return
    device = f" auf {health.device}" if health.device else ""
    version = f" {health.version}" if health.version else ""
    if asset_error:
        dispatch_log(worker.log, f"⚠️ ComfyUI{version}{device}: {asset_error}", "warn")
        return
    if missing_nodes:
        dispatch_log(worker.log, 
            f"⚠️ ComfyUI{version}{device}: Nodes für {backend_label} fehlen: {', '.join(missing_nodes)}", "warn",
        )
        return
    if workflow_error:
        dispatch_log(worker.log, f"⚠️ ComfyUI{version}{device}: Workflow ungültig: {workflow_error}", "warn")
        return
    if workflow_warning:
        dispatch_log(worker.log, f"⚠️ ComfyUI{version}{device}: {workflow_warning}", "warn")
    model_name = backend_label.split("/", 1)[-1]
    dispatch_log(worker.log, 
        f"🧪 ComfyUI{version}{device}: {model_name}-Modell, Streaming-Video-Node und Workflow sind ausführbar."
        if ready else f"🧪 ComfyUI{version}{device}: Backend vorbereitet.",
        "info",
    )


__all__ = [
    "configure_comfyui_runtime",
    "_resolve_comfyui_launcher",
    "_supported_launcher",
]
