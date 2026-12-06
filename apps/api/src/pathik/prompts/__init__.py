"""Load versioned prompts stored alongside the application package."""

from pathlib import Path

from pathik.application.llm import Prompt

_PROMPT_DIRECTORY = Path(__file__).parent


def load_prompt(name: str, version: str = "v1") -> Prompt:
    """Load a prompt by name and version."""
    prompt_path = _PROMPT_DIRECTORY / name / f"{version}.md"
    text = prompt_path.read_text(encoding="utf-8")
    return Prompt(name=name, version=version, text=text)


__all__ = ["load_prompt"]
