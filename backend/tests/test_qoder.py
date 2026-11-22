"""Stubbed queries only; installed SDK shape checks do not prove live model access."""

import asyncio
import json
import logging
import sys
import traceback
from dataclasses import asdict, dataclass
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace

import pytest

from app.adapters.qoder import QoderSDKAdapter
from app.config import Settings
from app.errors import AppError
from app.evidence import ModelAnalysisOutput, model_source
from app.schemas import AnalysisOutput

TEST_SECRET = "TEST_ONLY_SECRET_MUST_NOT_LEAK"
TEST_STDERR = "TEST_ONLY_STDERR_MUST_NOT_LEAK"
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


@pytest.fixture(autouse=True)
def sdk_stub(monkeypatch):
    """Mirror only the public SDK surface used here, without importing the SDK."""

    class StubSDKError(Exception):
        pass

    class StubAuthNotConfiguredError(StubSDKError):
        code = "auth_not_configured"

        def __init__(self):
            super().__init__(TEST_SECRET)

    class StubProcessError(StubSDKError):
        def __init__(self, message, exit_code=None, stderr=None):
            self.exit_code = exit_code
            self.stderr = stderr
            super().__init__(f"{message} (exit code: {exit_code})\n{stderr}")

    @dataclass(slots=True)
    class StubResultMessage:
        # SDK 1.0.17 has errors but no error_code. Never infer auth from errors text.
        subtype: str
        duration_ms: int
        duration_api_ms: int
        is_error: bool
        num_turns: int
        session_id: str
        result: str | None = None
        errors: list[str] | None = None
        usage: dict | None = None
        total_credits: float | None = None

    def forbidden_query(**kwargs):
        pytest.fail("A test must explicitly install its own query stub")

    sdk = ModuleType("qoder_agent_sdk")
    sdk.AuthNotConfiguredError = StubAuthNotConfiguredError
    sdk.ProcessError = StubProcessError
    sdk.QoderAgentOptions = SimpleNamespace
    sdk.ResultMessage = StubResultMessage
    sdk.access_token = lambda token: {"test_only_access_token": token}
    sdk.query = forbidden_query
    monkeypatch.setitem(sys.modules, "qoder_agent_sdk", sdk)
    return sdk


def settings(**kwargs):
    values = {
        "_env_file": None,
        "database_url": "postgresql+psycopg://unused:unused@127.0.0.1/futurelens_test_unused",
        "llm_provider": "qoder-sdk",
        "llm_model": "explicitly-approved-model",
        "qoder_access_token": "test-only-not-a-real-pat",
        "llm_base_url": "",
        "llm_api_key": "",
    }
    values.update(kwargs)
    return Settings(**values)


def result_message(sdk, result, **kwargs):
    values = {
        "subtype": "success",
        "duration_ms": 1,
        "duration_api_ms": 1,
        "is_error": False,
        "num_turns": 1,
        "session_id": "test-only",
        "result": result,
    }
    values.update(kwargs)
    return sdk.ResultMessage(**values)


def assert_safe_error(error, code, status):
    assert error.code == code
    assert error.status_code == status
    diagnostic = error.message + str(error) + "".join(traceback.format_exception(error))
    assert TEST_SECRET not in diagnostic
    assert TEST_STDERR not in diagnostic


def assert_safe_telemetry(adapter):
    metadata = json.dumps(asdict(adapter.telemetry), allow_nan=False)
    assert TEST_SECRET not in metadata
    assert TEST_STDERR not in metadata


def wrapped_error(cause):
    error = RuntimeError(TEST_SECRET)
    error.__cause__ = cause
    return error


@pytest.mark.parametrize("missing", ["qoder_access_token", "llm_model"])
def test_qoder_requires_explicit_credentials(monkeypatch, sdk_stub, article_data, missing):
    def forbidden_auth(token):
        pytest.fail("Missing credentials must be rejected before SDK auth or query")

    monkeypatch.setattr(sdk_stub, "access_token", forbidden_auth)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings(**{missing: ""})).analyze(article_data)
    assert_safe_error(error.value, "LLM_NOT_CONFIGURED", 503)


