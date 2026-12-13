"""Small example artefacts for tests."""

from app.core.schemas import DecisionLog, DesignModel, RequirementsDoc


def requirements(count: int = 3, placeholder: bool = False) -> RequirementsDoc:
    reqs = []
    for n in range(1, count + 1):
        rid = f"REQ-NEW-{n}" if placeholder else f"REQ-{n:03d}"
        crit = f"{rid}-AC-NEW-1" if placeholder else f"{rid}-AC1"
        reqs.append(
            {
                "id": rid,
                "title": f"Requirement {n}",
                "type": "functional",
                "priority": "must",
                "description": f"The system does thing {n}.",
                "acceptance_criteria": [
                    {"id": crit, "text": f"Given x, when {n}, then y."},
                ],
            }
        )
    return RequirementsDoc.model_validate(
        {"project": "demo", "initial_description": "A demo app.", "requirements": reqs}
    )


def design() -> DesignModel:
    return DesignModel.model_validate(
        {
            "tech_stack": {"language": "python", "interface": "cli"},
            "actors": [{"id": "A-member", "name": "Member"}],
            "use_cases": [
                {
                    "id": "UC-01",
                    "name": "Borrow book",
                    "actors": ["A-member"],
                    "requirement_ids": ["REQ-001", "REQ-002", "REQ-003"],
                }
            ],
            "classes": [
                {
                    "name": "LoanService",
                    "attributes": [{"name": "repo", "type": "LoanRepository"}],
                    "methods": [
                        {
                            "name": "borrow",
                            "params": [{"name": "book_id", "type": "int"}],
                            "returns": "Loan",
                            # Consistent with requirements(): every criterion reaches a
                            # contract (the design check of step 7 requires it).
                            "contract": {
                                "acceptance_criteria": ["REQ-001-AC1", "REQ-002-AC1", "REQ-003-AC1"]
                            },
                        }
                    ],
                    "relations": [{"type": "association", "target": "LoanRepository"}],
                    "use_case_ids": ["UC-01"],
                    "component": "app",
                },
                {
                    "name": "LoanRepository",
                    "methods": [{"name": "save", "params": [{"name": "loan", "type": "Loan"}]}],
                    "use_case_ids": ["UC-01"],
                    "component": "app",
                },
                {"name": "Loan", "use_case_ids": ["UC-01"], "component": "app"},
            ],
            "components": [{"name": "app"}],
            "deployment_nodes": [{"name": "local", "runs": ["app"]}],
            "scenarios": [
                {
                    "id": "SC-01",
                    "use_case_id": "UC-01",
                    "name": "Successful borrow",
                    "messages": [
                        {"from": "Member", "to": "LoanService", "call": "borrow"},
                        {"from": "LoanService", "to": "LoanRepository", "call": "save"},
                    ],
                }
            ],
        }
    )


def decisions() -> DecisionLog:
    return DecisionLog.model_validate(
        {
            "decisions": [
                {
                    "id": "D-001",
                    "topic": "Separate Loan class",
                    "choice": "Loan is its own class",
                    "alternatives": ["Fields on Book"],
                    "rationale": "A book can be lent many times.",
                    "affected": ["class:Loan"],
                }
            ]
        }
    )
