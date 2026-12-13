"""SQLite storage for the week plan entries."""

from database import Database
from plan_entry import PlanEntry


class EntryNotFound(Exception):
    """Raised when no plan entry exists for the requested slot."""


class PlanRepository:
    """Implements: UC-03, UC-04, UC-06"""

    def __init__(self, database: Database):
        """Use the given database for every read and write."""
        self.database = database

    def upsert_entry(self, entry: PlanEntry) -> PlanEntry:
        """Implements: UC-04, UC-01, UC-02, UC-06, UC-07, SC-04, REQ-004-AC3, REQ-009-AC1, REQ-016-AC2"""
        connection = self.database.connection()
        with connection:
            existing = connection.execute(
                "SELECT id FROM plan_entry WHERE week_start = ? AND day = ? AND slot = ?",
                (entry.week_start, entry.day, entry.slot),
            ).fetchone()
            if existing is None:
                cursor = connection.execute(
                    "INSERT INTO plan_entry (week_start, day, slot, servings, recipe_id)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (
                        entry.week_start,
                        entry.day,
                        entry.slot,
                        entry.servings,
                        entry.recipe_id,
                    ),
                )
                entry.id = cursor.lastrowid
            else:
                entry.id = existing["id"]
                connection.execute(
                    "UPDATE plan_entry SET servings = ?, recipe_id = ? WHERE id = ?",
                    (entry.servings, entry.recipe_id, entry.id),
                )
        return entry

    def find_by_week(self, week_start: str) -> list[PlanEntry]:
        """Implements: UC-04, UC-05, UC-06, UC-01, UC-02, UC-03, UC-07, SC-04, SC-05, SC-06, SC-09, REQ-011-AC2, REQ-013-AC3, REQ-016-AC3"""
        connection = self.database.connection()
        rows = connection.execute(
            "SELECT id, week_start, day, slot, servings, recipe_id"
            " FROM plan_entry WHERE week_start = ?"
            " ORDER BY id",
            (week_start,),
        ).fetchall()
        return [
            PlanEntry(
                id=row["id"],
                week_start=row["week_start"],
                day=row["day"],
                slot=row["slot"],
                servings=row["servings"],
                recipe_id=row["recipe_id"],
            )
            for row in rows
        ]

    def is_recipe_planned(self, recipe_id: int) -> bool:
        """Implements: UC-03, UC-04, SC-03, SC-08, REQ-003-AC2, REQ-003-AC3"""
        connection = self.database.connection()
        row = connection.execute(
            "SELECT id FROM plan_entry WHERE recipe_id = ? LIMIT 1",
            (recipe_id,),
        ).fetchone()
        return row is not None

    def update_servings(
        self,
        week_start: str,
        day: str,
        slot: str,
        servings: int,
    ) -> PlanEntry:
        """Implements: UC-04, UC-06, SC-09, REQ-006-AC2"""
        connection = self.database.connection()
        with connection:
            existing = connection.execute(
                "SELECT id, recipe_id FROM plan_entry"
                " WHERE week_start = ? AND day = ? AND slot = ?",
                (week_start, day, slot),
            ).fetchone()
            if existing is None:
                raise EntryNotFound(
                    f"No plan entry for {week_start} {day} {slot}"
                )
            connection.execute(
                "UPDATE plan_entry SET servings = ? WHERE id = ?",
                (servings, existing["id"]),
            )
        return PlanEntry(
            id=existing["id"],
            week_start=week_start,
            day=day,
            slot=slot,
            servings=servings,
            recipe_id=existing["recipe_id"],
        )

    def delete_entry(self, week_start: str, day: str, slot: str) -> None:
        """Implements: UC-04, UC-03, UC-06, SC-08, REQ-003-AC3, REQ-016-AC5"""
        connection = self.database.connection()
        with connection:
            connection.execute(
                "DELETE FROM plan_entry WHERE week_start = ? AND day = ? AND slot = ?",
                (week_start, day, slot),
            )
