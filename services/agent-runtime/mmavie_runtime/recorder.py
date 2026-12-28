"""PostgreSQL session/event recorder for the Agent Runtime (schema v1 tables).

Mirrors every session and ordered SessionEvent into `sessions` and `session_events`, and
enforces ADR 0004 immutability when inline agent/policy specs arrive from the simulator:
if an (agent_id, version) or (campaign_id, version) already exists with different content,
the session is rejected with SpecConflict (HTTP 409) rather than overwriting history.

psycopg is imported lazily so the runtime works without it when MMAVIE_DATABASE_URL is unset.
"""
from __future__ import annotations

import json
from typing import Any

from mmavie_common.contracts.events import SessionEvent

from .conversation import Session, SpecConflict


class PostgresRecorder:
    def __init__(self, database_url: str):
        import psycopg  # noqa: F401 - fail fast at startup if persistence is configured without psycopg
        from psycopg.rows import dict_row

        self._dsn = database_url
        self._row_factory = dict_row

    async def _connect(self):
        import psycopg

        return await psycopg.AsyncConnection.connect(
            self._dsn, row_factory=self._row_factory, connect_timeout=3, autocommit=False,
        )

    @staticmethod
    async def _ensure_version(
        conn: Any,
        *,
        table: str,
        parent_table: str,
        id_col: str,
        obj_id: str,
        parent_payload: dict[str, Any],
        version: int,
        json_col: str,
        spec: dict[str, Any],
        extra_cols: dict[str, Any],
    ) -> None:
        from psycopg import sql
        from psycopg.types.json import Jsonb

        parent_cols = sql.SQL(", ").join(map(sql.Identifier, parent_payload))
        parent_ph = sql.SQL(", ").join(sql.Placeholder(k) for k in parent_payload)
        await conn.execute(
            sql.SQL("INSERT INTO {t} ({cols}) VALUES ({ph}) ON CONFLICT ({id}) DO NOTHING").format(
                t=sql.Identifier(parent_table), cols=parent_cols, ph=parent_ph, id=sql.Identifier(id_col),
            ),
            parent_payload,
        )
        cols = [id_col, "version", json_col, *extra_cols.keys()]
        vals: dict[str, Any] = {id_col: obj_id, "version": version, json_col: Jsonb(spec), **extra_cols}
        col_sql = sql.SQL(", ").join(map(sql.Identifier, cols))
        ph_sql = sql.SQL(", ").join(sql.Placeholder(c) for c in cols)
        cur = await conn.execute(
            sql.SQL(
                "INSERT INTO {t} ({cols}) VALUES ({ph}) ON CONFLICT ({id}, version) DO NOTHING RETURNING {jc}"
            ).format(
                t=sql.Identifier(table), cols=col_sql, ph=ph_sql,
                id=sql.Identifier(id_col), jc=sql.Identifier(json_col),
            ),
            vals,
        )
        if await cur.fetchone() is None:
            cur = await conn.execute(
                sql.SQL("SELECT {jc} AS spec FROM {t} WHERE {id} = %s AND version = %s").format(
                    jc=sql.Identifier(json_col), t=sql.Identifier(table), id=sql.Identifier(id_col),
                ),
                (obj_id, version),
            )
            row = await cur.fetchone()
            existing = row["spec"] if row else None
            if existing is not None and json.dumps(existing, sort_keys=True) != json.dumps(spec, sort_keys=True):
                raise SpecConflict(
                    f"immutable {table} ({obj_id}, v{version}) already exists with different content"
                )

    async def on_start(self, session: Session) -> None:
        from psycopg.types.json import Jsonb

        agent_spec = session.agent.model_dump(mode="json")
        policy_spec = session.policy.model_dump(mode="json")
        async with await self._connect() as conn:
            await conn.execute(
                "INSERT INTO workspaces (id, name) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
                (session.workspace_id, session.workspace_id),
            )
            await self._ensure_version(
                conn,
                table="agent_versions", parent_table="agents", id_col="agent_id",
                obj_id=session.agent.agent_id,
                parent_payload={"id": session.agent.agent_id, "workspace_id": session.workspace_id,
                                "name": session.agent.name},
                version=session.agent.version, json_col="spec", spec=agent_spec,
                extra_cols={"status": session.agent.status, "created_by": session.agent.created_by},
            )
            await self._ensure_version(
                conn,
                table="campaign_policies", parent_table="campaigns", id_col="campaign_id",
                obj_id=session.policy.campaign_id,
                parent_payload={"id": session.policy.campaign_id, "workspace_id": session.workspace_id,
                                "name": session.policy.campaign_id},
                version=session.policy.version, json_col="policy", spec=policy_spec,
                # CampaignPolicy carries no lifecycle status of its own; only
                # live telephony sessions imply an approved/published policy.
                # Simulator (browser/synthetic) specs are recorded as drafts
                # rather than silently becoming the published version.
                extra_cols={"status": "published" if session.transport in ("sip", "audiosocket") else "draft"},
            )
            await conn.execute(
                "INSERT INTO sessions (id, campaign_id, agent_id, agent_version, policy_version, transport, started_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (session.id, session.policy.campaign_id, session.agent.agent_id, session.agent.version,
                 session.policy.version, session.transport, session.started_at),
            )
            await conn.execute(
                "INSERT INTO audit_log (actor, action, target, detail) VALUES "
                "('agent-runtime', 'session.start', %s, %s)",
                (session.id, Jsonb({"agent_id": session.agent.agent_id, "agent_version": session.agent.version,
                                    "campaign_id": session.policy.campaign_id, "transport": session.transport})),
            )
            await conn.commit()

    async def on_events(self, session: Session, events: list[SessionEvent]) -> None:
        from psycopg.types.json import Jsonb

        rows = [
            (session.id, e.turn, e.type, e.ts, Jsonb(e.model_dump(mode="json")))
            for e in events
        ]
        async with await self._connect() as conn:
            await conn.executemany(
                "INSERT INTO session_events (session_id, turn, type, ts, payload) VALUES (%s, %s, %s, %s, %s)",
                rows,
            )
            await conn.commit()

    async def on_end(self, session: Session) -> None:
        async with await self._connect() as conn:
            await conn.execute(
                "UPDATE sessions SET ended_at = %s, end_reason = %s, disposition = %s WHERE id = %s",
                (session.ended_at, session.end_reason, session.state.disposition, session.id),
            )
            await conn.commit()
