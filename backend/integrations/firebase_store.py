"""Firebase Auth ID token verification, shared workspace linking, and Firestore Enterprise persistence."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Date, DateTime, create_engine, event, select
from sqlalchemy.orm import sessionmaker

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKSPACES_DIR = Path(os.getenv("FIREBASE_WORKSPACE_DIR", "/tmp/qf_workspaces"))
_WS_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

# Ordered parent-before-child so foreign keys (e.g. assistant_chunks -> assistant_documents) restore cleanly.
SYNC_TABLES = (
    "holdings",
    "fund_periods",
    "stock_days",
    "transactions",
    "watchlist",
    "strategy_presets",
    "transaction_requests",
    "trade_ledger_events",
    "assistant_turns",
    "assistant_documents",
    "assistant_chunks",
)

_init_lock = threading.Lock()
_firebase_ready = False
_firestore_client = None

_engines_lock = threading.Lock()
_engines: dict[str, tuple[Any, Any]] = {}
_ws_locks: dict[str, threading.RLock] = {}
_hydrated: set[str] = set()
_table_hashes: dict[tuple[str, str], str] = {}
_link_cache: dict[str, tuple[str | None, float]] = {}
_LINK_CACHE_TTL_SECONDS = 30.0


def _load_applet_config() -> dict[str, Any]:
    for candidate in (_REPO_ROOT / "firebase-applet-config.json", Path("firebase-applet-config.json")):
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
    return {}


def _project_and_database() -> tuple[str, str]:
    cfg = _load_applet_config()
    project_id = os.getenv("FIREBASE_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT") or cfg.get("projectId", "")
    database_id = os.getenv("FIRESTORE_DATABASE_ID") or cfg.get("firestoreDatabaseId") or "quantfolio-db"
    return project_id, database_id


def ensure_firebase() -> tuple[Any, Any]:
    """Initialize firebase_admin app and named Firestore Enterprise client once."""
    global _firebase_ready, _firestore_client
    if _firebase_ready and _firestore_client is not None:
        return _firebase_ready, _firestore_client
    with _init_lock:
        if not _firebase_ready:
            import firebase_admin

            project_id, _ = _project_and_database()
            if not firebase_admin._apps:
                options = {"projectId": project_id} if project_id else None
                firebase_admin.initialize_app(options=options)
            _firebase_ready = True
        if _firestore_client is None:
            from google.cloud import firestore

            project_id, database_id = _project_and_database()
            _firestore_client = firestore.Client(project=project_id or None, database=database_id)
    return _firebase_ready, _firestore_client


def check_firestore() -> bool:
    try:
        ensure_firebase()
        return True
    except Exception:
        logger.exception("Failed to initialize Firebase/Firestore")
        return False


def verify_bearer_token(authorization: str | None) -> dict[str, Any] | None:
    """Verify Firebase Auth Bearer ID token via Admin SDK and return decoded claims."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization[7:].strip()
    if not token or len(token) > 16384:
        return None
    try:
        ensure_firebase()
        from firebase_admin import auth as fb_auth

        decoded = fb_auth.verify_id_token(token, check_revoked=False)
        uid = decoded.get("uid")
        if not isinstance(uid, str) or not _WS_ID_PATTERN.fullmatch(uid):
            return None
        return {
            "uid": uid,
            "email": decoded.get("email"),
            "email_verified": bool(decoded.get("email_verified", False)),
            "name": decoded.get("name"),
            "picture": decoded.get("picture"),
        }
    except Exception as exc:
        logger.warning("Firebase ID token verification failed: %s", type(exc).__name__)
        return None


def resolve_workspace_id(uid: str, user_claims: dict[str, Any] | None = None) -> tuple[str, bool]:
    """Resolve canonical workspace ID: verified linked emails share a single /workspaces/{id} ledger."""
    if not user_claims or not user_claims.get("email_verified") or not user_claims.get("email"):
        return uid, False
    email_key = str(user_claims["email"]).strip().lower()
    if not email_key or "/" in email_key:
        return uid, False

    now_ts = datetime.now(timezone.utc).timestamp()
    cached = _link_cache.get(email_key)
    if cached is not None and cached[1] > now_ts:
        linked_ws = cached[0]
        return (linked_ws, True) if linked_ws else (uid, False)

    try:
        _, db = ensure_firebase()
        snap = db.collection("workspace_links").document(email_key).get()
        linked_ws = None
        if snap.exists:
            raw_ws = (snap.to_dict() or {}).get("workspaceId")
            if isinstance(raw_ws, str) and _WS_ID_PATTERN.fullmatch(raw_ws):
                linked_ws = raw_ws
        _link_cache[email_key] = (linked_ws, now_ts + _LINK_CACHE_TTL_SECONDS)
        return (linked_ws, True) if linked_ws else (uid, False)
    except Exception:
        logger.exception("Failed to check workspace_links for email")
        return uid, False