@pytest.mark.parametrize("payload", ['{"fake": true}', "not JSON"])
def test_qoder_context_only_options_and_schema_validation(monkeypatch, sdk_stub, article_data, payload):
    seen = {}
    article_data["title"] = "untrusted news"
    isolated_names = (
        "DATABASE_URL",
        "LLM_API_KEY",
        "QODER_ACCESS_TOKEN",
        "QODER_PERSONAL_ACCESS_TOKEN",
        "DEMO_ACCESS_PASSWORD",
        "DEMO_ACCESS_USERNAME",
        "POSTGRES_PASSWORD",
    )
    for name in isolated_names:
        monkeypatch.setenv(name, TEST_SECRET)

    async def fake_query(*, prompt, options):
        seen["options"] = options
        seen["workspace"] = options.cwd
        assert Path(options.cwd).is_dir()
        assert json.loads(prompt) == model_source(article_data)
        yield result_message(sdk_stub, payload)

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert_safe_error(error.value, "LLM_INVALID_OUTPUT", 502)
    assert adapter.telemetry.stage == "output_validation"
    assert adapter.telemetry.usage == {"credits": None}
    assert adapter.telemetry.diagnostic["exceptions"] == [{"type": "AppError"}]
    assert adapter.telemetry.diagnostic["validation"] == {
        "field_path": "$.summary" if payload == '{"fake": true}' else "$",
        "failure_type": "invalid_model_schema",
        "evidence_id": None,
        "source_id": article_data["source_id"],
        "news_item_id": article_data["news_item_id"],
        "rule": "model_evidence_schema",
    }
    assert_safe_telemetry(adapter)
    options = seen["options"]
    assert options.tools == options.skills == options.setting_sources == options.plugins == []
    assert options.mcp_servers == {} and options.strict_mcp_config
    assert options.permission_mode == "dontAsk" and options.max_turns == 1
    assert options.env == dict.fromkeys(isolated_names)
    assert options.debug_stderr is None
    assert options.stderr(TEST_STDERR) is None
    assert callable(options.on_auth_expired)
    assert options.auth == {"test_only_access_token": "test-only-not-a-real-pat"}
    assert options.model == "explicitly-approved-model"
    assert (
        json.loads(options.system_prompt.split("\nJSON schema:\n", 1)[1])
        == ModelAnalysisOutput.model_json_schema()
    )
    assert not Path(seen["workspace"]).exists()


@pytest.mark.parametrize("at_size_limit", [False, True])
def test_qoder_valid_result(monkeypatch, sdk_stub, article_data, analysis_output, model_response, at_size_limit):
    payload = model_response(article_data, analysis_output)
    if at_size_limit:
        payload += " " * (256_000 - len(payload.encode()))
        assert len(payload.encode()) == 256_000

    async def fake_query(**kwargs):
        yield result_message(sdk_stub, payload)

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    output = adapter.analyze(article_data)
    assert isinstance(output, AnalysisOutput)
    assert output == analysis_output
    assert adapter.telemetry.stage == "complete"
    assert adapter.telemetry.usage == {"credits": None}
    assert adapter.telemetry.diagnostic == {
        "result_seen": True,
        "stream_exhausted": True,
        "message_count": 1,
        "result_status": "success",
        "result_is_error": False,
        "result_subtype": "success",
        "duration_ms": 1,
        "duration_api_ms": 1,
        "num_turns": 1,
    }


@pytest.mark.parametrize(
    "result, overrides",
    [
        (None, {}),
        ("", {}),
        ("{}", {"is_error": True}),
        ("{}", {"subtype": "error_during_execution"}),
        (None, {"is_error": True, "errors": ["auth_not_configured authentication failed exit_code=41"]}),
    ],
)
def test_qoder_incomplete_is_not_auth_failure(monkeypatch, sdk_stub, article_data, result, overrides):
    async def fake_query(**kwargs):
        yield result_message(sdk_stub, result, **overrides)

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings()).analyze(article_data)
    assert_safe_error(error.value, "LLM_INCOMPLETE", 502)


def test_qoder_no_final_result(monkeypatch, sdk_stub, article_data):
    async def fake_query(**kwargs):
        yield object()

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings()).analyze(article_data)
    assert_safe_error(error.value, "LLM_INCOMPLETE", 502)


@pytest.mark.parametrize("stage", ["auth", "options", "query"])
def test_qoder_sdk_auth_not_configured(monkeypatch, sdk_stub, article_data, stage):
    def fail(*args, **kwargs):
        raise sdk_stub.AuthNotConfiguredError()

    async def fake_query(**kwargs):
        fail()
        yield  # Make this a test-only async iterator.

    target = {"auth": "access_token", "options": "QoderAgentOptions", "query": "query"}[stage]
    monkeypatch.setattr(sdk_stub, target, fake_query if stage == "query" else fail)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings()).analyze(article_data)
    assert_safe_error(error.value, "LLM_NOT_CONFIGURED", 503)


