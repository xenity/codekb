"""Tests for sending Bedrock calls through an AI gateway."""

import boto3
import botocore.httpsession
import pytest

from src.agent.codekb_agent import create_agent
from src.analysis.repo_business_context_extractor import RepoBusinessContextExtractor
from src.core.ai_gateway import validate_ai_gateway_config
from src.core.llm_startup_check import _default_client
from src.core.logging_utils import ConfigurationError
from src.vector.overview_common import OverviewGeneratorBase
from src.vector.s3_vectors_client import S3VectorsClient
from src.vector.topdown_summarizer import TopDownSummarizer

BEDROCK_URL = "AWS_ENDPOINT_URL_BEDROCK_RUNTIME"
ANY_URL = "AWS_ENDPOINT_URL"
KEY = "AWS_BEARER_TOKEN_BEDROCK"
GATEWAY = "https://gateway.example.test:4000/bedrock"


@pytest.fixture
def set_env(monkeypatch):
    def _set(env):
        for name in (BEDROCK_URL, ANY_URL, KEY):
            monkeypatch.setenv(name, env.get(name, ""))

    return _set


@pytest.mark.parametrize(
    "env",
    [
        {BEDROCK_URL: GATEWAY, ANY_URL: "http://localhost:4566", KEY: "gateway-key"},
        {BEDROCK_URL: "http://bedrock.example.test"},  # signed with AWS credentials
        {KEY: "bedrock-api-key"},  # no gateway
    ],
)
def test_usable_setups_start(set_env, env):
    set_env(env)
    validate_ai_gateway_config()


@pytest.mark.parametrize(
    "env,expected",
    [
        ({BEDROCK_URL: "http://localhost:4000", KEY: "secret"}, "https://"),
        ({ANY_URL: "http://localhost:4000", KEY: "secret"}, "https://"),
        ({BEDROCK_URL: "https://user:secret[/secret@localhost", KEY: "secret"}, "password"),
        ({BEDROCK_URL: GATEWAY, KEY: "secret\n"}, "line break"),
        ({BEDROCK_URL: GATEWAY, KEY: "secret\rsecret"}, "line break"),
    ],
)
def test_setups_that_expose_a_secret_stop_startup(set_env, env, expected):
    set_env(env)
    with pytest.raises(ConfigurationError, match=expected) as error:
        validate_ai_gateway_config()
    assert "secret" not in str(error.value)


def _invoke(client):
    client.invoke_model(modelId="model", body=b"{}")


@pytest.mark.parametrize(
    "call",
    [
        lambda: _invoke(_default_client()),
        lambda: _invoke(TopDownSummarizer("/tmp/p", "s", None)._get_bedrock_client()),
        lambda: _invoke(RepoBusinessContextExtractor()._get_bedrock_client()),
        lambda: _invoke(OverviewGeneratorBase(log_prefix="[test]")._create_model().client),
        lambda: _invoke(create_agent(None).model.client),
        lambda: S3VectorsClient(region="us-east-1")._generate_embedding("text"),
    ],
    ids=["startup-check", "summarizer", "business-context", "overview", "chat", "embeddings"],
)
def test_every_bedrock_client_uses_the_gateway(set_env, monkeypatch, call):
    """A client that sets its own endpoint or signing would skip the gateway or its key."""

    class Sent(BaseException):
        """Stops the call before it leaves the test, and isn't retried."""

    def send(_, request):
        raise Sent(request.url, request.headers["Authorization"])

    set_env({BEDROCK_URL: GATEWAY, KEY: "gateway-key"})
    monkeypatch.setattr(boto3, "client", boto3.Session().client)  # not conftest's fake
    monkeypatch.setattr(S3VectorsClient, "_bedrock_client", None)
    monkeypatch.setattr(botocore.httpsession.URLLib3Session, "send", send)
    with pytest.raises(Sent) as sent:
        call()
    url, authorization = sent.value.args
    assert url.startswith(f"{GATEWAY}/model/")
    assert authorization == b"Bearer gateway-key"
