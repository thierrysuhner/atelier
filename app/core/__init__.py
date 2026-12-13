"""Core of the environment: data formats, workspace, phases, trace graph, LLM layer."""

# The approval checks of the design and the code register themselves with the phase
# rules when imported; importing them here makes sure they're active wherever the
# phase rules are used.
from app.core import deploy_check as _deploy_check  # noqa: E402, F401
from app.core import diagram_check as _diagram_check  # noqa: E402, F401
from app.core import structure_check as _structure_check  # noqa: E402, F401
from app.core import test_results as _test_results  # noqa: E402, F401
