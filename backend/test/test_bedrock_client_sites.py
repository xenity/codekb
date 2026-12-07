"""Each Bedrock client keeps the service, region, Config and lifetime it is built with.

CodeKB builds Bedrock runtime clients in six places: four boto3 clients (the
business-context extractor, the startup probe, the embeddings in
S3VectorsClient and the summarizer) and two Strands ``BedrockModel`` instances
(the chat agent and the overview generator). These tests pin, for each one,
the arguments it is built with, what botocore resolves from them, and how long
the client lives.

They run offline. boto3 clients are recorded by a stand-in for ``boto3.client``
that also builds the real botocore client from the same arguments, and Strands
models are built for real. Building a client sends no request.

The three region settings differ on purpose (Bedrock eu-west-3, S3 Vectors
us-west-2, S3 ap-southeast-2), so a site that reads the wrong one fails.
"""

import copy
import json
import os
import threading
from typing import Any, Callable, Dict, List, Optional
from unittest.mock import MagicMock

import boto3
import pytest
import strands.models.bedrock as strands_bedrock
from botocore.config import Config

import src.agent.codekb_agent as agent_module
import src.core.config as config_module
from src.analysis.repo_business_context_extractor import RepoBusinessContextExtractor
from src.core.bedrock_guardrail import GuardrailTarget, get_guardrail_kwargs
from src.core.config import ConfigurationManager
from src.core.llm_settings import Workload, resolve
from src.core.llm_startup_check import _default_client, probe_llm_settings, validate_llm_settings
from src.vector.overview_common import OverviewGeneratorBase
from src.vector.s3_vectors_client import S3VectorsClient
from src.vector.topdown_summarizer import TopDownSummarizer

BEDROCK_REGION = "eu-west-3"
S3_VECTORS_REGION = "us-west-2"
S3_REGION = "ap-southeast-2"
READ_TIMEOUT = 1234
CONCURRENCY = 25

_CODEKB_ENV = (
    "CODEKB_BEDROCK_REGION",
    "CODEKB_BEDROCK_READ_TIMEOUT",
    "CODEKB_S3_REGION",
    "CODEKB_S3_VECTORS_REGION",
    "CODEKB_SUMMARIZATION_CONCURRENCY",
    "CODEKB_LLM_STARTUP_CHECK",
    "CODEKB_BEDROCK_GUARDRAIL_ENABLED",
    "CODEKB_BEDROCK_GUARDRAIL_ID",
    "CODEKB_BEDROCK_GUARDRAIL_VERSION",
)
# Settings botocore reads from the environment. Cleared, and the profile files
# pointed at an empty file, so the real clients depend only on the code.
_AWS_ENV = (
    "AWS_PROFILE",
    "AWS_DEFAULT_PROFILE",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    "AWS_ENDPOINT_URL",
    "AWS_ENDPOINT_URL_BEDROCK_RUNTIME",
    "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS",
    "AWS_RETRY_MODE",
    "AWS_MAX_ATTEMPTS",
    "AWS_USE_FIPS_ENDPOINT",
    "AWS_USE_DUALSTACK_ENDPOINT",
    "AWS_DEFAULTS_MODE",
)


@pytest.fixture
def load(monkeypatch):
    """Return a function that installs a fresh config built from test env vars."""
    for name in _CODEKB_ENV + _AWS_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", os.devnull)

    def _load(**env: str) -> None:
        values = {
            "CODEKB_BEDROCK_REGION": BEDROCK_REGION,
            "CODEKB_BEDROCK_READ_TIMEOUT": str(READ_TIMEOUT),
            "CODEKB_S3_VECTORS_REGION": S3_VECTORS_REGION,
            "CODEKB_S3_REGION": S3_REGION,
            "CODEKB_SUMMARIZATION_CONCURRENCY": str(CONCURRENCY),
            "CODEKB_BEDROCK_GUARDRAIL_ENABLED": "false",
            "CODEKB_LLM_STARTUP_CHECK": "false",
            **env,
        }
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        mgr = ConfigurationManager()
        mgr.load_configuration()
        monkeypatch.setattr(config_module, "_config_manager", mgr)

    return _load


@pytest.fixture(autouse=True)
def _reset_shared_embedding_client():
    S3VectorsClient._bedrock_client = None
    yield
    S3VectorsClient._bedrock_client = None


class _Body:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload


