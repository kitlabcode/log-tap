import os
from collections.abc import Iterable, Mapping
from typing import Any

import psycopg
from psycopg.types.json import Jsonb


class LogStorage:
    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url or os.environ.get("DATABASE_URL")
        if not self.database_url:
            raise ValueError("DATABASE_URL is required")

    def insert_events(self, events: Iterable[Mapping[str, Any]]) -> int:
        rows = [
            (event["host"], event["source_file"], Jsonb(dict(event)))
            for event in events
        ]
        if not rows:
            return 0

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO log_events (host, source_file, payload)
                    VALUES (%s, %s, %s)
                    """,
                    rows,
                )
        return len(rows)

    def query_events(
        self,
        *,
        host: list[str] | None = None,
        source_file: list[str] | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        parameters: list[Any] = []

        if host:
            clauses.append("host = ANY(%s)")
            parameters.append(host)
        if source_file:
            clauses.append("source_file = ANY(%s)")
            parameters.append(source_file)
        if query:
            clauses.append("(payload::text ILIKE %s)")
            parameters.append(f"%{query}%")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        parameters.append(limit)

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT id, received_at, host, source_file, payload
                    FROM log_events
                    {where_sql}
                    ORDER BY received_at DESC, id DESC
                    LIMIT %s
                    """,
                    parameters,
                )
                rows = cursor.fetchall()

        return [
            self._serialize_row(row)
            for row in rows
        ]

    def query_events_after(
        self,
        after_id: int,
        *,
        host: list[str] | None = None,
        source_file: list[str] | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["id > %s"]
        parameters: list[Any] = [after_id]

        if host:
            clauses.append("host = ANY(%s)")
            parameters.append(host)
        if source_file:
            clauses.append("source_file = ANY(%s)")
            parameters.append(source_file)
        if query:
            clauses.append("payload::text ILIKE %s")
            parameters.append(f"%{query}%")
        parameters.append(limit)

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT id, received_at, host, source_file, payload
                    FROM log_events
                    WHERE {' AND '.join(clauses)}
                    ORDER BY id
                    LIMIT %s
                    """,
                    parameters,
                )
                rows = cursor.fetchall()

        return [self._serialize_row(row) for row in rows]

    def query_filter_values(self) -> dict[str, list[str]]:
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT 'host', host
                    FROM (
                        SELECT DISTINCT host
                        FROM log_events
                        ORDER BY host
                        LIMIT 1000
                    ) hosts
                    UNION ALL
                    SELECT 'source_file', source_file
                    FROM (
                        SELECT DISTINCT source_file
                        FROM log_events
                        ORDER BY source_file
                        LIMIT 1000
                    ) files
                    """
                )
                rows = cursor.fetchall()

        return {
            "hosts": [value for kind, value in rows if kind == "host"],
            "source_files": [
                value for kind, value in rows if kind == "source_file"
            ],
        }

    @staticmethod
    def _serialize_row(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "id": row[0],
            "received_at": row[1].isoformat(),
            "host": row[2],
            "source_file": row[3],
            "payload": row[4],
        }
