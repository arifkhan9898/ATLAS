"""Pytest bootstrap.

Adds the project root to ``sys.path`` so tests can import the ``config`` package
(``from config import settings``) regardless of where pytest is invoked from.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
