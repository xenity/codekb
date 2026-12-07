"""Bedrock clients are built only in src/core/bedrock_client.py.

A source scan of ``src``, so a new call site that builds its own client fails
here instead of silently missing whatever that module adds later. Outside that
module it fails on:

- the text ``bedrock-runtime`` or ``bedrock-agent-runtime``;
- the text ``BedrockModel(``;
- a ``create_client(`` call whose first argument isn't a string literal naming
  a non-Bedrock service.

In every file it also fails on a Strands ``Agent(`` call with no ``model=`` or a
literal one (a model id string or ``None``), because Strands then builds its
own ``BedrockModel``.

It reads text, not imports, so it misses an aliased ``BedrockModel`` import, and
it can fail on code that builds no client, such as a comment naming
``bedrock-runtime``, ``create_client(service_name="logs")`` or an ``Agent``
that gets its model through ``**kwargs``.
"""

import ast
import re
from pathlib import Path
from typing import List

SRC = Path(__file__).resolve().parents[1] / "src"
SHARED_MODULE = SRC / "core" / "bedrock_client.py"

_PATTERNS = (re.compile(r"bedrock-(agent-)?runtime"), re.compile(r"\bBedrockModel\("))
_CREATE_CLIENT = re.compile(r"\bcreate_client\(")
# create_client is allowed for other AWS services named by a string literal
# (observability builds its CloudWatch Logs client this way).
_OTHER_SERVICE = re.compile(r"""\s*["'](?!bedrock)[a-z0-9-]+["']""")


def _hits(text: str) -> List[str]:
    hits = [m.group(0) for pattern in _PATTERNS for m in pattern.finditer(text)]
    for m in _CREATE_CLIENT.finditer(text):
        if not _OTHER_SERVICE.match(text, m.end()):
            hits.append(text[m.start() : m.end() + 30])
    return hits


def _agents_without_model(text: str) -> List[int]:
    """Lines of ``Agent(...)`` calls whose ``model=`` is missing or a literal."""
    lines = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name == "Agent":
                model = next((k.value for k in node.keywords if k.arg == "model"), None)
                if model is None or isinstance(model, ast.Constant):
                    lines.append(node.lineno)
    return lines


def _sources() -> List[Path]:
    sources = sorted(SRC.rglob("*.py"))
    assert len(sources) > 100
    return sources


def test_no_bedrock_client_outside_the_shared_module():
    found = {}
    for path in _sources():
        if path == SHARED_MODULE:
            continue
        hits = _hits(path.read_text(encoding="utf-8"))
        if hits:
            found[str(path.relative_to(SRC))] = hits

    assert found == {}, (
        "Build Bedrock clients with src/core/bedrock_client.py "
        f"(bedrock_runtime_client or strands_bedrock_model), not here: {found}"
    )


def test_every_strands_agent_gets_a_model():
    found = {}
    for path in _sources():
        lines = _agents_without_model(path.read_text(encoding="utf-8"))
        if lines:
            found[str(path.relative_to(SRC))] = lines

    assert found == {}, (
        "Pass Agent(model=...) a model built by strands_bedrock_model in "
        f"src/core/bedrock_client.py; without one Strands builds its own: {found}"
    )


def test_the_scan_finds_each_pattern():
    assert _hits(SHARED_MODULE.read_text(encoding="utf-8"))
    assert _hits('boto3.client("bedrock-runtime", region_name=r)')
    assert _hits('boto3.client("bedrock-agent-runtime", region_name=r)')
    assert _hits("model = BedrockModel(**kwargs)")
    assert _hits('session.create_client("bedrock-runtime")')
    assert _hits("session.create_client(service_name)")
    assert _hits("session.create_client('bedrock')")
    assert not _hits('session.create_client("logs", region_name=region)')


def test_the_agent_check_finds_each_form():
    assert _agents_without_model('Agent(system_prompt="x")') == [1]
    assert _agents_without_model('Agent(model="us.anthropic.x")') == [1]
    assert _agents_without_model("Agent(model=None, tools=[])") == [1]
    assert _agents_without_model("strands.Agent(tools=[])") == [1]
    assert _agents_without_model("Agent(model=model, tools=[])") == []
    assert _agents_without_model("Agent(model=self._create_model())") == []
