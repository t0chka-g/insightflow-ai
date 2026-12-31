from decimal import Decimal

import pytest
from pydantic import ValidationError

from insightflow.analytics import analyze
from insightflow.config import DEMO
from insightflow.ingestion import csv_dataset
from insightflow.models import Advice, Settings
from insightflow.storage import Repository


def test_isolation_restart_and_settings_snapshot(tmp_path):
    repo = Repository(tmp_path)
    data = csv_dataset(DEMO.read_bytes(), "demo.csv")
    advice = Advice(status="offline")
    first = repo.save(1, data, analyze(data), advice)
    repo.save_settings(1, Settings(drr_warning_pct=25))
    second = repo.save(1, data, analyze(data, repo.settings(1)), advice, existing=first.dataset_id)
    repo = Repository(tmp_path)
    assert repo.report(1).id == second.id
    assert repo.report(1, first.id).analysis.settings.drr_warning_pct == 15
    assert repo.report(1, second.id).analysis.settings.drr_warning_pct == 25
    assert repo.report(1).analysis.metrics["store/revenue"].value == Decimal("209000")
    assert repo.report(2, first.id) is None
    assert repo.dataset(2, first.dataset_id) is None
    assert not repo.delete_report(2, first.id)
    assert repo.history(2) == []
    with pytest.raises(ValueError, match="недоступен"):
        repo.save(2, data, analyze(data), advice, existing=first.dataset_id)
    assert repo.delete_report(1, first.id)
    assert repo.dataset(1, first.dataset_id) is not None
    assert repo.delete_report(1, second.id)
    assert repo.dataset(1, first.dataset_id) is None
    repo.delete_all(1)
    assert repo.settings(1) == Settings()


@pytest.mark.parametrize(
    "changes",
    [
        {"drr_warning_pct": 30},
        {"stock_warning_days": 3},
        {"no_sales_days": 1},
        {"drr_critical_pct": 301},
        {"sales_drop_pct": "NaN"},
    ],
)
def test_threshold_validation(changes):
    with pytest.raises(ValidationError):
        Settings.model_validate(changes)
