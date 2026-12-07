"""The one place CodeKB builds Bedrock runtime clients.

- boto3 callers (summarizer, business-context extractor, startup probe,
  embeddings) call :func:`bedrock_runtime_client`.
- Strands callers (chat agent, overview generator) call
  :func:`strands_bedrock_model` with the kwargs from
  :func:`src.core.llm_settings.strands_model_kwargs`, which holds their region
  and ``Config``, plus their guardrail kwargs.

Each caller still chooses its own region, ``Config`` and how long it keeps the
client; this module adds nothing to them. ``test/test_bedrock_client_module.py``
scans the source under ``src``. It fails when it finds, outside this module,
``bedrock-runtime`` or ``bedrock-agent-runtime``, ``BedrockModel(``, or a
``create_client(`` call whose first argument isn't a string literal naming a
non-Bedrock service. It also fails on a Strands ``Agent(`` call that has no
``model=`` or a literal one, since Strands then builds its own client.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config

if TYPE_CHECKING:
    from strands.models.bedrock import BedrockModel


def bedrock_runtime_client(*, region_name: str, config: Config) -> Any:
    """A boto3 ``bedrock-runtime`` client for ``region_name``, built with ``config``.

    Both are required because callers differ: embeddings use the S3 Vectors
    region, and timeouts, retries and pool sizes vary per caller. The client
    comes from ``boto3.client`` on the default session, which is not safe to
    call from several threads at once, so callers that share a client keep
    their own lock around this call.
    """
    return boto3.client("bedrock-runtime", region_name=region_name, config=config)


def strands_bedrock_model(**kwargs: Any) -> BedrockModel:
    """A Strands ``BedrockModel`` built from ``kwargs``, which Strands passes on unchanged."""
    # Imported here so the boto3 callers don't load Strands.
    from strands.models.bedrock import BedrockModel

    return BedrockModel(**kwargs)
