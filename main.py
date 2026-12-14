# main.py — N.O.V.A Entry Point
import os
import sys
import threading
import warnings

# ── Suppress third-party startup noise before imports ──────
os.environ["QT_LOGGING_RULES"] = "qt.text.font.db=false"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"

warnings.filterwarnings("ignore", message=".*pkg_resources.*")
warnings.filterwarnings("ignore", message=".*huggingface_hub.*")
warnings.filterwarnings("ignore", message=".*symlinks.*")
warnings.filterwarnings("ignore", message=".*unauthenticated.*")

from PyQt6.QtWidgets import QApplication
from core.voice import audio_loop, set_command_callback, stop_audio_loop
from core.command_router import submit_command, shutdown_executor


def on_command(assistant: str, command: str, source: str = "voice", turn_id: str | None = None) -> None:
    """Called by voice loop when a command is recognized."""
    submit_command(assistant, command, source=source, turn_id=turn_id)


def main() -> None:
    from core.logger import log
    log.info("=" * 55)
    log.info("NOVA STARTING UP")
    log.info("=" * 55)

    # One-time memory migration
    from memory.memory_manager import load_memory, save_memory, migrate_v1_to_v2
    save_memory(migrate_v1_to_v2(load_memory()))

    # Apply saved user configuration (smart routing preserved when enabled)
    from config.user_config import apply_all
    apply_all()
    log.info("[Config] User settings applied.")

    # Initialize SQLite conversation database (WAL mode)
    from core.conversation_log import init_db
    init_db()

    # Start proactive system monitor & in-app reminder scheduler
    from core.alerts import start_alerts
    start_alerts()
    from actions.reminder import start_reminder_scheduler
    start_reminder_scheduler()
    log.info("[Alerts] System monitor and reminder scheduler active.")

    # Build behavioral brain context in background
    from core.brain import build_behavioral_context
    threading.Thread(
        target=build_behavioral_context,
        daemon=True,
        name="Brain-Builder",
    ).start()

    # Start morning briefing & meeting radar scheduler
    from memory.proactive import start_briefing_scheduler
    start_briefing_scheduler()

    # Start background SQLite FTS5 local file/journal indexer
    from core.file_index import start_background_indexer
    start_background_indexer()

    # Register voice command callback and start persistent audio loop
    set_command_callback(on_command)
    audio_thread = threading.Thread(target=audio_loop, daemon=True, name="Audio-Loop")
    audio_thread.start()

    # Launch PyQt6 UI
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)

    from ui.main_window import NovaWindow
    from ui.tray import NovaTray

    window = NovaWindow()
    tray = NovaTray(window)
    window.attach_tray(tray)
    window.show()

    exit_code = app.exec()
    stop_audio_loop()
    shutdown_executor()

    from core.engine import log_engine_stats
    log_engine_stats()

    from core.perf import log_session_stats
    log_session_stats()

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
