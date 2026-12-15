"""Launcher (also the PyInstaller entry point): python run.py [--demo] [--probe]"""
import sys

from virtual_osc.__main__ import main

sys.exit(main())