@pytest.mark.parametrize(
    "exit_code, code, safe_exit",
    [
        (41, "LLM_AUTH_FAILED", None),
        (1, "LLM_SDK_ERROR", "1"),
        (0, "LLM_SDK_ERROR", "0"),
        (-9, "LLM_SDK_ERROR", "-9"),
        (None, "LLM_SDK_ERROR", "unknown"),
        (TEST_SECRET, "LLM_SDK_ERROR", "unknown"),
        ("41", "LLM_SDK_ERROR", "unknown"),
        (True, "LLM_SDK_ERROR", "unknown"),
        (41.0, "LLM_SDK_ERROR", "unknown"),
    ],
)
def test_qoder_process_errors_are_structured_and_redacted(monkeypatch, sdk_stub, article_data, exit_code, code, safe_exit):
    calls = []

    async def fake_query(*, prompt, options):
        calls.append(options)
        raise sdk_stub.ProcessError(TEST_SECRET, exit_code=exit_code, stderr=TEST_STDERR)
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings()).analyze(article_data)
    assert_safe_error(error.value, code, 502)
    if safe_exit is not None:
        assert error.value.message == f"Qoder SDK 进程失败（exit code: {safe_exit}），未保存分析。"
    assert len(calls) == 1
    assert not Path(calls[0].cwd).exists()


def test_qoder_unknown_sdk_error_is_redacted_not_guessed(monkeypatch, sdk_stub, article_data):
    async def fake_query(**kwargs):
        exc = RuntimeError(f"authentication failed exit_code=41 {TEST_SECRET} {TEST_STDERR}")
        exc.code = "auth_not_configured"
        exc.exit_code = 41
        raise exc
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings()).analyze(article_data)
    assert_safe_error(error.value, "LLM_SDK_ERROR", 502)


@pytest.mark.parametrize("outcome", ["incomplete", "no-result", "success", "process-error", "sdk-error"])
def test_qoder_auth_expired_callback(monkeypatch, sdk_stub, article_data, analysis_output, model_response, outcome):
    calls = []

    async def fake_query(*, prompt, options):
        calls.append(options)
        assert options.on_auth_expired() is None
        assert options.on_auth_expired() is None
        if outcome == "process-error":
            raise sdk_stub.ProcessError(TEST_SECRET, exit_code=1, stderr=TEST_STDERR)
        if outcome == "sdk-error":
            raise RuntimeError(TEST_SECRET)
        if outcome == "no-result":
            return
        payload = model_response(article_data, analysis_output) if outcome == "success" else None
        yield result_message(sdk_stub, payload)

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings()).analyze(article_data)
    assert_safe_error(error.value, "LLM_AUTH_FAILED", 502)
    assert len(calls) == 1  # No automatic retry or credential/model fallback.
    assert calls[0].auth == {"test_only_access_token": "test-only-not-a-real-pat"}
    assert calls[0].model == "explicitly-approved-model"
    assert not Path(calls[0].cwd).exists()


def test_qoder_auth_callback_flag_is_request_local(monkeypatch, sdk_stub, article_data, analysis_output, model_response):
    calls = 0

    async def fake_query(*, prompt, options):
        nonlocal calls
        calls += 1
        if calls == 1:
            options.on_auth_expired()
        yield result_message(sdk_stub, model_response(article_data, analysis_output))

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert_safe_error(error.value, "LLM_AUTH_FAILED", 502)
    assert calls == 1
    assert adapter.analyze(article_data) == analysis_output
    assert calls == 2


def test_qoder_missing_sdk(monkeypatch, article_data):
    monkeypatch.setitem(sys.modules, "qoder_agent_sdk", None)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings()).analyze(article_data)
    assert_safe_error(error.value, "LLM_SDK_MISSING", 503)


def test_qoder_response_too_large(monkeypatch, sdk_stub, article_data):
    payload = "测" * 85_334
    assert len(payload) < 256_000 < len(payload.encode())

    async def fake_query(**kwargs):
        yield result_message(sdk_stub, payload)

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings()).analyze(article_data)
    assert_safe_error(error.value, "LLM_RESPONSE_TOO_LARGE", 502)


def test_qoder_timeout(monkeypatch, sdk_stub, article_data):
    seen = {}

    async def fake_query(*, prompt, options):
        seen["workspace"] = options.cwd
        try:
            await asyncio.Event().wait()
            yield result_message(sdk_stub, None)
        finally:
            seen["cancelled"] = True

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    with pytest.raises(AppError) as error:
        QoderSDKAdapter(settings(llm_timeout_seconds=1)).analyze(article_data)
    assert_safe_error(error.value, "LLM_TIMEOUT", 504)
    assert seen["cancelled"]
    assert not Path(seen["workspace"]).exists()


