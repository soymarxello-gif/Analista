from __future__ import annotations

import sys
from datetime import datetime, timezone

from institutional.models import DecisionState, SignalEvent
from institutional.store import InstitutionalStore
from tools import state_sync


class FakeDrive:
    """In-memory Drive: name -> bytes."""

    def __init__(self):
        self.files: dict[str, bytes] = {}

    def find(self, folder, name, *, optional=False):
        if name in self.files:
            return {"id": name, "name": name}
        if optional:
            return None
        raise ValueError(name)

    def download(self, item, path):
        path.write_bytes(self.files[item["id"]])

    def replace(self, folder, path):
        self.files[path.name] = path.read_bytes()
        return path.name


def _signal(signal_id: str = "sig-AAA") -> SignalEvent:
    now = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)
    return SignalEvent(
        signal_id=signal_id,
        symbol="AAA",
        decision_time=now,
        available_at=now,
        setup_type="BREAKOUT",
        state=DecisionState.READY_FOR_NEXT_SESSION,
        setup_quality=80,
        data_confidence=100,
        regime_risk=30,
        execution_readiness=50,
        trigger_price=101,
        stop_price=98,
        target_price=107,
        maximum_entry=102,
        expiration_sessions=21,
        model_version="test",
        configuration_hash="c",
        universe_snapshot_hash="u",
        feature_hash="f",
    )


def test_state_round_trip_through_fake_drive(tmp_path, monkeypatch):
    drive = FakeDrive()
    monkeypatch.setattr(state_sync, "_drive", lambda publish: drive)

    store_path = tmp_path / "institutional.db"
    store = InstitutionalStore(str(store_path))
    store.put_signal(_signal())
    store.close()

    state = tmp_path / "state" / "institutional_state.db"
    upload = tmp_path / "state" / "upload" / "institutional_state.db"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "state_sync.py", "upload",
            "--store", str(store_path),
            "--state", str(state),
            "--upload-file", str(upload),
            "--force",
        ],
    )
    assert state_sync.main() == 0
    assert state_sync.STATE_NAME in drive.files

    fresh_path = tmp_path / "fresh.db"
    InstitutionalStore(str(fresh_path)).close()
    monkeypatch.setattr(
        sys, "argv",
        ["state_sync.py", "download", "--store", str(fresh_path), "--state", str(state)],
    )
    assert state_sync.main() == 0
    assert state_sync.import_state(fresh_path, state) == 1
    fresh = InstitutionalStore(str(fresh_path))
    assert fresh.table_counts()["signals"] == 1
    fresh.close()


def test_upload_is_refused_when_download_did_not_run(tmp_path, monkeypatch):
    drive = FakeDrive()
    drive.files[state_sync.STATE_NAME] = b"previous-state"
    monkeypatch.setattr(state_sync, "_drive", lambda publish: drive)

    store_path = tmp_path / "institutional.db"
    store = InstitutionalStore(str(store_path))
    store.put_signal(_signal())
    store.close()

    monkeypatch.setattr(
        sys, "argv",
        [
            "state_sync.py", "upload",
            "--store", str(store_path),
            "--state", str(tmp_path / "state" / "institutional_state.db"),
        ],
    )
    assert state_sync.main() == 3
    assert drive.files[state_sync.STATE_NAME] == b"previous-state"


def test_upload_refuses_to_shrink_the_persisted_state(tmp_path, monkeypatch):
    drive = FakeDrive()
    monkeypatch.setattr(state_sync, "_drive", lambda publish: drive)
    state = tmp_path / "state" / "institutional_state.db"

    previous = tmp_path / "previous.db"
    store = InstitutionalStore(str(previous))
    store.put_signal(_signal("sig-1"))
    store.put_signal(_signal("sig-2"))
    store.close()
    state_sync.export_state(previous, state)
    state.with_name(state.name + ".downloaded").write_text("ok", encoding="utf-8")

    current = tmp_path / "current.db"
    store = InstitutionalStore(str(current))
    store.put_signal(_signal("sig-1"))
    store.close()

    monkeypatch.setattr(
        sys, "argv",
        [
            "state_sync.py", "upload",
            "--store", str(current),
            "--state", str(state),
            "--upload-file", str(tmp_path / "state" / "upload" / "institutional_state.db"),
        ],
    )
    assert state_sync.main() == 4
    assert state_sync.STATE_NAME not in drive.files
