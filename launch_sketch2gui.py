"""PyInstaller entry point for the Sketch2GUI desktop application."""
import sys

from sketch2gui.app import main


if __name__ == "__main__":
    raise SystemExit(main(smoke_test=sys.argv[1:] == ["--smoke-test"]))
