"""Entry script for the PyInstaller single-file builds (see .github/workflows/release.yml)."""

from kasa_wifi_migration_tool.app import main

if __name__ == "__main__":
    main()
