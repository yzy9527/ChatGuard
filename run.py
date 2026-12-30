import sys


def self_test():
    """Exercise the bundled resources without installing hooks or reading user data."""
    import tempfile
    from pathlib import Path
    import numpy as np
    from PyQt6.QtWidgets import QApplication
    from chatguard.config import ConfigManager
    from chatguard.blacklist_dialog import BlacklistDialog
    from chatguard.title_reader import TitleReader
    from chatguard.app import ChatGuardController

    app = QApplication([])
    with tempfile.TemporaryDirectory() as folder:
        manager = ConfigManager(Path(folder) / "config.json")
        config = manager.load(initial=True)
        if config["high_risk_names"] != []:
            raise RuntimeError("Non-empty initial list")
        dialog = BlacklistDialog(lambda names: True)
        dialog.update_names(config["high_risk_names"])
        dialog.close()
        reader = TitleReader(config)
        reader._read_line(np.full((28, 112, 3), 255, dtype=np.uint8))
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        try:
            raise SystemExit(self_test())
        except Exception:
            import traceback
            if sys.stderr:
                traceback.print_exc()
            raise SystemExit(1)
    from chatguard.app import main
    raise SystemExit(main())