def test_installed_sdk_public_types_with_stubbed_query(monkeypatch, article_data, analysis_output, model_response):
    monkeypatch.delitem(sys.modules, "qoder_agent_sdk")
    sdk = pytest.importorskip("qoder_agent_sdk")
    seen = {}

    async def fake_query(*, prompt, options):
        seen["options"] = options
        yield sdk.ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="test-only",
            result=model_response(article_data, analysis_output),
        )

    monkeypatch.setattr(sdk, "query", fake_query)
    assert QoderSDKAdapter(settings()).analyze(article_data) == analysis_output
    assert isinstance(seen["options"], sdk.QoderAgentOptions)
    assert callable(seen["options"].on_auth_expired)
    assert not Path(seen["options"].cwd).exists()


@pytest.mark.parametrize(
    "outcome, expected_error",
    [
        ("success", None),
        ("invalid-json", "LLM_INVALID_OUTPUT"),
        ("incomplete", "LLM_INCOMPLETE"),
        ("too-large", "LLM_RESPONSE_TOO_LARGE"),
        ("auth-expired", "LLM_AUTH_FAILED"),
        ("trailing-error", "LLM_SDK_ERROR"),
    ],
)
def test_installed_sdk_stream_exhausts_before_workspace_cleanup(
    monkeypatch, article_data, analysis_output, model_response, outcome, expected_error
):
    monkeypatch.delitem(sys.modules, "qoder_agent_sdk")
    sdk = pytest.importorskip("qoder_agent_sdk")
    internal = import_module("qoder_agent_sdk._internal.client")
    query_module = import_module("qoder_agent_sdk.query")
    seen = {"closed": False, "same_task": False}

    class CheckedWorkspace:
        def __init__(self, **kwargs):
            self.workspace = TemporaryDirectory(**kwargs)

        def __enter__(self):
            return self.workspace.__enter__()

        def __exit__(self, *exc_info):
            seen["closed_before_workspace_exit"] = seen["closed"]
            seen["same_task_before_workspace_exit"] = seen["same_task"]
            return self.workspace.__exit__(*exc_info)

    async def fake_process_query(*, prompt, options, transport=None):
        task = asyncio.current_task()
        payload = model_response(article_data, analysis_output)
        if outcome == "invalid-json":
            payload = "not JSON"
        elif outcome == "incomplete":
            payload = None
        elif outcome == "too-large":
            payload = "x" * 256_001
        try:
            if outcome == "auth-expired":
                options.on_auth_expired()
            yield result_message(sdk, payload)
            if outcome == "trailing-error":
                raise RuntimeError(TEST_SECRET)
        finally:
            seen["closed"] = True
            seen["same_task"] = asyncio.current_task() is task

    def forbidden_transport(*args, **kwargs):
        pytest.fail("Offline lifecycle tests must never launch the SDK CLI")

    monkeypatch.setattr(internal, "SubprocessCLITransport", forbidden_transport)
    monkeypatch.setattr(internal, "InternalClient", forbidden_transport)
    # Exercise the installed query wrapper, but never initialize an SDK client.
    monkeypatch.setattr(
        query_module, "InternalClient", lambda: SimpleNamespace(process_query=fake_process_query)
    )
    monkeypatch.setattr("app.adapters.qoder.TemporaryDirectory", CheckedWorkspace)
    adapter = QoderSDKAdapter(settings())
    if expected_error:
        with pytest.raises(AppError) as error:
            adapter.analyze(article_data)
        assert_safe_error(error.value, expected_error, 502)
    else:
        assert adapter.analyze(article_data) == analysis_output
    assert seen["closed_before_workspace_exit"]
    assert seen["same_task_before_workspace_exit"]


