"""Persist completed conversion candidates across retries and restarts."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from hashlib import sha256
import json
from pathlib import Path

from ..core.json_io import atomic_write_json
from ..core.path_defaults import app_documents_dir
from ..core.path_syntax import path_compare_key
from ..core.transaction_identity import move_path_receipt, receipt_matches
from .media_contract_types import ExpectedAudioTrack, ExpectedMediaContract, ExpectedSubtitleTrack
from .output_path_service import release_output_path_reservation


def _file_receipt(path):
    receipt = move_path_receipt(path, include_members=False)
    if receipt["kind"] != "file" or not receipt["identity"][2]:
        raise ValueError("Zwischenstand ist keine reguläre, nichtleere Datei.")
    return receipt


def _contract(data):
    return ExpectedMediaContract(
        **{name: value for name, value in data.items() if name not in {"audio_tracks", "subtitle_tracks"}},
        audio_tracks=tuple(ExpectedAudioTrack(**row) for row in data["audio_tracks"]),
        subtitle_tracks=tuple(ExpectedSubtitleTrack(**row) for row in data["subtitle_tracks"]),
    )


class ConversionRecovery:
    """Keep receipts outside the media library, separate from queue status."""

    def __init__(self, source: str, *, log, directory: Path | None = None):
        source_key = path_compare_key(source)
        name = sha256(source_key.encode("utf-8")).hexdigest()
        self.path = (directory if directory is not None else app_documents_dir() / "JobJournal" / "Zwischenstände") / (name + ".json")
        self._source = Path(source)
        self._log = log
        self._initial = None
        self._pipeline = None

    def prepare(self, ctx, settings=None):
        contract = getattr(ctx, "expected_media_contract", None)
        if not is_dataclass(contract) or not ctx.output_path:
            return
        try:
            options = ctx.effective_encoder_options or {}
            serialized = json.dumps({
                "contract": asdict(contract), "override": ctx.file_override,
                "options": options, "settings": settings, "quality": ctx.effective_crf,
                "preset": ctx.effective_preset, "scale": ctx.effective_scale_mode,
                "strip": ctx.strip_only, "replace": ctx.replace_original,
                "generate_dv": ctx.generate_dv81,
            }, sort_keys=True, default=str)
            self._initial = {"source": _file_receipt(self._source), "plan": sha256(serialized.encode("utf-8")).hexdigest()}
            self._pipeline = ctx.pipeline
        except (OSError, ValueError, TypeError):
            return

    def save(self, ctx, stage):
        if self._initial is None or ctx.pipeline != self._pipeline or getattr(ctx, "verification_archive_required", False):
            return
        if not receipt_matches(self._source, self._initial["source"]):
            return
        try:
            media = Path(ctx.output_path).absolute()
            atomic_write_json(self.path, {
                "initial": self._initial, "stage": stage,
                "candidate": str(media), "receipt": _file_receipt(media),
                "contract": asdict(ctx.expected_media_contract),
                "sidecars": [{"path": str(Path(item).absolute()), "receipt": _file_receipt(item)}
                             for item in ctx.sidecar_paths or ()],
            })
        except (OSError, TypeError, ValueError) as exc:
            self._log(f"Konvertierungs-Zwischenstand konnte nicht gespeichert werden. {exc}")

    def restore(self, ctx):
        if self._initial is None:
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            stage = data["stage"]
            if data["initial"] != self._initial or stage not in {"verify", "dv81", "commit"}:
                return None
            previous = Path(data["candidate"])
            planned = Path(ctx.output_path).absolute()
            if (previous.parent.resolve() != planned.parent.resolve()
                or previous.suffix.casefold() != planned.suffix.casefold()
                or not receipt_matches(previous, data["receipt"])
                or previous.samefile(self._source)):
                return None
            sidecars = []
            for entry in data["sidecars"]:
                sidecar = Path(entry["path"])
                if (not ctx.base_dir or not sidecar.resolve().is_relative_to(Path(ctx.base_dir).resolve())
                    or not receipt_matches(sidecar, entry["receipt"])
                    or sidecar.samefile(self._source) or sidecar.samefile(previous)):
                    return None
                sidecars.append(str(sidecar))
            final_contract = _contract(data["contract"])
            release_output_path_reservation(planned)
            ctx.output_path = str(previous)
            ctx.sidecar_paths = sidecars
            ctx.expected_media_contract = final_contract
            ctx.keep_failed_output = True
            label = {"verify": "Ausgabeprüfung", "dv81": "Dolby Vision 8.1", "commit": "Dateiübernahme"}[stage]
            self._log(f"Konvertierung ab {label} fortgesetzt. Zwischenstand {previous.name} wiederverwendet.")
            return stage
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return None

    def discard(self):
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            self._log(f"Konvertierungs-Zwischenstand konnte nicht entfernt werden. {exc}")
