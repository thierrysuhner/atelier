"""Connects the classes and starts the library as a small web application."""

import os

from catalog import Catalog
from flask import Flask, Response, request
from library_controller import LibraryController
from library_repository import LibraryRepository
from loan_service import LoanService
from member_registry import MemberRegistry

# The start page: librarians and members use a browser (decision D-001).
PAGE = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Library</title></head>
<body>
<h1>Library</h1>
<form action="/books" method="get">
  <label>Title <input name="query"></label> <button>Search</button>
</form>
</body>
</html>
"""


def create_app() -> Flask:
    repository = LibraryRepository()
    controller = LibraryController(
        Catalog(repository), MemberRegistry(repository), LoanService(repository)
    )
    app = Flask(__name__)

    @app.get("/")
    def page() -> Response:
        return Response(PAGE, mimetype="text/html")

    @app.get("/books")
    def search() -> Response:
        return controller.search(request.args.get("query", ""))

    @app.post("/books")
    def add_book() -> Response:
        data = request.get_json(force=True)
        return controller.add_book(data.get("title", ""), data.get("author", ""))

    @app.post("/members")
    def register_member() -> Response:
        data = request.get_json(force=True)
        return controller.register_member(data["name"], data["email"])

    @app.post("/loans")
    def borrow() -> Response:
        data = request.get_json(force=True)
        return controller.borrow(int(data["member_id"]), int(data["book_id"]))

    @app.post("/loans/<int:loan_id>/return")
    def return_book(loan_id: int) -> Response:
        return controller.return_book(loan_id)

    return app


if __name__ == "__main__":
    create_app().run(host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8000")))