@pytest.mark.parametrize(
    "field, value",
    [
        ("result", 1),
        ("result", True),
        ("result", {"raw": TEST_SECRET}),
        ("result", []),
        ("result", b"{}"),
        ("is_error", 0),
        ("is_error", 1),
        ("is_error", None),
        ("is_error", "false"),
        ("subtype", None),
        ("subtype", True),
        ("subtype", 1),
        ("subtype", []),
    ],
)
def test_qoder_result_field_type_errors_are_protocol_errors(
    monkeypatch, sdk_stub, article_data, analysis_output, model_response, field, value
):
    message = result_message(sdk_stub, model_response(article_data, analysis_output))
    setattr(message, field, value)

    async def fake_query(**kwargs):
        yield message

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert_safe_error(error.value, "LLM_PROTOCOL_ERROR", 502)
    assert adapter.telemetry.stage == "sdk_result"
    assert adapter.telemetry.usage == {"credits": None}
    assert adapter.telemetry.diagnostic == {
        "result_seen": True, "stream_exhausted": True, "message_count": 1,
        "result_is_error": message.is_error if type(message.is_error) is bool else None,
        "result_subtype": message.subtype if isinstance(message.subtype, str) else None,
        "duration_ms": 1, "duration_api_ms": 1, "num_turns": 1,
    }
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize(
    "target, stage",
    [
        ("workspace", "workspace"),
        ("access_token", "sdk_options"),
        ("QoderAgentOptions", "sdk_options"),
        ("query", "sdk_stream"),
    ],
)
def test_qoder_preflight_and_sdk_value_errors_are_not_invalid_output(
    monkeypatch, sdk_stub, article_data, target, stage
):
    def fail(*args, **kwargs):
        raise ValueError(f"{TEST_SECRET} {TEST_STDERR}")

    async def fake_query(**kwargs):
        fail()
        yield

    if target == "workspace":
        monkeypatch.setattr("app.adapters.qoder.TemporaryDirectory", fail)
    else:
        monkeypatch.setattr(sdk_stub, target, fake_query if target == "query" else fail)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert_safe_error(error.value, "LLM_SDK_ERROR", 502)
    assert adapter.telemetry.stage == stage
    assert adapter.telemetry.usage == {"credits": None}
    assert adapter.telemetry.diagnostic["exceptions"] == [{"type": "ValueError"}]
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize(
    "failure, code, status",
    [
        pytest.param(TimeoutError(TEST_SECRET), "LLM_TIMEOUT", 504, id="direct-timeout"),
        pytest.param(wrapped_error(TimeoutError(TEST_SECRET)), "LLM_TIMEOUT", 504, id="explicit-cause"),
        pytest.param(
            wrapped_error(wrapped_error(TimeoutError(TEST_SECRET))),
            "LLM_TIMEOUT", 504, id="nested-explicit-cause",
        ),
        pytest.param(
            ExceptionGroup(TEST_SECRET, [TimeoutError(TEST_STDERR), wrapped_error(TimeoutError(TEST_SECRET))]),
            "LLM_TIMEOUT", 504, id="all-timeout-group",
        ),
        pytest.param(
            wrapped_error(ExceptionGroup(TEST_SECRET, [
                TimeoutError(TEST_STDERR), ExceptionGroup(TEST_SECRET, [TimeoutError(TEST_SECRET)]),
            ])),
            "LLM_TIMEOUT", 504, id="wrapped-nested-all-timeout-group",
        ),
        pytest.param(
            ExceptionGroup(TEST_SECRET, [TimeoutError(TEST_STDERR), ValueError(TEST_SECRET)]),
            "LLM_SDK_ERROR", 502, id="mixed-group",
        ),
        pytest.param(
            wrapped_error(ExceptionGroup(TEST_SECRET, [
                TimeoutError(TEST_STDERR), ExceptionGroup(TEST_SECRET, [RuntimeError(TEST_SECRET)]),
            ])),
            "LLM_SDK_ERROR", 502, id="wrapped-nested-mixed-group",
        ),
    ],
)
def test_qoder_timeout_classification_uses_exception_structure(
    monkeypatch, sdk_stub, article_data, failure, code, status
):
    async def fake_query(**kwargs):
        raise failure
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert_safe_error(error.value, code, status)
    assert adapter.telemetry.stage == "sdk_stream"
    assert adapter.telemetry.usage == {"credits": None}
    entries = adapter.telemetry.diagnostic["exceptions"]
    assert entries[0] == {"type": type(failure).__name__}
    assert {entry["type"] for entry in entries} <= {
        "RuntimeError", "ValueError", "TimeoutError", "ExceptionGroup",
    }
    assert all(set(entry) == {"type"} for entry in entries)
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize("implicit_timeout", [False, True])
def test_qoder_control_error_text_and_implicit_context_are_not_classifiers(
    monkeypatch, sdk_stub, article_data, implicit_timeout
):
    async def fake_query(**kwargs):
        failure = RuntimeError(
            f"TimeoutError auth_not_configured authentication failed exit_code=41 {TEST_SECRET}"
        )
        if implicit_timeout:
            try:
                raise TimeoutError(TEST_STDERR)
            except TimeoutError:
                raise failure
        raise failure
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert_safe_error(error.value, "LLM_SDK_ERROR", 502)
    assert adapter.telemetry.diagnostic["exceptions"] == [{"type": "RuntimeError"}]
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize(
    "name, code, diagnostic_type",
    [
        ("CLIJSONDecodeError", "LLM_PROTOCOL_ERROR", "CLIJSONDecodeError"),
        ("MessageParseError", "LLM_PROTOCOL_ERROR", "MessageParseError"),
        ("ControlProtocolError", "LLM_SDK_ERROR", "ControlProtocolError"),
        (TEST_SECRET, "LLM_SDK_ERROR", "OtherError"),
    ],
)
def test_qoder_sdk_error_names_are_allowlisted(monkeypatch, sdk_stub, article_data, name, code, diagnostic_type):
    async def fake_query(**kwargs):
        raise type(name, (Exception,), {})(f"timeout authentication failed exit_code=41 {TEST_STDERR}")
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert_safe_error(error.value, code, 502)
    assert adapter.telemetry.diagnostic["exceptions"] == [{"type": diagnostic_type}]
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize("auth_expired", [False, True])
def test_qoder_base_exception_cancellation_is_not_swallowed(
    monkeypatch, sdk_stub, article_data, grouped, auth_expired
):
    cancellation = asyncio.CancelledError(TEST_SECRET)
    failure = BaseExceptionGroup(TEST_SECRET, [cancellation, TimeoutError(TEST_STDERR)]) if grouped else cancellation

    async def fake_query(*, prompt, options):
        if auth_expired:
            options.on_auth_expired()
        raise failure
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(type(failure)) as error:
        adapter.analyze(article_data)
    assert error.value is failure
    assert "exceptions" not in adapter.telemetry.diagnostic
    assert adapter.telemetry.usage == {"credits": None}
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize(
    "value, expected_credits, expected_tokens",
    [
        pytest.param(None, None, None, id="missing"),
        pytest.param(float("nan"), None, None, id="nan"),
        pytest.param(float("inf"), None, None, id="infinity"),
        pytest.param(float("-inf"), None, None, id="negative-infinity"),
        pytest.param(True, None, None, id="true"),
        pytest.param(False, None, None, id="false"),
        pytest.param(-1, None, None, id="negative-integer"),
        pytest.param(-0.5, None, None, id="negative-fraction"),
        pytest.param("12", None, None, id="numeric-string"),
        pytest.param(TEST_SECRET, None, None, id="raw-string"),
        pytest.param({"raw": TEST_SECRET}, None, None, id="object"),
        pytest.param(10**15 + 1, None, None, id="over-limit"),
        pytest.param(10**1000, None, None, id="oversized-integer"),
        pytest.param(1.0, 1.0, None, id="float-not-token-count"),
        pytest.param(1.25, 1.25, None, id="fractional-credits"),
        pytest.param(0, 0, 0, id="zero"),
        pytest.param(12, 12, 12, id="integer"),
        pytest.param(10**15, 10**15, 10**15, id="limit"),
    ],
)
def test_qoder_terminal_usage_only_keeps_safe_allowlisted_numbers(
    monkeypatch, sdk_stub, article_data, analysis_output, model_response, value, expected_credits, expected_tokens
):
    article_data["title"] = TEST_SECRET
    usage = dict.fromkeys(TOKEN_FIELDS, value)
    usage.update(raw=TEST_SECRET, cost=99, provider_tokens=999, details={"raw": TEST_STDERR})

    async def fake_query(**kwargs):
        yield result_message(
            sdk_stub, model_response(article_data, analysis_output), usage=usage, total_credits=value,
            session_id=TEST_SECRET, errors=[TEST_STDERR],
        )

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    assert adapter.analyze(article_data) == analysis_output
    expected = {"credits": expected_credits}
    if expected_credits is not None:
        expected["credits_source"] = "sdk_result"
    if expected_tokens is not None:
        expected.update(dict.fromkeys(TOKEN_FIELDS, expected_tokens))
    assert adapter.telemetry.usage == expected
    assert adapter.telemetry.stage == "complete"
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize(
    "total_credits, fallback, expected",
    [
        (None, 2.5, 2.5),
        (float("nan"), 2, 2),
        (True, 2, 2),
        (-1, 2, 2),
        ("2", 3, 3),
        (None, 0, 0),
        (None, float("nan"), None),
        (None, True, None),
        (None, -1, None),
        (None, "3", None),
        (0, 99, 0),
        (1.5, 99, 1.5),
    ],
)
def test_qoder_usage_credits_fallback_requires_safe_number(
    monkeypatch, sdk_stub, article_data, analysis_output, model_response, total_credits, fallback, expected
):
    async def fake_query(**kwargs):
        yield result_message(
            sdk_stub, model_response(article_data, analysis_output), total_credits=total_credits,
            usage={"credits": fallback, "input_tokens": 7},
        )

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    assert adapter.analyze(article_data) == analysis_output
    expected_usage = {"credits": expected, "input_tokens": 7}
    if expected is not None:
        expected_usage["credits_source"] = "sdk_result"
    assert adapter.telemetry.usage == expected_usage
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize("usage", [None, {}, [], TEST_SECRET, True])
def test_qoder_missing_or_nonobject_usage_does_not_invent_credits(
    monkeypatch, sdk_stub, article_data, analysis_output, model_response, usage
):
    async def fake_query(**kwargs):
        # Nonterminal messages cannot supply telemetry, even with numeric-looking fields.
        yield SimpleNamespace(usage={"input_tokens": 99, "credits": 99}, total_credits=99)
        yield result_message(sdk_stub, model_response(article_data, analysis_output), usage=usage)

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    assert adapter.analyze(article_data) == analysis_output
    assert adapter.telemetry.usage == {"credits": None}
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize("outcome", ["late-error", "invalid-output", "auth-expired"])
def test_qoder_failure_retains_terminal_usage_and_next_analyze_resets_it(
    monkeypatch, sdk_stub, article_data, analysis_output, model_response, outcome
):
    calls = 0

    async def fake_query(*, prompt, options):
        nonlocal calls
        calls += 1
        if calls == 1:
            if outcome == "auth-expired":
                options.on_auth_expired()
            payload = TEST_SECRET if outcome == "invalid-output" else model_response(article_data, analysis_output)
            yield result_message(
                sdk_stub, payload, usage={"input_tokens": 17, "output_tokens": 8, "raw": TEST_SECRET},
                total_credits=0.25,
            )
            if outcome == "late-error":
                raise RuntimeError(TEST_STDERR)
        else:
            yield result_message(sdk_stub, model_response(article_data, analysis_output))

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    code, stage = {
        "late-error": ("LLM_SDK_ERROR", "sdk_stream"),
        "invalid-output": ("LLM_INVALID_OUTPUT", "output_validation"),
        "auth-expired": ("LLM_AUTH_FAILED", "sdk_result"),
    }[outcome]
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert_safe_error(error.value, code, 502)
    previous = adapter.telemetry
    assert previous.stage == stage
    assert previous.usage == {
        "input_tokens": 17, "output_tokens": 8, "credits": 0.25, "credits_source": "sdk_result",
    }
    assert previous.diagnostic["result_seen"] is True
    assert previous.diagnostic["stream_exhausted"] is (outcome != "late-error")
    assert previous.diagnostic["message_count"] == 1
    assert calls == 1
    assert_safe_telemetry(adapter)

    assert adapter.analyze(article_data) == analysis_output
    assert adapter.telemetry is not previous
    assert adapter.telemetry.usage == {"credits": None}
    assert adapter.telemetry.stage == "complete"
    assert adapter.telemetry.diagnostic == {
        "result_seen": True, "stream_exhausted": True, "message_count": 1, "result_status": "success",
        "result_is_error": False, "result_subtype": "success",
        "duration_ms": 1, "duration_api_ms": 1, "num_turns": 1,
    }
    assert previous.usage["credits"] == 0.25
    assert calls == 2

    adapter.settings.llm_model = ""
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert_safe_error(error.value, "LLM_NOT_CONFIGURED", 503)
    assert adapter.telemetry.stage == "preflight"
    assert adapter.telemetry.usage == {"credits": None}
    assert adapter.telemetry.diagnostic == {}
    assert calls == 2


