"""Hold a measured file without keeping an encoding slot occupied."""
from .autocrop_review import source_stamp
from .live_queue_overrides import set_file_override
from .parallel_queue_coordination import canonical_owned_input, coordinated_change
from .worker_contracts import file_override_for_path
from ..core.path_syntax import path_compare_key


class ParallelAutoCropReviewMixin:
    def _hold_child_crop_reviews(self, child):
        reviews = getattr(child, "_autocrop_reviews", {})
        for path, review in reviews.items():
            path = canonical_owned_input(self._queue_state, child, path)
            if path is None:
                continue
            key = path_compare_key(path)
            self._assigned.pop(key, None)
            self._file_progress_pct.pop(path, None)
            self._queue_state.crop_reviews[key] = (path, review)
            self.file_result.emit(path, path, "✂️ Auto-Crop prüfen ·")
        if reviews and not self.abort_requested:
            self.autocrop_reviews_changed.emit()

    @coordinated_change
    def pending_autocrop_reviews(self):
        return tuple(self._queue_state.crop_reviews.values())

    @coordinated_change
    def resolve_autocrop_review(self, path, choice):
        key = path_compare_key(path)
        if self.abort_requested or key not in self._queue_state.crop_reviews:
            return False
        path, review = self._queue_state.crop_reviews[key]
        if choice not in {"none", "imax", "skip", *(rect.as_filter() for rect in review.choices())}:
            return False
        del self._queue_state.crop_reviews[key]
        if choice == "skip":
            self._terminal_inputs.add(path)
            self.file_result.emit(path, path, "⏭️")
        else:
            override = dict(file_override_for_path(self.file_overrides, path) or {})
            try:
                unchanged = source_stamp(path) == review.source_stamp
            except OSError:
                unchanged = False
            if unchanged:
                override["_autocrop_choice"] = choice
                override["_autocrop_stamp"] = list(review.source_stamp)
            else:
                self._logger.warn("Auto-Crop: Quelle wurde geändert und wird erneut vermessen.")
            set_file_override(self.file_overrides, path, override)
            self._pending_files.append(path)
            self.file_result.emit(path, path, "⏳")
        self.autocrop_reviews_changed.emit()
        self._start_pending_workers()
        self._finish_if_done()
        return True
