from datetime import datetime

from dragontools.core.logger import DragonLogger
from dragontools.core.move_log_naming import move_log_paths, per_file_move_log


def test_move_logs_show_mode_and_group_each_file(tmp_path):
    now = datetime(2026, 12, 11, 12, 30)
    root, summary, full = move_log_paths(tmp_path, {"timing": "each", "stamp": "11.12.2026 10-00-00"}, now)
    assert root.name == "Verschieben 11.12.2026 10-00-00"
    assert summary.parent == full.parent == root
    assert full.name.startswith("Complet Log 11.12.2026 12-30")
    target = per_file_move_log(root, "How to rob a bank (2026).mkv", now)
    assert target.name == "How to rob a bank (2026) 11.12.26.txt"
    logger = DragonLogger(tmp_path, move_log_context={"early_number": 2})
    assert logger.log_file.name.startswith("2 Vorzeitiges verschieben ")
    logger.move_file_log = target
    target.parent.mkdir()
    logger.info("Prüfung abgeschlossen")
    assert "Prüfung abgeschlossen" in target.read_text(encoding="utf-8")
    assert "Prüfung abgeschlossen" in logger.long_log_file.read_text(encoding="utf-8")
    _, timed, _ = move_log_paths(tmp_path, {"timing": "at_time", "deadline": "2026-12-11T22:15:00"}, now)
    assert timed.name.startswith("Verschiebebefehl_(22-15) ")
