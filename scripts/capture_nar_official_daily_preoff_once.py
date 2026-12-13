"""One-shot, read-only official NAR DAILY race ZIP capture on PC2.

Use only the NAR-documented public daily race download endpoint, once per
invocation. Never download licensed JRA-VAN data, upload raw rows, settle
tickets, or open historical protected holdouts. The local host clock and
published ZIP filename do NOT constitute independent pre-off proof.
Official reference: https://www.keiba.go.jp/pdf/manual/data_pdf_manual.pdf
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import secrets
import stat
import urllib.error
import urllib.request
from zipfile import BadZipFile, ZipFile

_JST = timezone(timedelta(hours=9))
_OFFICIAL_RACE = "https://www.keiba.go.jp/KeibaWeb/DataDownload/RaceDataDownload?type=daily"
_MAX_COMPRESSED = 18 * 1024 * 1024
_MAX_UNCOMPRESSED = 32 * 1024 * 1024
_MIN_LEAD = timedelta(minutes=10)
_CSV_NAMES = {"racelist", "horselist", "payback"}
_RESULT_HORSE_COLUMNS = ("着順", "タイム", "着差", "上がり3F")
# NAR official meaning: https://www.keiba.go.jp/beginner/step2.html
# The 2026-12-13 private snapshot had three explicit nonstarter labels in margin.
# Accept only those exact labels and only with all other result fields blank.
_NONSTARTER_LABELS = {"取消": "cancelled", "出走取消": "cancelled",
                      "除外": "excluded", "競走除外": "excluded"}


def preoff_nonstarter(row):
    return (_NONSTARTER_LABELS.get(row["着差"].strip())
            if not any(row[k].strip() for k in ("着順", "タイム", "上がり3F"))
            else None)
_RESULT_RACE_PREFIXES = ("上がり", "ハロンタイム", "コーナー通過順")


class NarPreoffDailyHold(ValueError):
    """No economically usable preoff evidence was certified."""


@dataclass(frozen=True)
class NarPreoffDailyAudit:
    race_day_jst: str
    flat_races: int
    out_of_scope_banei_races: int
    registered_horses: int
    earliest_off_utc: str
    host_captured_utc: str
    min_lead_seconds: int
    official_zip_structure_validated: bool = True
    host_clock_independently_attested: bool = False
    race_schedule_independently_verified: bool = False
    reused_existing_private_capture: bool = False
    before_off_forecast_exists: bool = False
    real_wagers_placed: bool = False
    positive_expected_value_demonstrated: bool = False
    known_nonstarters: int = 0


def _rows(data: bytes, required: set[str]) -> list[dict[str, str]]:
    if len(data) > _MAX_UNCOMPRESSED:
        raise NarPreoffDailyHold("NAR_PREOFF_CSV_TOO_LARGE")
    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            decoded = data.decode("cp932")
        except UnicodeDecodeError:
            raise NarPreoffDailyHold("NAR_PREOFF_CSV_ENCODING_UNRECOGNIZED") from None
    reader = csv.DictReader(StringIO(decoded))
    if (not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames)
            or not required.issubset(set(reader.fieldnames))):
        raise NarPreoffDailyHold("NAR_PREOFF_OFFICIAL_CSV_HEADER_MISMATCH")
    result = []
    for row in reader:
        if (len(result) >= 5000 or None in row
                or any(value is None for value in row.values())):
            raise NarPreoffDailyHold("NAR_PREOFF_OFFICIAL_CSV_ROW_INVALID")
        result.append(row)
    return result


def validate_official_daily_race_zip(
    blob: bytes, *, race_day: date, host_captured_utc: datetime,
    allow_known_nonstarters: bool = False,
) -> NarPreoffDailyAudit:
    """Validate DAILY input before any outcome can have occurred.

    This is an offline structure/missingness check, not a trusted timestamp,
    not proof of current roster, not odds, and not economic evidence.
    """
    if (type(blob) is not bytes or len(blob) > _MAX_COMPRESSED
            or len(blob) < 32 or not blob.startswith(b"PK\x03\x04")
            or not isinstance(race_day, date)
            or isinstance(race_day, datetime)
            or not isinstance(host_captured_utc, datetime)
            or host_captured_utc.tzinfo is None
            or host_captured_utc.utcoffset() is None):
        raise NarPreoffDailyHold("NAR_PREOFF_CAPTURE_INPUT_INVALID")
    captured = host_captured_utc.astimezone(timezone.utc)
    if race_day != captured.astimezone(_JST).date():
        raise NarPreoffDailyHold("NAR_PREOFF_CURRENT_JST_DAY_REQUIRED")
    try:
        with ZipFile(BytesIO(blob)) as package:
            infos = package.infolist()
            if not 2 <= len(infos) <= 4:
                raise NarPreoffDailyHold("NAR_PREOFF_ZIP_MEMBERS_UNEXPECTED")
            members = {}
            total = 0
            for info in infos:
                name = info.filename
                match = re.fullmatch(
                    rf"{race_day:%Y%m%d}_(racelist|horselist|payback)\.csv", name,
                )
                if (not match or info.is_dir() or info.flag_bits & 1
                        or info.file_size > _MAX_UNCOMPRESSED or match[1] in members):
                    raise NarPreoffDailyHold("NAR_PREOFF_ZIP_MEMBER_UNTRUSTED")
                members[match[1]] = name
                total += info.file_size
            if (total > _MAX_UNCOMPRESSED
                    or not {"racelist", "horselist"}.issubset(members)):
                raise NarPreoffDailyHold("NAR_PREOFF_REQUIRED_FILES_MISSING")
            race_rows = _rows(package.read(members["racelist"]), {
                "競馬場", "競走年月日", "レース番号", "発走時刻", "頭数",
            })
            horse_rows = _rows(package.read(members["horselist"]), {
                "競馬場", "競走年月日", "レース番号", "馬番", "馬名",
                *_RESULT_HORSE_COLUMNS,
            })
    except (BadZipFile, RuntimeError, OSError, UnicodeError) as exc:
        raise NarPreoffDailyHold("NAR_PREOFF_ZIP_UNREADABLE") from exc
    if not 1 <= len(race_rows) <= 300 or not 4 <= len(horse_rows) <= 4500:
        raise NarPreoffDailyHold("NAR_PREOFF_RACE_OR_ROSTER_EMPTY")
    schedule = {}
    banei_count = 0
    for row in race_rows:
        if row["競走年月日"].strip() != race_day.strftime("%Y%m%d"):
            raise NarPreoffDailyHold("NAR_PREOFF_RACE_DATE_MISMATCH")
        place, number = row["競馬場"].strip(), row["レース番号"].strip()
        if place.startswith("帯広"):
            banei_count += 1
            continue
        clock = row["発走時刻"].strip().replace(":", "")
        headcount = row["頭数"].strip()
        if (not place or not number.isdecimal() or not 1 <= int(number) <= 20
                or not re.fullmatch(r"\d{4}", clock)
                or not headcount.isdecimal() or not 4 <= int(headcount) <= 18):
            raise NarPreoffDailyHold("NAR_PREOFF_UNSUPPORTED_SCHEDULE")
        hour, minute = int(clock[:2]), int(clock[2:])
        if hour > 23 or minute > 59:
            raise NarPreoffDailyHold("NAR_PREOFF_INVALID_OFF_TIME")
        # The official daily race list includes post-event outcome fields too.
        if any((value or "").strip() for key, value in row.items()
               if key.startswith(_RESULT_RACE_PREFIXES)):
            raise NarPreoffDailyHold("NAR_PREOFF_POST_EVENT_RACE_DATA_PRESENT")
        key = (place, number)
        if key in schedule:
            raise NarPreoffDailyHold("NAR_PREOFF_DUPLICATE_RACE")
        off = datetime.combine(race_day, time(hour, minute), _JST)
        schedule[key] = (int(headcount), off.astimezone(timezone.utc))
    if not schedule:
        raise NarPreoffDailyHold("NAR_PREOFF_NO_IN_SCOPE_FLAT_RACES")
    earliest = min(off for _, off in schedule.values())
    if captured + _MIN_LEAD >= earliest:
        raise NarPreoffDailyHold("NAR_PREOFF_NOT_EARLY_ENOUGH")
    counts = {}
    nonstarters = {}
    for row in horse_rows:
        if row["競馬場"].strip().startswith("帯広"):
            continue
        if row["競走年月日"].strip() != race_day.strftime("%Y%m%d"):
            raise NarPreoffDailyHold("NAR_PREOFF_HORSE_DATE_MISMATCH")
        key = (row["競馬場"].strip(), row["レース番号"].strip())
        number = row["馬番"].strip()
        if key not in schedule:
            raise NarPreoffDailyHold("NAR_PREOFF_HORSE_RACE_KEY_UNKNOWN")
        if not number.isdecimal() or not 1 <= int(number) <= 18:
            raise NarPreoffDailyHold("NAR_PREOFF_HORSE_NUMBER_INVALID")
        if not row["馬名"].strip():
            raise NarPreoffDailyHold("NAR_PREOFF_HORSE_NAME_EMPTY")
        rank = row["着順"].strip()
        if rank in {"取消", "出走取消", "除外", "競走除外"}:
            raise NarPreoffDailyHold("NAR_PREOFF_HORSE_RANK_SCRATCH_STATUS")
        if rank in {"0", "00", "０", "００"}:
            raise NarPreoffDailyHold("NAR_PREOFF_HORSE_RANK_ZERO_PLACEHOLDER")
        if rank:
            raise NarPreoffDailyHold("NAR_PREOFF_HORSE_RANK_NONEMPTY")
        for column, reason in (
            ("タイム", "NAR_PREOFF_HORSE_TIME_NONEMPTY"),
            ("着差", "NAR_PREOFF_HORSE_MARGIN_NONEMPTY"),
            ("上がり3F", "NAR_PREOFF_HORSE_LAST3F_NONEMPTY"),
        ):
            if row[column].strip():
                if (column == "着差" and allow_known_nonstarters is True
                        and preoff_nonstarter(row) is not None):
                    nonstarters.setdefault(key, set()).add(number)
                else:
                    raise NarPreoffDailyHold(reason)
        counts.setdefault(key, set())
        if number in counts[key]:
            raise NarPreoffDailyHold("NAR_PREOFF_DUPLICATE_HORSE_NUMBER")
        counts[key].add(number)
    if set(counts) != set(schedule) or any(
        len(counts[k]) != total for k, (total, _) in schedule.items()
    ):
        raise NarPreoffDailyHold("NAR_PREOFF_INCOMPLETE_RACE_ROSTER")
    if any(len(counts[k]) - len(nonstarters.get(k, set())) < 4 for k in counts):
        raise NarPreoffDailyHold("NAR_PREOFF_INCOMPLETE_RACE_ROSTER")
    return NarPreoffDailyAudit(
        known_nonstarters=sum(map(len, nonstarters.values())),
        race_day_jst=race_day.isoformat(), flat_races=len(schedule),
        out_of_scope_banei_races=banei_count,
        registered_horses=sum(map(len, counts.values())),
        earliest_off_utc=earliest.isoformat().replace("+00:00", "Z"),
        host_captured_utc=captured.isoformat().replace("+00:00", "Z"),
        min_lead_seconds=int((earliest - captured).total_seconds()),
    )


def _safe_private_directory(path: Path) -> bool:
    if not path.is_dir() or path.is_symlink():
        return False
    return not bool(getattr(path.lstat(), "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


class _RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _reserve_daily_request(directory: Path, phase: str, now_utc: datetime) -> None:
    """Count attempted requests, including errors, before any network access."""
    if (phase not in {"preoff", "postevent"} or now_utc.utcoffset() is None
            or not _safe_private_directory(directory)):
        raise NarPreoffDailyHold("NAR_DAILY_REQUEST_CONTEXT_INVALID")
    now = now_utc.astimezone(timezone.utc)
    day = now.astimezone(_JST).date()
    lock = directory / f".{day:%Y%m%d}_official_daily_request_gate.lock"
    try:
        with lock.open("x", encoding="ascii"):
            pass
    except FileExistsError as exc:
        raise NarPreoffDailyHold("NAR_DAILY_REQUEST_GATE_BUSY") from exc
    try:
        marker = directory / f".{day:%Y%m%d}_official_{phase}_attempt.txt"
        if marker.exists() or marker.is_symlink():
            raise NarPreoffDailyHold("NAR_DAILY_PHASE_ALREADY_ATTEMPTED")
        for checked_day in (day, day - timedelta(days=1)):
            for checked_phase in ("preoff", "postevent"):
                if checked_day == day and checked_phase == phase:
                    continue
                prior = directory / f".{checked_day:%Y%m%d}_official_{checked_phase}_attempt.txt"
                if prior.is_symlink():
                    raise NarPreoffDailyHold("NAR_DAILY_REQUEST_LEDGER_INVALID")
                if prior.exists():
                    if not prior.is_file() or prior.stat().st_size > 128:
                        raise NarPreoffDailyHold("NAR_DAILY_REQUEST_LEDGER_INVALID")
                    stamp = datetime.fromisoformat(prior.read_text(encoding="ascii"))
                    if (stamp.utcoffset() is None or
                            stamp.astimezone(_JST).date() != checked_day or
                            now - stamp.astimezone(timezone.utc) < timedelta(minutes=2)):
                        raise NarPreoffDailyHold("NAR_DAILY_REQUEST_INTERVAL_HOLD")
        with marker.open("x", encoding="ascii") as handle:
            handle.write(now.isoformat())
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        lock.unlink()


def request_official_daily_zip_once(
    directory: Path, phase: str, now_utc: datetime, *, max_bytes: int,
) -> tuple[str | None, bytes]:
    """Fixed public download endpoint, no redirects/retry; keep bytes local."""
    _reserve_daily_request(directory, phase, now_utc)
    request = urllib.request.Request(
        _OFFICIAL_RACE, headers={"User-Agent": "HorseRacingPredictions/1.0 personal research"},
    )
    opener = urllib.request.build_opener(_RejectRedirect())
    with opener.open(request, timeout=30) as response:
        if response.geturl() != _OFFICIAL_RACE:
            raise NarPreoffDailyHold("NAR_DAILY_REDIRECT_REJECTED")
        filename = response.headers.get_filename()
        blob = response.read(max_bytes + 1)
    if len(blob) > max_bytes or not blob.startswith(b"PK\x03\x04"):
        raise NarPreoffDailyHold("NAR_DAILY_SOURCE_NOT_ZIP_OR_TOO_LARGE")
    return filename, blob


def _quarantine_rejected_source(directory: Path, blob: bytes, observed: datetime,
                                reason: str) -> None:
    """Preserve bounded rejected bytes privately for offline diagnosis ONLY."""
    if (not _safe_private_directory(directory) or type(blob) is not bytes
            or not 32 <= len(blob) <= _MAX_COMPRESSED or not blob.startswith(b"PK\x03\x04")
            or observed.utcoffset() is None or reason not in _STATIC_CAPTURE_REASONS):
        raise NarPreoffDailyHold("NAR_PREOFF_REJECTED_SOURCE_QUARANTINE_HOLD")
    quarantine = directory / "rejected-preoff-diagnostics"
    quarantine.mkdir(exist_ok=True)
    if not _safe_private_directory(quarantine):
        raise NarPreoffDailyHold("NAR_PREOFF_REJECTED_SOURCE_QUARANTINE_HOLD")
    day = observed.astimezone(_JST).date()
    # One private rejected snapshot per date. No normal capture filename.
    target = quarantine / f"{day:%Y%m%d}_rejected_diagnostic.zip"
    metadata = quarantine / f"{day:%Y%m%d}_rejected_diagnostic_PRIVATE.json"
    if target.exists() or target.is_symlink() or metadata.exists() or metadata.is_symlink():
        raise NarPreoffDailyHold("NAR_PREOFF_REJECTED_SOURCE_QUARANTINE_HOLD")
    salt = secrets.token_bytes(32)
    record = {
        "schema": "NAR.RejectedPreoffDiagnostic.v1",
        "observed_utc": observed.astimezone(timezone.utc).isoformat(),
        "reason": reason,
        "salt_hex_PRIVATE": salt.hex(),
        "salted_rejected_sha256_PRIVATE": sha256(
            b"NAR_REJECTED_DIAGNOSTIC_V1\x00" + salt + blob
        ).hexdigest(),
        "forecast_use_permitted": False,
        "upload_permitted": False,
    }
    for path, payload in ((target, blob),
                          (metadata, json.dumps(record, sort_keys=True).encode("utf-8"))):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())


def capture_once(*, directory: Path, now_utc: datetime) -> NarPreoffDailyAudit:
    """Single official fetch; rejected ZIPs are isolated, never forecast inputs."""
    day = now_utc.astimezone(_JST).date()
    if not directory.is_dir() or directory.is_symlink():
        raise NarPreoffDailyHold("NAR_PREOFF_PRIVATE_DIRECTORY_INVALID")
    existing = list(directory.glob(f"{day:%Y%m%d}_????????T??????Z_race.zip"))
    if len(existing) > 1:
        raise NarPreoffDailyHold("NAR_PREOFF_MULTIPLE_EXISTING_CAPTURES")
    if existing:
        from dataclasses import replace
        original = existing[0]
        evidence = original.with_name(
            original.name.replace("_race.zip", "_private_provenance.json")
        )
        if original.is_symlink() or not evidence.is_file() or evidence.is_symlink():
            raise NarPreoffDailyHold("NAR_PREOFF_EXISTING_PROVENANCE_INVALID")
        metadata = json.loads(evidence.read_text(encoding="utf-8"))
        source = original.read_bytes()
        saved_salt = bytes.fromhex(metadata["salt_hex_PRIVATE"])
        calculated = sha256(
            b"NAR_OFFICIAL_DAILY_RACE_V1" + bytes([0]) + saved_salt + source
        ).hexdigest()
        if (metadata.get("schema") != "NAR.OfficialDailyPreoffCapture.v1"
                or metadata.get("source") != _OFFICIAL_RACE
                or len(saved_salt) != 32
                or not secrets.compare_digest(
                    calculated, metadata["salted_zip_sha256_PRIVATE"]
                )):
            raise NarPreoffDailyHold("NAR_PREOFF_EXISTING_ZIP_HASH_MISMATCH")
        originally_observed = datetime.fromisoformat(
            metadata["host_captured_utc"].replace("Z", "+00:00")
        )
        verified = validate_official_daily_race_zip(
            source, race_day=day, host_captured_utc=originally_observed,
            allow_known_nonstarters=True,
        )
        if (verified.earliest_off_utc != metadata["earliest_off_utc"]
                or verified.flat_races != metadata["race_count"]):
            raise NarPreoffDailyHold("NAR_PREOFF_EXISTING_ZIP_AUDIT_MISMATCH")
        return replace(verified, reused_existing_private_capture=True)
    _, blob = request_official_daily_zip_once(
        directory, "preoff", now_utc, max_bytes=_MAX_COMPRESSED,
    )
    after_download = datetime.now(timezone.utc)
    try:
        audit = validate_official_daily_race_zip(
            blob, race_day=day, host_captured_utc=after_download,
            allow_known_nonstarters=True,
        )
    except NarPreoffDailyHold as exc:
        _quarantine_rejected_source(directory, blob, after_download,
                                    _static_capture_reason(exc))
        raise
    stamp = after_download.strftime("%Y%m%dT%H%M%SZ")
    target = directory / f"{day:%Y%m%d}_{stamp}_race.zip"
    provenance = directory / f"{day:%Y%m%d}_{stamp}_private_provenance.json"
    salt = secrets.token_bytes(32)
    record = {
        "schema": "NAR.OfficialDailyPreoffCapture.v1",
        "source": _OFFICIAL_RACE,
        "host_captured_utc": audit.host_captured_utc,
        "earliest_off_utc": audit.earliest_off_utc,
        "race_count": audit.flat_races,
        "salt_hex_PRIVATE": salt.hex(),
        "salted_zip_sha256_PRIVATE": sha256(
            b"NAR_OFFICIAL_DAILY_RACE_V1\x00" + salt + blob,
        ).hexdigest(),
        "independent_preoff_attestation": False,
        "source_and_provenance_never_upload": True,
    }
    # Exclusive creation: no modifications to any existing ZIP or private data.
    for path, payload in (
        (target, blob),
        (provenance, json.dumps(record, sort_keys=True).encode("utf-8")),
    ):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    return audit


_STATIC_CAPTURE_REASONS = frozenset({
    "NAR_DAILY_PHASE_ALREADY_ATTEMPTED",
    "NAR_DAILY_REDIRECT_REJECTED",
    "NAR_DAILY_REQUEST_CONTEXT_INVALID",
    "NAR_DAILY_REQUEST_GATE_BUSY",
    "NAR_DAILY_REQUEST_INTERVAL_HOLD",
    "NAR_DAILY_REQUEST_LEDGER_INVALID",
    "NAR_DAILY_SOURCE_NOT_ZIP_OR_TOO_LARGE",
    "NAR_PREOFF_CAPTURE_INPUT_INVALID",
    "NAR_PREOFF_CSV_ENCODING_UNRECOGNIZED",
    "NAR_PREOFF_CSV_TOO_LARGE",
    "NAR_PREOFF_CURRENT_JST_DAY_REQUIRED",
    "NAR_PREOFF_DUPLICATE_HORSE_NUMBER",
    "NAR_PREOFF_DUPLICATE_RACE",
    "NAR_PREOFF_EXISTING_PROVENANCE_INVALID",
    "NAR_PREOFF_EXISTING_ZIP_AUDIT_MISMATCH",
    "NAR_PREOFF_EXISTING_ZIP_HASH_MISMATCH",
    "NAR_PREOFF_HORSE_DATE_MISMATCH",
    "NAR_PREOFF_HORSE_RESULTS_OR_ROSTER_INVALID",
    "NAR_PREOFF_HORSE_RACE_KEY_UNKNOWN",
    "NAR_PREOFF_HORSE_NUMBER_INVALID",
    "NAR_PREOFF_HORSE_NAME_EMPTY",
    "NAR_PREOFF_HORSE_RANK_SCRATCH_STATUS",
    "NAR_PREOFF_HORSE_RANK_ZERO_PLACEHOLDER",
    "NAR_PREOFF_HORSE_RANK_NONEMPTY",
    "NAR_PREOFF_HORSE_TIME_NONEMPTY",
    "NAR_PREOFF_HORSE_MARGIN_NONEMPTY",
    "NAR_PREOFF_HORSE_LAST3F_NONEMPTY",
    "NAR_PREOFF_REJECTED_SOURCE_QUARANTINE_HOLD",
    "NAR_PREOFF_INCOMPLETE_RACE_ROSTER",
    "NAR_PREOFF_INVALID_OFF_TIME",
    "NAR_PREOFF_MULTIPLE_EXISTING_CAPTURES",
    "NAR_PREOFF_NOT_EARLY_ENOUGH",
    "NAR_PREOFF_NO_IN_SCOPE_FLAT_RACES",
    "NAR_PREOFF_OFFICIAL_CSV_HEADER_MISMATCH",
    "NAR_PREOFF_OFFICIAL_CSV_ROW_INVALID",
    "NAR_PREOFF_POST_EVENT_RACE_DATA_PRESENT",
    "NAR_PREOFF_PRIVATE_DIRECTORY_INVALID",
    "NAR_PREOFF_RACE_DATE_MISMATCH",
    "NAR_PREOFF_RACE_OR_ROSTER_EMPTY",
    "NAR_PREOFF_REQUIRED_FILES_MISSING",
    "NAR_PREOFF_UNSUPPORTED_SCHEDULE",
    "NAR_PREOFF_ZIP_MEMBERS_UNEXPECTED",
    "NAR_PREOFF_ZIP_MEMBER_UNTRUSTED",
    "NAR_PREOFF_ZIP_UNREADABLE",
    "NAR_DAILY_HTTP_REDIRECT_HOLD",
    "NAR_DAILY_HTTP_ACCESS_HOLD",
    "NAR_DAILY_HTTP_RATE_LIMIT_HOLD",
    "NAR_DAILY_HTTP_OTHER_HOLD",
    "NAR_DAILY_NETWORK_HOLD",
    "NAR_DAILY_PRIVATE_IO_HOLD",
    "NAR_DAILY_UNCLASSIFIED_HOLD",
})


def _static_capture_reason(exc: Exception) -> str:
    """Return only fixed diagnostic codes; never surface exception payloads."""
    if isinstance(exc, NarPreoffDailyHold) and str(exc) in _STATIC_CAPTURE_REASONS:
        return str(exc)
    if isinstance(exc, urllib.error.HTTPError):
        if 300 <= exc.code < 400:
            return "NAR_DAILY_HTTP_REDIRECT_HOLD"
        if exc.code in (401, 403):
            return "NAR_DAILY_HTTP_ACCESS_HOLD"
        if exc.code == 429:
            return "NAR_DAILY_HTTP_RATE_LIMIT_HOLD"
        return "NAR_DAILY_HTTP_OTHER_HOLD"
    if isinstance(exc, (urllib.error.URLError, TimeoutError)):
        return "NAR_DAILY_NETWORK_HOLD"
    if isinstance(exc, OSError):
        return "NAR_DAILY_PRIVATE_IO_HOLD"
    return "NAR_DAILY_UNCLASSIFIED_HOLD"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--private-output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        audit = capture_once(
            directory=args.private_output_dir,
            now_utc=datetime.now(timezone.utc),
        )
    except Exception as exc:
        # No private ZIP path, identity, raw row, stack trace or digest in CI.
        print(json.dumps({
            "schema": "NAR.OfficialDailyPreoffCapture.v1", "result": "HOLD",
            "staticReason": _static_capture_reason(exc),
            "source_bytes_uploaded": False, "positive_ev_proven": False,
        }, sort_keys=True))
        return 2
    print(json.dumps({
        "schema": "NAR.OfficialDailyPreoffCapture.v1", "result": "PASS",
        "registered_races": audit.flat_races,
        "registered_horses": audit.registered_horses,
        "excluded_banei_races": audit.out_of_scope_banei_races,
        "lead_minutes": audit.min_lead_seconds // 60,
        "reused_existing_capture": audit.reused_existing_private_capture,
        "preoff_forecast_created": False,
        "independent_preoff_proof": False, "source_bytes_uploaded": False,
        "positive_ev_proven": False,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
