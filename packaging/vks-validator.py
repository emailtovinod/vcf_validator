#!/usr/bin/python3 -sE
"""Image entry point. -s and -E keep user site-packages and PYTHON* variables from changing what is loaded."""
import sys

sys.path.insert(0, "/opt/vks-validator/lib")

from vks_validator.cli import main  # noqa: E402

main()
