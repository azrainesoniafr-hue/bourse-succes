#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Compatibility wrapper for walk-forward backtest module.

The historical implementation lives in:
  backend/mitnick_backtest_walk_forward.py

This file provides a stable import path:
  from backtest_walk_forward import BacktestWalkForward
"""

from __future__ import annotations

from importlib import util
from pathlib import Path

_MODULE_PATH = Path(__file__).with_name("mitnick_backtest_walk_forward.py")

_spec = util.spec_from_file_location("mitnick_backtest_walk_forward", _MODULE_PATH)
if _spec is None or _spec.loader is None:
    raise ImportError(f"Unable to load walk-forward module from {_MODULE_PATH}")

_module = util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

if not hasattr(_module, "BacktestWalkForward"):
    raise ImportError("BacktestWalkForward not found in mitnick_backtest_walk_forward.py")

BacktestWalkForward = _module.BacktestWalkForward

__all__ = ["BacktestWalkForward"]
