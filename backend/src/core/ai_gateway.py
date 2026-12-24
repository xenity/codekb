"""Startup check for sending Bedrock calls through an AI gateway.

The AWS SDK routes the calls: every ``bedrock-runtime`` client reads the gateway's
URL from ``AWS_ENDPOINT_URL_BEDROCK_RUNTIME`` and its key from
``AWS_BEARER_TOKEN_BEDROCK``. A client that sets its own ``endpoint_url`` or
``signature_version`` skips the gateway or its key. See docs/configuration.md#ai-gateway.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from .logging_utils import ConfigurationError


def validate_ai_gateway_config() -> None:
    """Refuse to start when calling the gateway would expose a secret.

    The errors name the variables, never their values.
    """
    key = os.environ.get("AWS_BEARER_TOKEN_BEDROCK")
    # The AWS SDK falls back to AWS_ENDPOINT_URL.
    url = os.environ.get("AWS_ENDPOINT_URL_BEDROCK_RUNTIME") or os.environ.get("AWS_ENDPOINT_URL")
    if not key or not url:
        return
    if "@" in url or urlsplit(url).scheme != "https":
        raise ConfigurationError(
            "AWS_ENDPOINT_URL_BEDROCK_RUNTIME must be an https:// URL without a user name or "
            "password: requests carry source code and the gateway's key, and errors quote the URL."
        )
    # Every call would fail with an error that quotes the key.
    if "\n" in key or "\r" in key:
        raise ConfigurationError(
            "AWS_BEARER_TOKEN_BEDROCK contains a line break. Store the key without it."
        )
