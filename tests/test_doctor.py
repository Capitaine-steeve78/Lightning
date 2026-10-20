from pathlib import Path

from lightning_deploy.doctor import run_local_checks


def test_doctor_validates_configuration(tmp_path: Path) -> None:
    config = tmp_path / "lightning.conf"
    config.write_text(
        'schema = 1\n[project]\nid = "7f3c2a1e-4b5d-4e6f-8a9b-0c1d2e3f4a5b"\n'
        'name = "Demo"\nversion = "0.1.0"\nruntime = "python"\n'
        '[target]\nhost = "localhost"\nuser = "root"\npath = "/opt/demo"\n'
        '[service]\nname = "demo"\nexec = "uv run --no-sync main.py"\n',
        encoding="utf-8",
    )
    checks = run_local_checks(config)
    assert any(check.name == "configuration" and check.status == "PASS" for check in checks)
