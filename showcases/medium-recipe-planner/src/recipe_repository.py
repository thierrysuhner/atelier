"""SQLite storage for recipes, their ingredients and their steps."""

from database import Database
from ingredient import Ingredient
from recipe import Recipe
from step import Step

_SELECT_ALL = """
SELECT r.id AS recipe_id,
       r.title AS title,
       r.servings AS servings,
       i.position AS ingredient_position,
       i.name AS ingredient_name,
       i.amount AS ingredient_amount,
       i.unit AS ingredient_unit,
       s.position AS step_position,
       s.text AS step_text
FROM recipe r
LEFT JOIN ingredient i ON i.recipe_id = r.id
LEFT JOIN step s ON s.recipe_id = r.id
ORDER BY r.title COLLATE NOCASE, r.id, i.position, s.position
"""


class RecipeRepository:
    """Implements: UC-01, UC-02, UC-03, UC-06"""

    def __init__(self, database: Database):
        """Use the given database for every read and write."""
        self.database = database

    def save(self, recipe: Recipe) -> Recipe:
        """Implements: UC-01, UC-02, UC-04, UC-06, UC-07, SC-01, REQ-009-AC1, REQ-009-AC2"""
        connection = self.database.connection()
        with connection:
            cursor = connection.execute(
                "INSERT INTO recipe (title, servings) VALUES (?, ?)",
                (recipe.title, recipe.servings),
            )
            recipe.id = cursor.lastrowid
            self._insert_children(connection, recipe)
        return recipe

    def find_all(self) -> list[Recipe]:
        """Implements: UC-01, UC-02, UC-03, UC-04, UC-05, UC-06, UC-07, SC-01, REQ-011-AC1"""
        connection = self.database.connection()
        rows = connection.execute(_SELECT_ALL).fetchall()
        recipes: dict[int, Recipe] = {}
        seen_ingredients: set[tuple[int, int]] = set()
        seen_steps: set[tuple[int, int]] = set()
        for row in rows:
            recipe_id = row["recipe_id"]
            recipe = recipes.get(recipe_id)
            if recipe is None:
                recipe = Recipe(
                    id=recipe_id,
                    title=row["title"],
                    servings=row["servings"],
                )
                recipes[recipe_id] = recipe
            if row["ingredient_name"] is not None:
                marker = (recipe_id, row["ingredient_position"])
                if marker not in seen_ingredients:
                    seen_ingredients.add(marker)
                    recipe.ingredients.append(
                        Ingredient(
                            name=row["ingredient_name"],
                            amount=row["ingredient_amount"],
                            unit=row["ingredient_unit"],
                        )
                    )
            if row["step_text"] is not None:
                marker = (recipe_id, row["step_position"])
                if marker not in seen_steps:
                    seen_steps.add(marker)
                    recipe.steps.append(
                        Step(position=row["step_position"], text=row["step_text"])
                    )
        return list(recipes.values())

    def find_by_id(self, recipe_id: int) -> Recipe | None:
        """Implements: UC-02, UC-04, UC-06, UC-01, SC-02, SC-04, SC-06, REQ-001-AC3"""
        connection = self.database.connection()
        row = connection.execute(
            "SELECT id, title, servings FROM recipe WHERE id = ?",
            (recipe_id,),
        ).fetchone()
        if row is None:
            return None
        recipe = Recipe(id=row["id"], title=row["title"], servings=row["servings"])
        for ingredient_row in connection.execute(
            "SELECT name, amount, unit FROM ingredient WHERE recipe_id = ? ORDER BY position",
            (recipe_id,),
        ).fetchall():
            recipe.ingredients.append(
                Ingredient(
                    name=ingredient_row["name"],
                    amount=ingredient_row["amount"],
                    unit=ingredient_row["unit"],
                )
            )
        for step_row in connection.execute(
            "SELECT position, text FROM step WHERE recipe_id = ? ORDER BY position",
            (recipe_id,),
        ).fetchall():
            recipe.steps.append(
                Step(position=step_row["position"], text=step_row["text"])
            )
        return recipe

    def update(self, recipe: Recipe) -> Recipe:
        """Implements: UC-02, SC-02, REQ-002-AC3"""
        connection = self.database.connection()
        with connection:
            connection.execute(
                "UPDATE recipe SET title = ?, servings = ? WHERE id = ?",
                (recipe.title, recipe.servings, recipe.id),
            )
            connection.execute(
                "DELETE FROM ingredient WHERE recipe_id = ?",
                (recipe.id,),
            )
            connection.execute(
                "DELETE FROM step WHERE recipe_id = ?",
                (recipe.id,),
            )
            self._insert_children(connection, recipe)
        return recipe

    def delete(self, recipe_id: int) -> None:
        """Implements: UC-03, UC-04, SC-03, SC-08, REQ-003-AC1, REQ-003-AC3"""
        connection = self.database.connection()
        with connection:
            connection.execute(
                "DELETE FROM ingredient WHERE recipe_id = ?",
                (recipe_id,),
            )
            connection.execute(
                "DELETE FROM step WHERE recipe_id = ?",
                (recipe_id,),
            )
            connection.execute(
                "DELETE FROM recipe WHERE id = ?",
                (recipe_id,),
            )

    def _insert_children(self, connection, recipe: Recipe) -> None:
        """Write the recipe's ingredients and steps in their given order."""
        for position, ingredient in enumerate(recipe.ingredients, start=1):
            connection.execute(
                "INSERT INTO ingredient (recipe_id, position, name, amount, unit)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    recipe.id,
                    position,
                    ingredient.name,
                    ingredient.amount,
                    ingredient.unit,
                ),
            )
        for step in recipe.steps:
            connection.execute(
                "INSERT INTO step (recipe_id, position, text) VALUES (?, ?, ?)",
                (recipe.id, step.position, step.text),
            )
