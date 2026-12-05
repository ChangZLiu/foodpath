from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foodpath.adapters.crypto import LocalEncryptor  # noqa: E402
from foodpath.adapters.llm_fake import FakeLLM  # noqa: E402
from foodpath.adapters.memory_stores import MemoryHistory, MemoryMeals, MemoryPlans, MemoryQuota, MemorySessions, MemoryUsers  # noqa: E402
from foodpath.adapters.metrics import NullMetrics  # noqa: E402
from foodpath.adapters.nutrition_files import load as load_nutrition  # noqa: E402
from foodpath.adapters.sites_memory import MemorySites  # noqa: E402
from foodpath.ports import TurnDeps  # noqa: E402

DEMO_SITES = ROOT / "data" / "demo_sites.json.gz"


@pytest.fixture
def sites():
    return MemorySites.from_file(DEMO_SITES)


def make_deps(sites, llm=None) -> TurnDeps:
    plans, history, meals = MemoryPlans(), MemoryHistory(), MemoryMeals()
    return TurnDeps(llm=llm or FakeLLM(), sites=sites, sessions=MemorySessions(), users=MemoryUsers(plans, history, meals), plans=plans,
                    quota=MemoryQuota(), crypto=LocalEncryptor(), metrics=NullMetrics(), history=history,
                    nutrition=load_nutrition(), meals=meals)


@pytest.fixture
def deps(sites):
    return make_deps(sites)
