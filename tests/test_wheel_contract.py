import shutil
import subprocess
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_wheel_contains_every_contract_schema(tmp_path):
    subprocess.run(  # noqa: S603 - fixed argv, no shell
        [shutil.which("uv"), "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=REPO,
        check=True,
        capture_output=True,
        timeout=100,
    )
    schemas = {p.name: p.read_bytes() for p in (REPO / "contract").glob("*.json")}
    assert "state.v2.schema.json" in schemas
    prefix = "mlc/contract_schemas/"
    with zipfile.ZipFile(next(tmp_path.glob("*.whl"))) as wheel:
        packed = {
            name.removeprefix(prefix): wheel.read(name)
            for name in wheel.namelist()
            if name.startswith(prefix) and name.endswith(".json")
        }
    assert packed == schemas
