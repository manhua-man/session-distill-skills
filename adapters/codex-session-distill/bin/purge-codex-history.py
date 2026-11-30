#!/usr/bin/env python3
"""Safely prune orphaned and archived-without-jsonl projections from Codex thread_history_1.sqlite."""

from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path
from typing import Any


def resolve_codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def _clean_path(raw_path: str) -> Path:
    if raw_path.startswith("\\\\?\\"):
        raw_path = raw_path[4:]
    return Path(raw_path)


def collect_purge_targets(
    codex_home: Path,
    *,
    include_archived_files: bool = False,
) -> dict[str, Any]:
    state_db = codex_home / "state_5.sqlite"
    history_db = codex_home / "thread_history_1.sqlite"
    if not state_db.exists() or not history_db.exists():
        return {"orphan_ids": set(), "archived_ids": set(), "target_ids": set(), "active_count": 0}

    s5 = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True)
    th = sqlite3.connect(f"file:{history_db}?mode=ro", uri=True)
    try:
        rows = s5.execute("SELECT id, archived, rollout_path FROM threads").fetchall()
        active_ids: set[str] = set()
        archived_targets: set[str] = set()
        all_state_ids: set[str] = set()
        for tid, archived, rollout_path in rows:
            if not tid:
                continue
            all_state_ids.add(tid)
            if int(archived or 0) == 0:
                active_ids.add(tid)
            else:
                if include_archived_files or not rollout_path or not _clean_path(rollout_path).exists():
                    archived_targets.add(tid)

        th_ids: set[str] = set()
        for table in ("thread_items", "thread_turns", "thread_history_projection_state", "thread_realtime_items"):
            try:
                for (tid,) in th.execute(f'SELECT DISTINCT thread_id FROM "{table}"').fetchall():
                    if tid:
                        th_ids.add(tid)
            except sqlite3.Error:
                pass

        orphan_ids = th_ids - all_state_ids
        archived_in_th = archived_targets & th_ids
        target_ids = (orphan_ids | archived_in_th) - active_ids
        return {
            "orphan_ids": orphan_ids,
            "archived_ids": archived_in_th,
            "target_ids": target_ids,
            "active_count": len(active_ids),
        }
    finally:
        s5.close()
        th.close()


def purge_codex_history(
    codex_home: Path | None = None,
    *,
    execute: bool = False,
    include_archived_files: bool = False,
    vacuum: bool = True,
) -> dict[str, Any]:
    home = codex_home or resolve_codex_home()
    history_db = home / "thread_history_1.sqlite"
    info = collect_purge_targets(home, include_archived_files=include_archived_files)
    target_ids = sorted(info["target_ids"])
    stats: dict[str, Any] = {
        "orphan_threads": len(info["orphan_ids"]),
        "archived_threads": len(info["archived_ids"]),
        "target_threads": len(target_ids),
        "active_protected": info["active_count"],
        "deleted_rows": 0,
        "before_bytes": history_db.stat().st_size if history_db.exists() else 0,
        "after_bytes": history_db.stat().st_size if history_db.exists() else 0,
    }
    if not execute or not target_ids or not history_db.exists():
        return stats

    conn = sqlite3.connect(str(history_db), timeout=30)
    try:
        cur = conn.cursor()
        batch_size = 500
        for i in range(0, len(target_ids), batch_size):
            batch = target_ids[i : i + batch_size]
            placeholders = ",".join("?" for _ in batch)
            for table in ("thread_items", "thread_turns", "thread_history_projection_state", "thread_realtime_items"):
                try:
                    cur.execute(f'DELETE FROM "{table}" WHERE thread_id IN ({placeholders})', batch)
                    stats["deleted_rows"] += max(0, cur.rowcount)
                except sqlite3.Error:
                    pass
        conn.commit()
        cur.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if vacuum:
            cur.execute("VACUUM")
    finally:
        conn.close()

    stats["after_bytes"] = history_db.stat().st_size
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Purge orphaned and archived projections from Codex thread_history_1.sqlite")
    parser.add_argument("--execute", action="store_true", help="Apply deletion and VACUUM (default is dry-run)")
    parser.add_argument("--include-archived-files", action="store_true", help="Also purge archived==1 threads whose .jsonl still exists")
    parser.add_argument("--no-vacuum", action="store_true", help="Skip VACUUM after deletion")
    args = parser.parse_args()

    stats = purge_codex_history(
        execute=args.execute,
        include_archived_files=args.include_archived_files,
        vacuum=not args.no_vacuum,
    )
    mode = "EXECUTE" if args.execute else "DRY-RUN"
    print(f"==> Codex thread_history_1.sqlite purge ({mode})")
    print(f"  Active threads protected (archived == 0): {stats['active_protected']}")
    print(f"  Orphan threads (not in state_5): {stats['orphan_threads']}")
    print(f"  Archived threads (archived == 1): {stats['archived_threads']}")
    print(f"  Total target threads: {stats['target_threads']}")
    if args.execute:
        before_gb = stats["before_bytes"] / (1024 ** 3)
        after_gb = stats["after_bytes"] / (1024 ** 3)
        print(f"  Deleted rows: {stats['deleted_rows']}")
        print(f"  Size: {before_gb:.2f} GB -> {after_gb:.2f} GB")
    else:
        print("  Tip: pass --execute to delete and VACUUM.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
