"""SQLite storage for the manual shopping-list items."""

from database import Database
from manual_item import ManualItem


class ItemNotFound(Exception):
    """Raised when no manual item with that id exists on that week's list."""


class ManualItemRepository:
    """Implements: UC-07"""

    def __init__(self, database: Database):
        """Use the given database for every read and write."""
        self.database = database

    def add(self, week_start: str, text: str) -> ManualItem:
        """Implements: UC-07, UC-01, UC-02, UC-04, UC-06, SC-07, REQ-008-AC1, REQ-009-AC1"""
        connection = self.database.connection()
        with connection:
            cursor = connection.execute(
                "INSERT INTO manual_item (week_start, text) VALUES (?, ?)",
                (week_start, text),
            )
            item_id = cursor.lastrowid
        return ManualItem(id=item_id, week_start=week_start, text=text)

    def find_by_week(self, week_start: str) -> list[ManualItem]:
        """Implements: UC-06, UC-07, SC-06, REQ-008-AC1"""
        connection = self.database.connection()
        rows = connection.execute(
            "SELECT id, week_start, text FROM manual_item"
            " WHERE week_start = ? ORDER BY id",
            (week_start,),
        ).fetchall()
        return [
            ManualItem(id=row["id"], week_start=row["week_start"], text=row["text"])
            for row in rows
        ]

    def delete(self, week_start: str, item_id: int) -> None:
        """Implements: UC-07, SC-07, REQ-008-AC3"""
        connection = self.database.connection()
        with connection:
            cursor = connection.execute(
                "DELETE FROM manual_item WHERE week_start = ? AND id = ?",
                (week_start, item_id),
            )
            deleted = cursor.rowcount
        if not deleted:
            raise ItemNotFound(
                f"No manual item with id {item_id} on the list of week {week_start}"
            )