class BotoClientSpy:
    """Stands in for ``boto3.client`` and records every Bedrock runtime client.

    For each ``bedrock-runtime`` call it keeps the arguments, the Config's
    options as passed (botocore rewrites ``retries`` in place when it builds a
    client), the result of ``probe()`` at that moment (used to check a lock is
    held), and the real botocore client built from the same arguments. The
    caller gets a MagicMock
    whose ``invoke_model`` returns a Titan embedding, so nothing leaves the
    process.
    """

    def __init__(self, probe: Optional[Callable[[], Any]] = None):
        self.calls: List[Dict[str, Any]] = []
        self.probe = probe

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        service = args[0] if args else kwargs.get("service_name")
        client = MagicMock(name=f"client:{service}")
        if service != "bedrock-runtime":
            return client
        payload = json.dumps({"embedding": [0.0] * 1024}).encode("utf-8")
        client.invoke_model.return_value = {"body": _Body(payload)}
        config = kwargs.get("config")
        self.calls.append(
            {
                "args": args[1:],
                "kwargs": {k: v for k, v in kwargs.items() if k != "service_name"},
                "options": copy.deepcopy(_options(config)) if config else None,
                "probe": self.probe() if self.probe else None,
                "real": boto3.session.Session().client(*args, **kwargs),
                "returned": client,
            }
        )
        return client


@pytest.fixture
def spy(monkeypatch) -> BotoClientSpy:
    s = BotoClientSpy()
    monkeypatch.setattr(boto3, "client", s)
    return s


@pytest.fixture
def models(monkeypatch) -> List[Dict[str, Any]]:
    """Record the kwargs of every Strands BedrockModel built, wherever it is built."""
    built: List[Dict[str, Any]] = []
    real_init = strands_bedrock.BedrockModel.__init__

    def recording_init(self, *args: Any, **kwargs: Any) -> None:
        config = kwargs.get("boto_client_config")
        built.append(
            {
                "args": args,
                "kwargs": dict(kwargs),
                "options": copy.deepcopy(_options(config)) if config else None,
                "model": self,
            }
        )
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(strands_bedrock.BedrockModel, "__init__", recording_init)
    return built


def _options(config: Config) -> Dict[str, Any]:
    """Every botocore Config option, so two configs compare option by option."""
    return {name: getattr(config, name) for name in Config.OPTION_DEFAULTS}


def _assert_boto3_call(call: Dict[str, Any], region: str, config: Config) -> None:
    assert call["args"] == ()
    assert set(call["kwargs"]) == {"region_name", "config"}
    assert call["kwargs"]["region_name"] == region
    assert call["options"] == _options(config)
    real = call["real"]
    assert real.meta.service_model.service_name == "bedrock-runtime"
    assert real.meta.region_name == region
    assert real.meta.endpoint_url == f"https://bedrock-runtime.{region}.amazonaws.com"


class _DummyService:
    def get_business_relevance_tier(self, *args: Any, **kwargs: Any) -> None:
        return None


def _summarizer() -> TopDownSummarizer:
    return TopDownSummarizer("/tmp/proj", "space", codekb_service=_DummyService())


def _chat_model(monkeypatch) -> Any:
    monkeypatch.setattr(agent_module, "Agent", lambda **kwargs: kwargs)
    return agent_module.create_agent(["space"])["model"]


def _overview_model() -> Any:
    return OverviewGeneratorBase(log_prefix="[test]")._create_model()


class TestBusinessContextExtractor:
    def test_region_and_config(self, load, spy):
        load()
        RepoBusinessContextExtractor()._get_bedrock_client()

        assert len(spy.calls) == 1
        _assert_boto3_call(spy.calls[0], BEDROCK_REGION, Config(read_timeout=READ_TIMEOUT))
        assert spy.calls[0]["real"].meta.config.read_timeout == READ_TIMEOUT

    def test_one_client_per_instance(self, load, spy):
        load()
        first = RepoBusinessContextExtractor()
        a = first._get_bedrock_client()
        b = first._get_bedrock_client()
        c = RepoBusinessContextExtractor()._get_bedrock_client()

        assert a is b
        assert c is not a
        assert len(spy.calls) == 2