def _workspace_lock(ws_id: str) -> threading.RLock:
    with _engines_lock:
        lock = _ws_locks.get(ws_id)
        if lock is None:
            lock = _ws_locks[ws_id] = threading.RLock()
        return lock


def _get_or_create_engine(ws_id: str):
    if not _WS_ID_PATTERN.fullmatch(ws_id):
        raise ValueError("Invalid workspace ID")
    with _engines_lock:
        cached = _engines.get(ws_id)
        if cached is not None:
            return cached
        _WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)
        db_path = (_WORKSPACES_DIR / f"{ws_id}.db").as_posix()
        eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False}, hide_parameters=True)

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.close()

        factory = sessionmaker(autocommit=False, autoflush=False, bind=eng)

        from database import Base, _ensure_enum_constraint
        import models  # noqa: F401
        from features.transactions.rules import ACTION_CONSTRAINT, ALLOWED_ACTIONS
        from shared.assets.types import ASSET_TYPE_VALUES

        with eng.begin() as conn:
            Base.metadata.create_all(bind=conn)
            checks = [("transactions", "action", ACTION_CONSTRAINT, ALLOWED_ACTIONS)]
            checks.extend((t, "type", f"ck_{t}_asset_type", ASSET_TYPE_VALUES) for t in ("holdings", "transactions", "watchlist"))
            for table, column, name, values in checks:
                _ensure_enum_constraint(conn, table, column, name, values)

        _engines[ws_id] = (eng, factory)
        return eng, factory


def get_user_session(ws_id: str):
    _, factory = _get_or_create_engine(ws_id)
    return factory()