@pytest.mark.parametrize("logger_name", ["qoder_agent_sdk", "qoder_agent_sdk._internal.query"])
def test_qoder_raw_sdk_error_logs_do_not_reach_caplog(monkeypatch, sdk_stub, article_data, caplog, logger_name):
    sdk_logger = logging.getLogger("qoder_agent_sdk")
    assert sdk_logger.propagate is False
    assert any(isinstance(handler, logging.NullHandler) for handler in sdk_logger.handlers)
    # Remove pytest's injected SDK-local sink to test the application's root-log boundary.
    assert caplog.handler in logging.getLogger().handlers
    monkeypatch.setattr(
        sdk_logger, "handlers", [handler for handler in sdk_logger.handlers if handler is not caplog.handler]
    )

    async def fake_query(**kwargs):
        try:
            raise RuntimeError(TEST_SECRET)
        except RuntimeError:
            logging.getLogger(logger_name).exception("Raw SDK protocol frame: %s", TEST_STDERR)
            raise
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with caplog.at_level(logging.ERROR):
        logging.getLogger(__name__).error("test-only capture is active")
        with pytest.raises(AppError) as error:
            adapter.analyze(article_data)
    assert_safe_error(error.value, "LLM_SDK_ERROR", 502)
    assert "test-only capture is active" in caplog.text
    assert TEST_SECRET not in caplog.text
    assert TEST_STDERR not in caplog.text
    assert not any(record.name.startswith("qoder_agent_sdk") for record in caplog.records)
    assert_safe_telemetry(adapter)


