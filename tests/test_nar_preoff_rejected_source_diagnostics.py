"""Fictional data only. Rejected source cannot become a frozen forecast."""
from datetime import datetime, timezone
from io import BytesIO, StringIO
from zipfile import ZipFile
import csv
import json

import pytest
from test_nar_official_daily_preoff import M, DAY, EARLY, fictional_daily_zip


def _changed_horse(column, value):
    src = fictional_daily_zip()
    out = BytesIO()
    with ZipFile(BytesIO(src)) as zin, ZipFile(out, "w") as zout:
        for name in zin.namelist():
            raw = zin.read(name)
            if name.endswith("_horselist.csv"):
                rows = list(csv.DictReader(StringIO(raw.decode("utf-8-sig"))))
                rows[0][column] = value
                stream = StringIO()
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
                raw = stream.getvalue().encode("utf-8-sig")
            zout.writestr(name, raw)
    return out.getvalue()


@pytest.mark.parametrize("column,value,reason", [
    ("レース番号", "99", "HORSE_RACE_KEY_UNKNOWN"),
    ("馬番", "0", "HORSE_NUMBER_INVALID"),
    ("馬名", "", "HORSE_NAME_EMPTY"),
    ("着順", "取消", "HORSE_RANK_SCRATCH_STATUS"),
    ("着順", "0", "HORSE_RANK_ZERO_PLACEHOLDER"),
    ("着順", "1", "HORSE_RANK_NONEMPTY"),
    ("タイム", "0", "HORSE_TIME_NONEMPTY"),
    ("着差", "0", "HORSE_MARGIN_NONEMPTY"),
    ("上がり3F", "0.0", "HORSE_LAST3F_NONEMPTY"),
])
def test_rejected_horse_reason_is_precise_without_relaxing_gate(column, value, reason):
    with pytest.raises(M.NarPreoffDailyHold, match="NAR_PREOFF_" + reason):
        M.validate_official_daily_race_zip(
            _changed_horse(column, value), race_day=DAY, host_captured_utc=EARLY,
        )


def test_capture_rejects_and_isolates_failed_zip(tmp_path, monkeypatch):
    blob = _changed_horse("着順", "取消")

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return EARLY if tz is not None else EARLY.replace(tzinfo=None)

    # The validator checks the date class against datetime; mock validation
    # at the capture boundary and test its real behavior separately above.
    def reject(*a, **kw):
        raise M.NarPreoffDailyHold("NAR_PREOFF_HORSE_RANK_SCRATCH_STATUS")

    monkeypatch.setattr(M, "datetime", FixedClock)
    monkeypatch.setattr(M, "validate_official_daily_race_zip", reject)
    monkeypatch.setattr(M, "request_official_daily_zip_once", lambda *a, **kw: (None, blob))
    with pytest.raises(M.NarPreoffDailyHold, match="HORSE_RANK_SCRATCH_STATUS"):
        M.capture_once(directory=tmp_path, now_utc=EARLY)
    assert not list(tmp_path.glob("*_race.zip"))
    q = tmp_path / "rejected-preoff-diagnostics"
    assert (q / "20261110_rejected_diagnostic.zip").read_bytes() == blob
    meta = json.loads((q / "20261110_rejected_diagnostic_PRIVATE.json").read_text())
    assert meta["forecast_use_permitted"] is False
    assert meta["upload_permitted"] is False
    with pytest.raises(M.NarPreoffDailyHold, match="QUARANTINE_HOLD"):
        M._quarantine_rejected_source(tmp_path, b"PK" + b"x" * 40, EARLY,
                                      "NAR_PREOFF_HORSE_RANK_SCRATCH_STATUS")
