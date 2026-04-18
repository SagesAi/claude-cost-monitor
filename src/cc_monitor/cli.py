"""CLI entry points for cc-monitor."""

from __future__ import annotations


def monitor_main(argv: list[str] | None = None) -> int:
    from .monitor import main
    main()
    return 0


def tui_main(argv: list[str] | None = None) -> int:
    from .tui import main
    main()
    return 0


def install_main(argv: list[str] | None = None) -> int:
    from .installer import main
    return main(argv)
