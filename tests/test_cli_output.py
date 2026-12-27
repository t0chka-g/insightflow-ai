from pathlib import Path
from stat import S_IMODE

import pytest

from insightflow.cli import arguments, run
from insightflow.config import DEMO
from insightflow.ingestion import ImportError


async def test_cli_writes_private_artifact(tmp_path):
    destination = tmp_path / "report.json"
    assert (
        await run(arguments().parse_args(["demo", "--dry-run", "--output", str(destination)])) == 0
    )
    assert S_IMODE(destination.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [destination]


async def test_cli_refuses_to_replace_input(tmp_path):
    source = tmp_path / "sales.csv"
    source.write_bytes(DEMO.read_bytes())
    original = source.read_bytes()
    with pytest.raises(ImportError, match="другой путь"):
        await run(
            arguments().parse_args(["analyze", str(source), "--dry-run", "--output", str(source)])
        )
    assert Path(source).read_bytes() == original


def test_cli_keeps_previous_json_if_write_fails(tmp_path, monkeypatch):
    from insightflow.cli import write_output

    destination = tmp_path / "report.json"
    destination.write_text('{"previous": true}', encoding="utf-8")

    def fail(_payload, stream, **_kwargs):
        stream.write("partial")
        raise OSError("disk full")

    monkeypatch.setattr("insightflow.cli.json.dump", fail)
    with pytest.raises(OSError, match="disk full"):
        write_output(destination, {})
    assert destination.read_text(encoding="utf-8") == '{"previous": true}'
    assert list(tmp_path.iterdir()) == [destination]
