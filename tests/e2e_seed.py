"""The projects the browser tests and the README's screenshots use (step 24).

- `library`: the library example with everything approved, in the maintenance phase, with
  passing tests and a passing smoke test.
- `library-change` (step 41): the library with a change prepared at once, on its review page.
- `library-system`: the library with system tests (step 28) and a run where one fails, and
  a property test (step 29) that fails with its smallest failing input.
- `book-club` (with SCREENSHOTS=1): a new project whose analyst asks its first questions.
- `library-drift` (with SCREENSHOTS=1): the library with a method added by hand (drift).
- With SCREENSHOTS=1 the `library` also gets a real lint and type check and a mutation run
  (both in Docker).

    WORKSPACES_DIR=… python -m tests.e2e_seed
"""

import os

from app.core.schemas import OpenQuestion, RequirementsDoc
from app.core.test_results import save_run
from app.core.workspace import Workspace
from tests.test_drift import add_method, maintenance_project
from tests.test_test_engineer import passed

QUESTIONS = [
    OpenQuestion(id="Q-001", question="How do members find a book to read next?",
                 why="Decides whether the club votes, or one person picks.",
                 suggested_answers=["The members vote", "The organiser picks",
                                    "Random from a list"]),
    OpenQuestion(id="Q-002", question="Should the app remind members about the next meeting?",
                 why="A reminder needs e-mail or notifications, which changes the design.",
                 suggested_answers=["Yes, by e-mail", "Only shown in the app", "No reminders"]),
    OpenQuestion(id="Q-003", question="Who may add or remove members?",
                 why="Decides whether the app needs roles.",
                 suggested_answers=["Only the organiser", "Every member"]),
]  # fmt: skip


def main() -> None:
    names = Workspace.list()
    if "library" not in names:
        ws = maintenance_project("library")
        save_run(Workspace(ws.root), passed(("test_uc01_add_book", "test_uc04_late_fee")))
    if "library-system" not in names:
        from app.core import system_tests
        from tests.test_property_tests import PROPERTY, PROPERTY_FILE, PROPERTY_TEST
        from tests.test_system_tests import system_run, with_system_tests

        ws = with_system_tests(maintenance_project("library-system"), approve=False)
        ws.write_files({PROPERTY_FILE: PROPERTY.read_text()}, author="environment",
                       message="A property test")  # fmt: skip
        ws = Workspace(ws.root)
        run = passed(("test_uc01_add_book",))
        run["tests"].append({"name": PROPERTY_TEST, "file": PROPERTY_FILE, "status": "failed",
                             "message": "assert (0.0 >= 0 and 0.0 == 0.5)", "duration": 0.4,
                             "counterexample": "days=1"})  # fmt: skip
        run.update(ok=False, status="failed", failed=1, exit_code=1)
        save_run(ws, run)
        failing = system_run({"test_system_uc02_register_member": "failed"})
        system_tests.save_run(ws, failing)
    if "library-change" not in names:  # step 41: a whole change on its review page
        from tests.test_whole_change import prepared_change

        prepared_change(maintenance_project("library-change"))
    if os.environ.get("SCREENSHOTS") != "1":
        return
    if "book-club" not in names:
        description = "An app for our book club: we pick books, meet once a month, and vote."
        club = Workspace.create("book-club", description=description)
        doc = RequirementsDoc(project="book-club", initial_description=description,
                              requirements=[], open_questions=QUESTIONS)  # fmt: skip
        club.write_requirements(doc, author="environment", message="The analyst's questions")
    if "library-drift" not in names:
        drifted = maintenance_project("library-drift")
        add_method(Workspace(drifted.root))
    # Real runs in Docker for the code and tests screenshots (steps 35 and 38), no model.
    from app.core import code_quality, mutation

    library = Workspace.open("library")
    if code_quality.current(library) is None:
        code_quality.check(library)
    if mutation.last_run(library) is None:
        mutation.run(library)


if __name__ == "__main__":
    main()
    print("seeded:", Workspace.list())