class TestStartupProbe:
    def test_default_client_region_and_config(self, load, spy):
        load()
        _default_client()

        assert len(spy.calls) == 1
        # The probe's own short timeouts, not llm.providers.bedrock.read_timeout.
        _assert_boto3_call(
            spy.calls[0],
            BEDROCK_REGION,
            Config(connect_timeout=5, read_timeout=60, retries={"max_attempts": 1}),
        )

    def test_probe_builds_one_default_client(self, load, spy):
        load(CODEKB_LLM_STARTUP_CHECK="true")
        probe_llm_settings(validate_llm_settings())

        assert len(spy.calls) == 1
        assert spy.calls[0]["kwargs"]["region_name"] == BEDROCK_REGION

    def test_injected_factory_replaces_the_default_client(self, load, spy):
        load(CODEKB_LLM_STARTUP_CHECK="true")
        made: List[Any] = []

        def factory() -> Any:
            client = MagicMock()
            made.append(client)
            return client

        probe_llm_settings(validate_llm_settings(), client_factory=factory)

        assert len(made) == 1
        assert made[0].invoke_model.called
        assert spy.calls == []


class TestEmbeddings:
    def test_uses_the_s3_vectors_region_not_the_bedrock_region(self, load, spy):
        load()
        S3VectorsClient()._generate_embedding("hello")

        assert len(spy.calls) == 1
        _assert_boto3_call(
            spy.calls[0], S3_VECTORS_REGION, Config(max_pool_connections=CONCURRENCY)
        )

    def test_falls_back_to_the_s3_region(self, load, spy):
        load(CODEKB_S3_VECTORS_REGION="")
        S3VectorsClient()._generate_embedding("hello")

        assert spy.calls[0]["kwargs"]["region_name"] == S3_REGION

    def test_explicit_region_wins(self, load, spy):
        load()
        S3VectorsClient(region="ca-central-1")._generate_embedding("hello")

        assert spy.calls[0]["kwargs"]["region_name"] == "ca-central-1"

    def test_pool_is_at_least_ten(self, load, spy):
        load(CODEKB_SUMMARIZATION_CONCURRENCY="3")
        S3VectorsClient()._generate_embedding("hello")

        _assert_boto3_call(spy.calls[0], S3_VECTORS_REGION, Config(max_pool_connections=10))

    def test_one_class_level_client_built_under_the_class_lock(self, load, spy):
        load()
        spy.probe = S3VectorsClient._bedrock_client_lock.locked
        first = S3VectorsClient(region="ca-central-1")
        second = S3VectorsClient()
        first._generate_embedding("a")
        second._generate_embedding("b")
        first._generate_embedding("c")

        # One client for the whole process, built with the first caller's region.
        assert len(spy.calls) == 1
        assert spy.calls[0]["kwargs"]["region_name"] == "ca-central-1"
        assert spy.calls[0]["probe"] is True
        assert S3VectorsClient._bedrock_client is spy.calls[0]["returned"]


class TestSummarizer:
    def test_region_and_config(self, load, spy):
        load()
        s = _summarizer()
        spy.probe = s._lock.locked
        s._get_bedrock_client()

        assert len(spy.calls) == 1
        _assert_boto3_call(
            spy.calls[0],
            BEDROCK_REGION,
            Config(
                read_timeout=READ_TIMEOUT,
                retries={"max_attempts": 2, "mode": "adaptive"},
                max_pool_connections=CONCURRENCY,
            ),
        )
        assert spy.calls[0]["probe"] is True
        assert spy.calls[0]["real"].meta.config.retries == {
            "mode": "adaptive",
            "total_max_attempts": 3,
        }

    def test_pool_is_at_least_ten(self, load, spy):
        load(CODEKB_SUMMARIZATION_CONCURRENCY="3")
        _summarizer()._get_bedrock_client()

        assert spy.calls[0]["options"]["max_pool_connections"] == 10

    def test_one_client_per_instance(self, load, spy):
        load()
        first = _summarizer()
        a = first._get_bedrock_client()
        b = first._get_bedrock_client()
        c = _summarizer()._get_bedrock_client()

        assert a is b
        assert c is not a
        assert len(spy.calls) == 2


def _assert_strands_model(built: Dict[str, Any], workload: Workload) -> None:
    settings = resolve(workload)
    kwargs = built["kwargs"]
    assert built["args"] == ()
    assert set(kwargs) == {"model_id", "region_name", "max_tokens", "boto_client_config"}
    assert kwargs["model_id"] == settings.model_id
    assert kwargs["max_tokens"] == settings.max_tokens
    assert kwargs["region_name"] == BEDROCK_REGION
    assert built["options"] == _options(Config(read_timeout=READ_TIMEOUT))
    client = built["model"].client
    assert client.meta.region_name == BEDROCK_REGION
    assert client.meta.endpoint_url == f"https://bedrock-runtime.{BEDROCK_REGION}.amazonaws.com"
    assert client.meta.config.read_timeout == READ_TIMEOUT


