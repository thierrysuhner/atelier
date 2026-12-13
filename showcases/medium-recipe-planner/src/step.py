"""A single ordered preparation step of a recipe."""


class Step:
    """Implements: UC-01, UC-02"""

    def __init__(self, position: int = 0, text: str = ""):
        """Store the 1-based position and the text of the step."""
        self.position = position
        self.text = text
