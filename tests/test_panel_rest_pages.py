from pathlib import Path

WRITER = Path(__file__).resolve().parents[1] / "scripts" / "agents" / "write-panel.ps1"


def test_writer_flattens_slurped_pages_for_windows_powershell():
    text = WRITER.read_text()
    assert '"--slurp", $path)) -join "`n")' in text
    assert "flatten-pages.ps1" in text
    assert '"--slurp", $path)) | ConvertFrom-Json | ForEach-Object { $_ })' not in text