class TestStrandsModels:
    def test_chat_agent_model(self, load, models, monkeypatch):
        load()
        model = _chat_model(monkeypatch)

        assert len(models) == 1
        assert models[0]["model"] is model
        _assert_strands_model(models[0], Workload.CHAT)

    def test_overview_model(self, load, models):
        load()
        model = _overview_model()

        assert len(models) == 1
        assert models[0]["model"] is model
        _assert_strands_model(models[0], Workload.OVERVIEW)

    def test_a_new_model_and_client_per_call(self, load, models, monkeypatch):
        load()
        chat = [_chat_model(monkeypatch), _chat_model(monkeypatch)]
        generator = OverviewGeneratorBase(log_prefix="[test]")
        overview = [generator._create_model(), generator._create_model()]

        assert len(models) == 4
        assert chat[0] is not chat[1] and chat[0].client is not chat[1].client
        assert overview[0] is not overview[1] and overview[0].client is not overview[1].client

    def test_guardrail_kwargs_reach_both_models(self, load, models, monkeypatch):
        load(
            CODEKB_BEDROCK_GUARDRAIL_ENABLED="true",
            CODEKB_BEDROCK_GUARDRAIL_ID="gr-test",
            CODEKB_BEDROCK_GUARDRAIL_VERSION="7",
        )
        _chat_model(monkeypatch)
        _overview_model()

        expected = get_guardrail_kwargs(GuardrailTarget.STRANDS_BEDROCK_MODEL)
        assert expected == {"guardrail_id": "gr-test", "guardrail_version": "7"}
        for built in models:
            assert {k: built["kwargs"][k] for k in expected} == expected


def _real_client(site: str, spy: BotoClientSpy, monkeypatch) -> Any:
    """The real botocore client the named site ends up with."""
    if site == "chat":
        return _chat_model(monkeypatch).client
    if site == "overview":
        return _overview_model().client
    if site == "extractor":
        RepoBusinessContextExtractor()._get_bedrock_client()
    elif site == "probe":
        _default_client()
    elif site == "embeddings":
        S3VectorsClient()._generate_embedding("hello")
    elif site == "summarizer":
        _summarizer()._get_bedrock_client()
    assert len(spy.calls) == 1
    return spy.calls[0]["real"]


# Retries each site ends up with when AWS_RETRY_MODE=standard and
# AWS_MAX_ATTEMPTS=7 are set: the summarizer and the probe set their own
# attempts, the others take both values from the environment.
_RETRIES_FROM_ENV = {
    "extractor": {"mode": "standard", "total_max_attempts": 7},
    "probe": {"mode": "standard", "total_max_attempts": 2},
    "embeddings": {"mode": "standard", "total_max_attempts": 7},
    "summarizer": {"mode": "adaptive", "total_max_attempts": 3},
    "chat": {"mode": "standard", "total_max_attempts": 7},
    "overview": {"mode": "standard", "total_max_attempts": 7},
}


@pytest.mark.parametrize("site", sorted(_RETRIES_FROM_ENV))
def test_botocore_environment_still_applies(site, load, spy, monkeypatch):
    """The endpoint and retry settings botocore reads from the environment reach every site."""
    load()
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", "http://gateway.test:4000")
    monkeypatch.setenv("AWS_RETRY_MODE", "standard")
    monkeypatch.setenv("AWS_MAX_ATTEMPTS", "7")

    client = _real_client(site, spy, monkeypatch)

    assert client.meta.endpoint_url == "http://gateway.test:4000"
    assert client.meta.config.retries == _RETRIES_FROM_ENV[site]


def test_concurrent_first_use_builds_one_embedding_client(load, spy):
    """40 threads embedding at once still share one client, in the S3 Vectors region."""
    load()
    vectors = S3VectorsClient()
    errors: List[BaseException] = []

    def worker() -> None:
        try:
            vectors._generate_embedding("hello")
        except BaseException as e:  # pragma: no cover - only on a real race
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert len(spy.calls) == 1
    assert spy.calls[0]["kwargs"]["region_name"] == S3_VECTORS_REGION
