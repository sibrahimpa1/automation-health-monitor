"""Durable run history in SQLite. Webhooks retry, so the same run arriving twice is stored once."""
from __future__ import annotations

import json
import sqlite3


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("create table if not exists runs (id text primary key, automation text, at text, status text, body text)")
        self.db.execute("create index if not exists runs_auto on runs(automation, at)")

    def add(self, run: dict) -> bool:
        cur = self.db.execute("insert or ignore into runs values (?,?,?,?,?)", (run["id"], run["automation"], run["at"], run["status"], json.dumps(run)))
        self.db.commit()
        return cur.rowcount == 1

    def all(self) -> list:
        return [json.loads(b) for (b,) in self.db.execute("select body from runs order by at, id")]

    def count(self) -> int:
        return self.db.execute("select count(*) from runs").fetchone()[0]
