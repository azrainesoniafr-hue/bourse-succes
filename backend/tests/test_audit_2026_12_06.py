"""Fixes P1, P5, P7, P9 of the 2026-12-06 audit (research/audit_2026_12_06/RAPPORT.md). No network, no broker."""
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from correlation_manager import correlation_manager
from mt5.order_executor import MT5OrderExecutor
from strategy_validation.performance_calculator import run_permutation_test
from utils.constants import OrderType


@pytest.fixture
def bridge(monkeypatch):
    path = Path(__file__).resolve().parents[2] / "mt5_bridge_service.py"
    if not path.exists() or importlib.util.find_spec("fastapi") is None:
        pytest.skip("bridge file not mounted")
    monkeypatch.delenv("DRY_RUN", raising=False)
    spec = importlib.util.spec_from_file_location("bridge_positions_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.MT5_AVAILABLE = True
    module._mt5_connected = True
    return module


def _fake_mt5(positions, error):
    return SimpleNamespace(positions_get=lambda **kw: positions, last_error=lambda: error, RES_S_OK=1)


def test_p1_a_failed_position_read_is_an_error_not_a_flat_account(bridge):
    bridge.mt5 = _fake_mt5(None, (-10004, "No IPC connection"))
    result = asyncio.run(bridge.get_positions({}))          # POST /get_positions, what the backend reads
    assert result["success"] is False and "positions_get failed" in result["error"]


def test_p1_no_position_is_still_success(bridge):
    for positions, error in ((None, (1, "Success")), ((), (1, "Success"))):
        bridge.mt5 = _fake_mt5(positions, error)
        assert asyncio.run(bridge.get_positions({})) == {"success": True, "positions": [], "count": 0}


def test_p5_a_partial_fill_is_an_open_position():
    class Fake:
        async def order_send(self, request):
            return SimpleNamespace(retcode=10010, order=7, deal=8, volume=0.05, price=1.1)

    ex = MT5OrderExecutor(SimpleNamespace(mt5=Fake(), is_bridge_mode=True, is_connected=True))
    ex._settings = SimpleNamespace(dry_run=False)
    result = asyncio.run(ex.execute_order(symbol="EURUSD", action=OrderType.BUY, volume=0.1, price=1.10, sl=1.09, tp=1.12))
    assert result["success"] is True and result["volume"] == 0.05 and result["ticket"] == 7


def test_p7_a_correlation_of_exactly_070_blocks():
    assert correlation_manager.get_correlation("EURUSD", "NZDUSD") == 0.70
    result = correlation_manager.can_open_position_advanced(
        new_symbol="EURUSD", new_direction="BUY", open_positions=[{"symbol": "NZDUSD", "direction": "BUY"}])
    assert result["allowed"] is False


def test_p9_the_bootstrap_p_value_is_never_zero():
    strong = np.random.default_rng(0).normal(1.0, 0.1, 500).tolist()
    assert run_permutation_test(strong, n_permutations=999)["p_value"] == round(1 / 1000, 4)
