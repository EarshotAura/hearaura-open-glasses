#!/usr/bin/env python3
"""Claude Code notify hook for the glasses pager. Logic: claude_pager.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import claude_pager  # noqa: E402

sys.exit(claude_pager.main_notify())