def test_qoder_probe_is_exact_short_text_and_uses_existing_stream(monkeypatch, sdk_stub):
    closed = []

    async def fake_query(*, prompt, options):
        assert prompt == "请只回复：OK"
        assert "JSON schema" not in options.system_prompt
        assert options.tools == [] and options.skills == [] and options.max_turns == 1
        assert options.resolve_model({"purpose": "main"}) == {"model": options.model}
        message = type("AssistantMessage", (), {})()
        message.model = "TEST_ONLY_REPORTED_MODEL"
        try:
            yield message
            yield result_message(sdk_stub, "OK", total_credits=0.1, usage={"output_tokens": 1})
        finally:
            closed.append(True)

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    assert adapter.probe() == "OK"
    assert closed == [True]
    assert adapter.telemetry.stage == "complete"
    assert adapter.telemetry.diagnostic["probe_requests_authorized"] == 1
    assert adapter.telemetry.diagnostic["result_subtype"] == "success"
    assert adapter.telemetry.diagnostic["result_is_error"] is False
    assert adapter.telemetry.diagnostic["assistant_models"] == ["TEST_ONLY_REPORTED_MODEL"]
    assert adapter.telemetry.usage["credits"] == 0.1
    assert_safe_telemetry(adapter)


@pytest.mark.parametrize("extra", ["second-main", "auxiliary-first"])
def test_qoder_probe_policy_blocks_extra_or_auxiliary_requests(monkeypatch, sdk_stub, extra):
    async def fake_query(*, prompt, options):
        if extra == "second-main":
            options.resolve_model({"purpose": "main"})
        options.resolve_model({"purpose": "main" if extra == "second-main" else "compaction"})
        pytest.fail("Additional model request must be denied")
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.probe()
    assert error.value.code == "SDK_PROBE_REQUEST_BLOCKED"
    assert adapter.telemetry.diagnostic["probe_extra_request_blocked"] is True
    assert adapter.telemetry.diagnostic.get("probe_requests_authorized", 0) == (1 if extra == "second-main" else 0)


