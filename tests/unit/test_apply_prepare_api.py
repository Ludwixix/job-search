"""API test: POST /api/apply/prepare returns a sheet and refuses Track B."""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from app import server as jcc_server  # noqa: E402


def _seed(tmp_path: Path) -> Path:
    (tmp_path / "profile").mkdir(parents=True)
    (tmp_path / "memory").mkdir(parents=True)
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "profile" / "fact_inventory.json").write_text(json.dumps({
        "candidate": {"name": "Sam Ludwig", "email": "s@example.test", "phone": "0400 000 000"},
        "work_rights": {"citizenship": "Australian Citizen (Full Work Rights)"},
        "certifications_held": ["AZ-900"],
    }), encoding="utf-8")
    (tmp_path / "memory" / "user_preferences.json").write_text(json.dumps({
        "home_base": "Balaclava VIC 3183",
        "verified_facts": {"experience": "8+ years"},
    }), encoding="utf-8")
    (tmp_path / "data" / "listings.json").write_text(json.dumps([
        {"id": "L-a", "company": "Acme", "role": "Engineer", "track": "A", "apply_url": "https://x.test/a"},
        {"id": "L-b", "company": "Warehouse Co", "role": "Picker", "track": "B"},
    ]), encoding="utf-8")
    return tmp_path


def _post(port: int, payload: dict) -> tuple[int, dict]:
    req = Request(
        f"http://127.0.0.1:{port}/api/apply/prepare",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def test_apply_prepare_api_sheet_and_track_b_gate(tmp_path):
    base = _seed(tmp_path)
    srv = jcc_server.create_server("127.0.0.1", 0, base_dir=base)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        code, body = _post(port, {"listing_id": "L-a"})
        assert code == 200, body
        assert body["ok"] is True
        sheet = body["sheet"]
        assert sheet["company"] == "Acme"
        labels = {f["label"]: f["value"] for f in sheet["fields"]}
        assert labels["Full name"] == "Sam Ludwig"
        assert labels["Work rights"].startswith("Australian Citizen")

        code, body = _post(port, {"listing_id": "L-b"})
        assert code == 409, body
        assert body["blocked"] is True

        code, body = _post(port, {"listing_id": "L-b", "confirm_track_b": True})
        assert code == 200, body
        assert body["ok"] is True

        code, body = _post(port, {})
        assert code == 400
    finally:
        srv.shutdown()
        srv.server_close()
