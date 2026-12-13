"""SQLite access for the household recipe planner."""

import os
import sqlite3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS recipe (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    servings INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ingredient (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id INTEGER NOT NULL REFERENCES recipe(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    amount REAL NOT NULL,
    unit TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS step (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id INTEGER NOT NULL REFERENCES recipe(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    text TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plan_entry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start TEXT NOT NULL,
    day TEXT NOT NULL,
    slot TEXT NOT NULL,
    servings INTEGER NOT NULL,
    recipe_id INTEGER NOT NULL REFERENCES recipe(id),
    UNIQUE (week_start, day, slot)
);

CREATE TABLE IF NOT EXISTS manual_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start TEXT NOT NULL,
    text TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_plan_entry_week ON plan_entry (week_start);
CREATE INDEX IF NOT EXISTS idx_plan_entry_recipe ON plan_entry (recipe_id);
CREATE INDEX IF NOT EXISTS idx_manual_item_week ON manual_item (week_start);
CREATE INDEX IF NOT EXISTS idx_ingredient_recipe ON ingredient (recipe_id);
CREATE INDEX IF NOT EXISTS idx_step_recipe ON step (recipe_id);
"""


class Database:
    """Implements: UC-01, UC-04, UC-06, UC-07"""

    def __init__(self, path: str):
        """Remember the file path; no file is opened here."""
        self.path = path
        self._connection = None

    def initialize(self) -> None:
        """Implements: UC-01, UC-02, UC-04, UC-06, UC-07, REQ-009-AC1, REQ-009-AC2"""
        directory = os.path.dirname(os.path.abspath(self.path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        connection = sqlite3.connect(self.path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executescript(_SCHEMA)
        connection.commit()
        self._connection = connection

    def connection(self) -> sqlite3.Connection:
        """Implements: UC-01, UC-04, UC-06, UC-07"""
        if self._connection is None:
            self.initialize()
        return self._connection
