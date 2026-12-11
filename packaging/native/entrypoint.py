"""PyInstaller entrypoint for the fish_launcher package."""

from runpy import run_module


if __name__ == "__main__":
    run_module("fish_launcher", run_name="__main__", alter_sys=True)