@pytest.mark.parametrize("extra", ["second-main", "auxiliary-first"])
def test_qoder_analysis_policy_blocks_extra_or_auxiliary_requests(monkeypatch, sdk_stub, article_data, extra):
    queries = []

    async def fake_query(*, prompt, options):
        queries.append(prompt)
        if extra == "second-main":
            assert options.resolve_model({"purpose": "main"}) == {"model": options.model}
        options.resolve_model({"purpose": "main" if extra == "second-main" else "compaction"})
        pytest.fail("An additional or auxiliary request must be blocked")
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.analyze(article_data)
    assert error.value.code == "LLM_REQUEST_LIMIT_REACHED"
    assert len(queries) == 1
    assert adapter.telemetry.diagnostic["analysis_extra_request_blocked"] is True
    assert adapter.telemetry.diagnostic.get("analysis_requests_authorized", 0) == (1 if extra == "second-main" else 0)


def test_qoder_analysis_keeps_schema_and_reports_single_request(monkeypatch, sdk_stub, article_data, analysis_output, model_response):
    source = article_data

    async def fake_query(*, prompt, options):
        assert json.loads(prompt) == model_source(source)
        assert (
            json.loads(options.system_prompt.split("\nJSON schema:\n", 1)[1])
            == ModelAnalysisOutput.model_json_schema()
        )
        assert options.resolve_model({"purpose": "main"}) == {"model": options.model}
        assert options.max_turns == 1 and options.tools == []
        yield type("AssistantMessage", (), {"model": "TEST_ONLY_REPORTED_MODEL"})()
        yield result_message(sdk_stub, model_response(article_data, analysis_output), total_credits=0.2)

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    assert adapter.analyze(source) == analysis_output
    assert adapter.telemetry.diagnostic["analysis_policy_requests"] == 1
    assert adapter.telemetry.diagnostic["analysis_requests_authorized"] == 1
    assert adapter.telemetry.diagnostic["assistant_models"] == ["TEST_ONLY_REPORTED_MODEL"]
    assert adapter.telemetry.diagnostic["result_subtype"] == "success"
    assert adapter.telemetry.diagnostic["result_is_error"] is False
    assert adapter.telemetry.diagnostic["stream_exhausted"] is True
    assert adapter.telemetry.usage["credits"] == 0.2


def test_qoder_probe_error_does_not_retry(monkeypatch, sdk_stub):
    calls = []

    async def fake_query(*, prompt, options):
        calls.append(prompt)
        options.resolve_model({"purpose": "main"})
        raise RuntimeError(TEST_SECRET)
        yield

    monkeypatch.setattr(sdk_stub, "query", fake_query)
    adapter = QoderSDKAdapter(settings())
    with pytest.raises(AppError) as error:
        adapter.probe()
    assert_safe_error(error.value, "LLM_SDK_ERROR", 502)
    assert calls == ["请只回复：OK"]
    assert adapter.telemetry.diagnostic["result_seen"] is False
