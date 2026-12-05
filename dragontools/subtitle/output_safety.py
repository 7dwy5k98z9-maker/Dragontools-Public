"""Ownership and atomic publication for subtitle jobs."""

import os
from pathlib import Path

from ..core.move_transaction import publish_staged_no_replace
from ..core.transaction_identity import receipt_matches
from ..core.windows_file_retry import retry_windows_file_operation
from ..worker.hdr_metadata_file_ownership import metadata_output_conflicts_with_sources
from ..worker.verification_control import stopped


def reject_source_output(output, *sources):
    return metadata_output_conflicts_with_sources(output, *sources)


def publish_subtitle_stage(stage, output, *, overwrite=False):
    """Keep a verified stage on publication failure for recovery."""
    if overwrite:
        os.replace(stage, output)
    else:
        publish_staged_no_replace(stage, output)


def replace_subtitle_source(stage, output, *, source_receipt, worker=None):
    """Atomically publish a verified remux to its original video path."""
    def commit():
        if stopped(worker=worker):
            raise RuntimeError("Ersetzen der Originaldatei wurde abgebrochen.")
        if source_receipt.get("kind") != "file" or not receipt_matches(output, source_receipt):
            raise OSError("Die Originaldatei wurde seit Beginn des Remux geändert.")
        os.replace(stage, output)

    retry_windows_file_operation(commit)


def valid_stream_indices(rows):
    if not isinstance(rows, list):
        raise ValueError("Untertitelinventar enthält kein streams-Array.")
    indices = [row.get("index") if isinstance(row, dict) else None for row in rows]
    if any(type(index) is not int or index < 0 for index in indices):
        raise ValueError("Untertitelinventar enthält ungültige Streamindizes.")
    if len(indices) != len(set(indices)):
        raise ValueError("Untertitelinventar enthält doppelte Streamindizes.")
    return indices
