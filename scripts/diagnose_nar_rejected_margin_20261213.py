"""One-date offline quarantine inspection; output aggregate fixed categories only."""
import json
from datetime import datetime, date
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import secrets
import stat
from zipfile import ZipFile

from capture_nar_official_daily_preoff_once import (
    _rows, _safe_private_directory, _MAX_COMPRESSED, _MAX_UNCOMPRESSED, _JST,
    validate_official_daily_race_zip, NarPreoffDailyHold,
)

DAY = date(2026, 12, 13)
PREFIX = "20261213"
ROOT = Path(r"D:\Development\HorseRacingPredictions-PrivateReview")
SCRATCH = {"取消", "出走取消", "除外", "競走除外"}
DASH = {"-", "－", "―", "—", "–", "−"}


def safe_file(path, limit):
    if (not path.is_file() or path.is_symlink()
            or getattr(path.lstat(), "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            or not 0 < path.stat().st_size <= limit):
        raise ValueError("INVALID_PRIVATE_FILE")
    return path.read_bytes()


def margin_category(value):
    if value in SCRATCH:
        return "scratch_label"
    if value in DASH:
        return "dash"
    if value in {"0", "00", "０", "００", "0.0", "0.00"}:
        return "zero_placeholder"
    if re.fullmatch(r"[0-9]+(?:[./][0-9]+)?", value):
        return "numeric_like"
    return "other"


def diagnose():
    if os.environ.get("COMPUTERNAME") != "DESKTOP-MVV1FD4":
        raise ValueError("WRONG_PC")
    folder = ROOT / "nar-prospective-captures"
    quarantine = folder / "rejected-preoff-diagnostics"
    if not all(_safe_private_directory(p) for p in (ROOT, folder, quarantine)):
        raise ValueError("QUARANTINE_UNAVAILABLE")
    blob = safe_file(quarantine / (PREFIX + "_rejected_diagnostic.zip"), _MAX_COMPRESSED)
    record = json.loads(safe_file(quarantine / (PREFIX + "_rejected_diagnostic_PRIVATE.json"), 4096))
    observed = datetime.fromisoformat(record["observed_utc"])
    salt = bytes.fromhex(record["salt_hex_PRIVATE"])
    if (record.get("schema") != "NAR.RejectedPreoffDiagnostic.v1"
            or record.get("reason") != "NAR_PREOFF_HORSE_MARGIN_NONEMPTY"
            or record.get("forecast_use_permitted") is not False
            or record.get("upload_permitted") is not False
            or observed.utcoffset() is None or observed.astimezone(_JST).date() != DAY
            or len(salt) != 32 or not secrets.compare_digest(
                record["salted_rejected_sha256_PRIVATE"],
                sha256(b"NAR_REJECTED_DIAGNOSTIC_V1\x00" + salt + blob).hexdigest())):
        raise ValueError("QUARANTINE_PROVENANCE_INVALID")
    try:
        validate_official_daily_race_zip(blob, race_day=DAY, host_captured_utc=observed)
    except NarPreoffDailyHold as exc:
        if str(exc) != "NAR_PREOFF_HORSE_MARGIN_NONEMPTY":
            raise ValueError("ORIGINAL_HOLD_NOT_REPRODUCED") from None
    else:
        raise ValueError("ORIGINAL_HOLD_NOT_REPRODUCED")
    with ZipFile(BytesIO(blob)) as z:
        infos = z.infolist()
        allowed = {PREFIX + "_" + name + ".csv" for name in ("racelist", "horselist", "payback")}
        if (len(infos) != len({x.filename for x in infos})
                or not {PREFIX+"_racelist.csv", PREFIX+"_horselist.csv"}.issubset({x.filename for x in infos})
                or not {x.filename for x in infos}.issubset(allowed)
                or sum(x.file_size for x in infos) > _MAX_UNCOMPRESSED
                or any(x.is_dir() or x.flag_bits & 1 for x in infos)):
            raise ValueError("ZIP_STRUCTURE_INVALID")
        rows = _rows(z.read(PREFIX+"_horselist.csv"),
                     {"競馬場", "着順", "タイム", "着差", "上がり3F"})
    counts = dict(scratch_label=0, dash=0, zero_placeholder=0, numeric_like=0, other=0)
    flat = margin_nonempty = other_result_on_margin_row = any_other_result = 0
    for row in rows:
        if row["競馬場"].strip().startswith("帯広"):
            continue
        flat += 1
        other = any(row[k].strip() for k in ("着順", "タイム", "上がり3F"))
        any_other_result += int(other)
        margin = row["着差"].strip()
        if margin:
            margin_nonempty += 1
            counts[margin_category(margin)] += 1
            other_result_on_margin_row += int(other)
    return {"schema":"NAR.RejectedPreoffMarginAggregate.v1",
            "status":"READ_ONLY_QUARANTINE_DIAGNOSTIC_COMPLETE",
            "flat_rows":flat, "margin_nonempty_rows":margin_nonempty,
            "margin_categories":counts,
            "rows_with_any_other_result_field":any_other_result,
            "margin_rows_with_other_result_field":other_result_on_margin_row,
            "original_hold_reproduced":True, "provider_requests":0,
            "forecast_created":False, "private_data_uploaded":False}


if __name__ == "__main__":
    try:
        print(json.dumps(diagnose(), sort_keys=True))
    except Exception:
        print("NAR_REJECTED_MARGIN_READONLY_DIAGNOSTIC_HOLD")
        raise SystemExit(2) from None