def _serialize_value(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.isoformat(timespec="microseconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return 0.0 if value == 0.0 else value
    return value


def _deserialize_value(column, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column.type, DateTime):
        if isinstance(value, str):
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            return dt
        if isinstance(value, datetime) and value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    if isinstance(column.type, Date):
        if isinstance(value, str):
            return date.fromisoformat(value[:10])
        return value
    return value


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _table_digest(rows: list[dict[str, Any]]) -> str:
    return hashlib.sha256(_canonical_json(rows).encode("utf-8")).hexdigest()


def compute_snapshot_hash(tables_map: dict[str, list[dict[str, Any]]]) -> str:
    normalized = {name: tables_map.get(name, []) for name in SYNC_TABLES}
    return hashlib.sha256(_canonical_json(normalized).encode("utf-8")).hexdigest()


def _tables_collection(db, ws_id: str, is_shared: bool):
    root_col = "workspaces" if is_shared else "users"
    return db.collection(root_col).document(ws_id).collection("tables")


def _load_tables_into_sqlite(eng, ws_id: str, docs_by_table: dict[str, list[dict[str, Any]]]) -> None:
    from database import Base
    import models  # noqa: F401

    with eng.begin() as conn:
        for table_name in reversed(SYNC_TABLES):
            table = Base.metadata.tables.get(table_name)
            if table is not None:
                conn.execute(table.delete())
        for table_name in SYNC_TABLES:
            table = Base.metadata.tables.get(table_name)
            raw_rows = docs_by_table.get(table_name, [])
            if table is None:
                continue
            valid_cols = {col.name: col for col in table.columns}
            for row in raw_rows:
                if not isinstance(row, dict):
                    raise ValueError(f"表 {table_name} 中的行数据必须是对象")
                cleaned = {
                    k: _deserialize_value(valid_cols[k], v)
                    for k, v in row.items()
                    if k in valid_cols
                }
                if cleaned:
                    conn.execute(table.insert().values(**cleaned))

    # Re-read canonical rows so hashes match SQLite's exact serialized representation.
    canonical = _read_all_tables_from_sqlite(eng)
    for table_name in SYNC_TABLES:
        _table_hashes[(ws_id, table_name)] = _table_digest(canonical[table_name])


def _read_all_tables_from_sqlite(eng) -> dict[str, list[dict[str, Any]]]:
    from database import Base
    import models  # noqa: F401

    result: dict[str, list[dict[str, Any]]] = {}
    with eng.connect() as conn:
        for table_name in SYNC_TABLES:
            table = Base.metadata.tables.get(table_name)
            if table is None:
                result[table_name] = []
                continue
            pk_cols = list(table.primary_key.columns)
            stmt = select(table)
            if pk_cols:
                stmt = stmt.order_by(*pk_cols)
            rows = [
                {k: _serialize_value(v) for k, v in dict(mapping).items()}
                for mapping in conn.execute(stmt).mappings().all()
            ]
            result[table_name] = rows
    return result


_FIRESTORE_SHARD_TARGET_BYTES = 500_000


def _split_rows_for_firestore(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Split rows into shards well below Firestore's 1 MiB single-document limit."""
    total_bytes = len(_canonical_json(rows).encode("utf-8"))
    if total_bytes <= _FIRESTORE_SHARD_TARGET_BYTES:
        return [rows]
    shards: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_bytes = 2
    for row in rows:
        row_bytes = len(_canonical_json(row).encode("utf-8")) + 1
        if current and current_bytes + row_bytes > _FIRESTORE_SHARD_TARGET_BYTES:
            shards.append(current)
            current = [row]
            current_bytes = 2 + row_bytes
        else:
            current.append(row)
            current_bytes += row_bytes
    if current:
        shards.append(current)
    return shards


def hydrate_workspace(ws_id: str, *, is_shared: bool = False) -> None:
    """Load persisted ledger tables from Firestore Enterprise into local SQLite on cold start."""
    if ws_id in _hydrated:
        return
    with _workspace_lock(ws_id):
        if ws_id in _hydrated:
            return
        eng, _ = _get_or_create_engine(ws_id)
        _, db = ensure_firebase()

        docs_by_table: dict[str, list[dict[str, Any]]] = {}
        sharded_manifests: dict[str, int] = {}
        shard_buckets: dict[str, dict[int, list[dict[str, Any]]]] = {}
        try:
            for snap in _tables_collection(db, ws_id, is_shared).stream():
                data = snap.to_dict() or {}
                if snap.id in SYNC_TABLES:
                    if data.get("sharded"):
                        sharded_manifests[snap.id] = int(data.get("shardCount") or 0)
                    else:
                        rows = data.get("rows")
                        if isinstance(rows, list):
                            docs_by_table[snap.id] = rows
                elif "__shard_" in snap.id:
                    tbl_name, idx_str = snap.id.rsplit("__shard_", 1)
                    if tbl_name in SYNC_TABLES and idx_str.isdecimal():
                        rows = data.get("rows")
                        if isinstance(rows, list):
                            shard_buckets.setdefault(tbl_name, {})[int(idx_str)] = rows
        except Exception:
            logger.exception("Failed to read Firestore workspace tables for ws_id=%s", ws_id)
            raise

        for tbl_name, expected_count in sharded_manifests.items():
            buckets = shard_buckets.get(tbl_name, {})
            merged: list[dict[str, Any]] = []
            for idx in range(expected_count):
                merged.extend(buckets.get(idx, []))
            docs_by_table[tbl_name] = merged

        _load_tables_into_sqlite(eng, ws_id, docs_by_table)
        _hydrated.add(ws_id)


def persist_workspace(
    ws_id: str,
    user_claims: dict[str, Any] | None = None,
    *,
    is_shared: bool = False,
    force_all: bool = False,
) -> dict[str, int]:
    """Persist any modified tables from local SQLite back to Firestore Enterprise."""
    with _workspace_lock(ws_id):
        eng, _ = _get_or_create_engine(ws_id)
        _, db = ensure_firebase()

        now_iso = datetime.now(timezone.utc).isoformat()
        canonical = _read_all_tables_from_sqlite(eng)
        counts = {name: len(rows) for name, rows in canonical.items()}
        to_write: list[tuple[str, list[dict[str, Any]], str]] = []

        for table_name in SYNC_TABLES:
            rows = canonical[table_name]
            digest = _table_digest(rows)
            if force_all or _table_hashes.get((ws_id, table_name)) != digest:
                to_write.append((table_name, rows, digest))

        if not to_write:
            return counts

        tables_col = _tables_collection(db, ws_id, is_shared)
        owner_meta = {"workspaceId": ws_id} if is_shared else {"uid": ws_id}
        batch = db.batch()
        for table_name, rows, _ in to_write:
            shards = _split_rows_for_firestore(rows)
            if len(shards) == 1:
                batch.set(tables_col.document(table_name), {
                    "table": table_name,
                    "sharded": False,
                    "rows": shards[0],
                    "updatedAt": now_iso,
                    **owner_meta,
                })
            else:
                batch.set(tables_col.document(table_name), {
                    "table": table_name,
                    "sharded": True,
                    "shardCount": len(shards),
                    "rowCount": len(rows),
                    "updatedAt": now_iso,
                    **owner_meta,
                })
                for idx, shard_rows in enumerate(shards):
                    batch.set(tables_col.document(f"{table_name}__shard_{idx}"), {
                        "table": table_name,
                        "shardIndex": idx,
                        "rows": shard_rows,
                        "updatedAt": now_iso,
                        **owner_meta,
                    })

        if is_shared:
            ws_ref = db.collection("workspaces").document(ws_id)
            batch.set(ws_ref, {
                "workspaceId": ws_id,
                "holdingCount": counts.get("holdings", 0),
                "transactionCount": counts.get("transactions", 0),
                "watchlistCount": counts.get("watchlist", 0),
                "updatedAt": now_iso,
            }, merge=True)

        # Also keep the authenticated caller's own /users/{uid} summary fresh.
        caller_uid = (user_claims or {}).get("uid") or (None if is_shared else ws_id)
        if isinstance(caller_uid, str) and _WS_ID_PATTERN.fullmatch(caller_uid):
            user_ref = db.collection("users").document(caller_uid)
            profile_update: dict[str, Any] = {
                "uid": caller_uid,
                "holdingCount": counts.get("holdings", 0),
                "transactionCount": counts.get("transactions", 0),
                "watchlistCount": counts.get("watchlist", 0),
                "updatedAt": now_iso,
            }
            if user_claims:
                if user_claims.get("name"):
                    profile_update["displayName"] = str(user_claims["name"])[:100]
                if user_claims.get("picture"):
                    profile_update["photoURL"] = str(user_claims["picture"])[:2048]
                if user_claims.get("email"):
                    profile_update["email"] = str(user_claims["email"])[:320]
            if not user_ref.get().exists:
                profile_update["createdAt"] = now_iso
            batch.set(user_ref, profile_update, merge=True)

        batch.commit()
        for table_name, _, digest in to_write:
            _table_hashes[(ws_id, table_name)] = digest
        return counts


def export_workspace_snapshot(ws_id: str, *, is_shared: bool = False) -> dict[str, Any]:
    """Return a canonical JSON snapshot of all ledger tables and their content SHA-256 hash."""
    hydrate_workspace(ws_id, is_shared=is_shared)
    with _workspace_lock(ws_id):
        eng, _ = _get_or_create_engine(ws_id)
        tables = _read_all_tables_from_sqlite(eng)
        rev_hash = compute_snapshot_hash(tables)
        return {
            "workspace_id": ws_id,
            "shared": is_shared,
            "revision_hash": rev_hash,
            "exported_at_utc": datetime.now(timezone.utc).isoformat(),
            "counts": {k: len(v) for k, v in tables.items()},
            "tables": tables,
        }


def import_workspace_snapshot(
    ws_id: str,
    incoming_tables: dict[str, Any],
    user_claims: dict[str, Any] | None = None,
    *,
    is_shared: bool = False,
    expected_revision_hash: str | None = None,
) -> dict[str, Any]:
    """Atomically validate, apply, and persist a full workspace table snapshot with optional optimistic lock."""
    hydrate_workspace(ws_id, is_shared=is_shared)
    with _workspace_lock(ws_id):
        eng, _ = _get_or_create_engine(ws_id)
        current_tables = _read_all_tables_from_sqlite(eng)
        current_hash = compute_snapshot_hash(current_tables)

        if expected_revision_hash and expected_revision_hash != current_hash:
            raise ConflictError(
                f"云端数据已更新，当前哈希 {current_hash[:12]} 与预期 {expected_revision_hash[:12]} 不一致，请先拉取合并。"
            )

        missing_tables = [name for name in SYNC_TABLES if name not in incoming_tables]
        if missing_tables:
            raise ValueError(f"同步快照缺少必要数据表: {', '.join(missing_tables)}")

        cleaned_tables: dict[str, list[dict[str, Any]]] = {}
        for table_name in SYNC_TABLES:
            rows = incoming_tables[table_name]
            if not isinstance(rows, list):
                raise ValueError(f"表 {table_name} 必须是数组")
            cleaned_tables[table_name] = rows

        # Validate & load atomically into SQLite (rolls back on any constraint/type violation).
        _load_tables_into_sqlite(eng, ws_id, cleaned_tables)
        try:
            # force_all=True because _load_tables_into_sqlite already updated _table_hashes to the new digests.
            counts = persist_workspace(ws_id, user_claims, is_shared=is_shared, force_all=True)
        except Exception:
            _load_tables_into_sqlite(eng, ws_id, current_tables)
            raise
        new_tables = _read_all_tables_from_sqlite(eng)
        new_hash = compute_snapshot_hash(new_tables)
        return {
            "workspace_id": ws_id,
            "shared": is_shared,
            "previous_revision_hash": current_hash,
            "revision_hash": new_hash,
            "synced_at_utc": datetime.now(timezone.utc).isoformat(),
            "counts": counts,
        }


class ConflictError(Exception):
    """Raised when optimistic lock expected_revision_hash does not match current cloud state."""
