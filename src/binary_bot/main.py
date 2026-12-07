"""Application entry point.

Two invocation styles are supported:

* ``python -m binary_bot.main`` (development, any OS);
* ``BinaryBot.exe`` (packaged Windows build, entry point defined in the spec).

The GUI starts even when MT5 is missing: the Diagnostics page and header then
explain exactly what is wrong instead of the app failing to open.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from binary_bot import APP_NAME, VERSION
from binary_bot.config.settings import Settings, load_settings
from binary_bot.core.application import Application
from binary_bot.core.exceptions import BinaryBotError, ConfigError
from binary_bot.utils.logging import configure_logging, get_logger
from binary_bot.utils.paths import AppPaths


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="binary-bot",
        description=f"{APP_NAME} {VERSION} — Forex binary trading signal analyzer (signal-only)",
    )
    parser.add_argument("--config", type=Path, help="Path to a user configuration TOML file")
    parser.add_argument("--data-dir", type=Path, help="Override the user data directory")
    parser.add_argument("--data-mode", choices=("mt5", "replay"), help="Override app.data_mode")
    parser.add_argument("--replay-dataset", type=Path, help="Dataset for replay mode")
    parser.add_argument("--log-level", help="DEBUG/INFO/WARNING/ERROR")
    parser.add_argument("--diagnostics", type=Path, help="Export a diagnostic bundle to this path and exit")
    parser.add_argument("--screenshot", type=Path, help="Render the window to a PNG and exit (offscreen)")
    parser.add_argument("--screenshot-delay", type=int, default=1200, help="Milliseconds before capture")
    parser.add_argument(
        "--screenshot-size",
        default="",
        help="Window size for --screenshot, e.g. 1920x1080 (default: configured size)",
    )
    parser.add_argument(
        "--screenshot-page",
        default="",
        choices=["", "dashboard", "signals", "strategies", "performance", "diagnostics", "settings", "logs"],
        help="Page to show when capturing a screenshot",
    )
    parser.add_argument(
        "--screenshot-all",
        type=Path,
        default=None,
        help="Capture every page into this directory after --screenshot-delay, then exit",
    )
    parser.add_argument(
        "--screenshot-scale",
        type=float,
        default=0.0,
        help="Font/UI scale for --screenshot (e.g. 1.25 for Windows 125%% scaling)",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    return parser


def _resolve_settings(args: argparse.Namespace, paths: AppPaths) -> Settings:
    config_path = Path(args.config) if args.config else paths.config_path
    overrides: dict[str, object] = {}
    if args.data_mode:
        overrides["app.data_mode"] = args.data_mode
    if args.replay_dataset:
        overrides["app.replay_dataset"] = str(args.replay_dataset)
    if args.log_level:
        overrides["app.log_level"] = args.log_level.upper()
    try:
        return load_settings(config_path, overrides=overrides or None)
    except ConfigError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise ConfigError(f"Unable to load configuration: {exc}") from exc


def create_application(settings: Settings, paths: AppPaths) -> Application:
    return Application(settings, paths)


def _application_icon():
    """Window/taskbar icon, if the bundled assets are present (source or EXE)."""
    from PySide6.QtGui import QIcon

    from binary_bot.utils.paths import resource_root

    for name in ("app.ico", "app.png"):
        candidate = resource_root() / "assets" / "icons" / name
        if candidate.is_file():
            return QIcon(str(candidate))
    return QIcon()


def run_gui(application: Application, args: argparse.Namespace) -> int:
    from PySide6.QtWidgets import QApplication

    from binary_bot.gui.app import MainWindow

    qt_app = QApplication.instance() or QApplication(sys.argv[:1])
    qt_app.setWindowIcon(_application_icon())
    qt_app.setApplicationName(APP_NAME)
    qt_app.setOrganizationName("BinaryBot")
    qt_app.setApplicationVersion(VERSION)
    if args.screenshot_scale:
        application.settings.gui.font_scale = float(args.screenshot_scale)
    window = MainWindow(application)
    if args.screenshot_size:
        width, _, height = args.screenshot_size.lower().partition("x")
        try:
            window.resize(int(width), int(height))
        except ValueError:
            get_logger("gui").warning("Ignoring invalid --screenshot-size %r", args.screenshot_size)
    window.show()
    if args.screenshot_page:
        index = {name: position for position, name in enumerate(window.page_names())}
        if args.screenshot_page in index:
            window.show_page(index[args.screenshot_page])

    if args.screenshot_all is not None:
        from PySide6.QtCore import QTimer

        directory = Path(args.screenshot_all)
        directory.mkdir(parents=True, exist_ok=True)
        names = window.page_names()

        def capture_sequence(position: int = 0) -> None:
            if position >= len(names):
                application.settings.gui.confirm_on_exit = False
                window.close()
                qt_app.quit()
                return
            window.show_page(position)
            qt_app.processEvents()
            target = directory / f"{position + 1:02d}-{names[position]}.png"
            window.grab().save(str(target), "PNG")
            get_logger("gui").info("Screenshot written to %s", target)
            QTimer.singleShot(350, lambda: capture_sequence(position + 1))

        QTimer.singleShot(max(50, args.screenshot_delay), lambda: capture_sequence(0))
        return int(qt_app.exec())

    if args.screenshot is not None:
        target = Path(args.screenshot)
        target.parent.mkdir(parents=True, exist_ok=True)

        def capture() -> None:
            pixmap = window.grab()
            pixmap.save(str(target), "PNG")
            get_logger("gui").info("Screenshot written to %s", target)
            application.settings.gui.confirm_on_exit = False
            window.close()
            qt_app.quit()

        from PySide6.QtCore import QTimer

        QTimer.singleShot(max(50, args.screenshot_delay), capture)
    return int(qt_app.exec())


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    paths = AppPaths.resolve(data_dir=args.data_dir, config_path=args.config)
    paths.ensure_directories()
    try:
        settings = _resolve_settings(args, paths)
    except ConfigError as exc:
        configure_logging(level="INFO", log_dir=paths.log_dir, console=True)
        get_logger("lifecycle").error("Configuration error: %s", exc.user_message())
        print(f"[config error] {exc.user_message()}", file=sys.stderr)
        return 2

    level = args.log_level.upper() if args.log_level else settings.app.log_level
    configure_logging(level=level, log_dir=paths.log_dir, console=True)
    log = get_logger("lifecycle")
    log.info(
        "%s %s starting (mode=%s, python=%s)",
        APP_NAME,
        VERSION,
        settings.app.data_mode,
        sys.version.split()[0],
    )

    application = create_application(settings, paths)

    if args.diagnostics is not None:
        try:
            application.build()
            application.diagnostics.source_info = (
                application.source.diagnostics().to_dict() if application.source is not None else {}
            )
            target = application.export_diagnostics(Path(args.diagnostics))
            print(f"Diagnostics written to {target}")
            return 0
        except Exception as exc:
            log.exception("Diagnostics export failed")
            print(f"[error] {exc}", file=sys.stderr)
            return 1

    try:
        application.start()
    except BinaryBotError as exc:
        log.error("Startup failed: %s", exc.user_message())
        # The window still opens so the user can read the guidance.
    except Exception as exc:
        log.exception("Unexpected startup failure: %s", exc)

    try:
        return run_gui(application, args)
    finally:
        try:
            application.stop()
        except Exception:
            log.exception("shutdown error")


if __name__ == "__main__":  # pragma: no cover - module entry
    raise SystemExit(main())
