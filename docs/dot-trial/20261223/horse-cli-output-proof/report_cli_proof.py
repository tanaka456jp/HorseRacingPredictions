import argparse
import json
import os
from pathlib import Path

from horse_racing_predictions.residual_paper_evidence import (
    build_residual_v12_paper_evidence_report,
)


def _exclusive_report(output: str, ledger: str, contents: str) -> None:
    """Create a new report only through an anchored, non-link directory.

    Existing outputs (including hardlinks) are never replaced. A failed file
    write is not a successful receipt; never unlink a possibly replaced name.
    Windows file output requires a separately verified ownership implementation;
    stdout-only reporting remains available without touching the filesystem.
    """
    if (os.name != 'posix' or os.open not in os.supports_dir_fd
            or not hasattr(os, 'O_NOFOLLOW') or not hasattr(os, 'O_DIRECTORY')):
        raise ValueError('Anchored output unavailable; omit --output for stdout only')
    target = Path(output).absolute()
    if '..' in target.parts or not target.name or ':' in target.name:
        raise ValueError('Invalid output path')
    original = Path(ledger).absolute()
    resolved = original.resolve(strict=True)
    forbidden = {str(p) + suffix for p in (original, resolved)
                 for suffix in ('', '-wal', '-shm', '-journal')}
    if str(target) in forbidden:
        raise ValueError('Output must not be the ledger or any of its sidecars')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, 'O_CLOEXEC', 0)
    parent_fd = os.open(target.anchor, flags)
    try:
        for part in target.parent.parts[1:]:
            child = os.open(part, flags, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = child
        parent_stat = os.fstat(parent_fd)
        file_flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, 'O_CLOEXEC', 0)
        fd = os.open(target.name, file_flags, 0o600, dir_fd=parent_fd)
        with os.fdopen(fd, 'w+b') as file:
            payload = contents.encode('utf-8')
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
            file.seek(0)
            if file.read(len(payload) + 1) != payload:
                raise ValueError('Output verification failed; report not certified')
            own = os.fstat(file.fileno())
        # A renamed parent, or replacement of the just-written name, means an
        # uncertain result; do not report success or remove any unknown file.
        observed_parent = target.parent.stat(follow_symlinks=False)
        observed = os.stat(target.name, dir_fd=parent_fd, follow_symlinks=False)
        if ((parent_stat.st_dev, parent_stat.st_ino) != (observed_parent.st_dev, observed_parent.st_ino)
            or (own.st_dev, own.st_ino) != (observed.st_dev, observed.st_ino)):
            raise ValueError('Output identity changed; report not certified')
    finally:
        os.close(parent_fd)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            'Print a sanitized evidence-sufficiency report for the '
            'prospective Residual v12 Paper v1 policy.'
        )
    )
    parser.add_argument('--ledger', default='data/paper/paper_trading.sqlite3')
    parser.add_argument('--output', default=None,
                        help='Optional NEW file in an existing directory (anchored POSIX only). Default: stdout.')
    args = parser.parse_args()
    report = build_residual_v12_paper_evidence_report(args.ledger)
    serialized = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output is not None:
        _exclusive_report(args.output, args.ledger, serialized)
    print(serialized)


if __name__ == '__main__':
    main()
