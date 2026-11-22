import asyncio
import json
import logging
import re
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from app.adapters.llm import SYSTEM_PROMPT
from app.adapters.telemetry import CallTelemetry, is_timeout, safe_number
from app.config import Settings
from app.errors import AppError
from app.evidence import ModelAnalysisOutput, model_source, resolve_model_output
from app.schemas import AnalysisOutput

# SDK reader logs can embed raw protocol frames or exception text.
sdk_logger = logging.getLogger("qoder_agent_sdk")
sdk_logger.addHandler(logging.NullHandler())
sdk_logger.propagate = False


class QoderSDKAdapter:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.telemetry = CallTelemetry()

    def analyze(self, source: dict) -> AnalysisOutput:
        return self._run(source)

    def probe(self) -> str:
        return self._run({}, probe=True)

    def _run(self, source: dict, *, probe: bool = False) -> AnalysisOutput | str:
        self.telemetry = CallTelemetry()
        if not self.settings.llm_configured:
            raise AppError(
                "LLM_NOT_CONFIGURED",
                "Qoder SDK 需要显式配置已授权的 QODER_ACCESS_TOKEN 与 LLM_MODEL，不会自动借用编辑器登录凭证。",
                503,
            )
        try:
            return asyncio.run(
                asyncio.wait_for(
                    self._query(source, probe=True) if probe else self._query(source),
                    timeout=self.settings.llm_timeout_seconds,
                )
            )
        except AppError as exc:
            if getattr(exc, "validation_diagnostic", None) is not None:
                self.telemetry.capture_error(exc)
            raise
        except Exception as exc:
            self.telemetry.capture_error(exc)
            if is_timeout(exc):
                raise AppError("LLM_TIMEOUT", "Qoder 模型请求超时，未保存分析。", 504) from None
            if type(exc).__name__ in {"CLIJSONDecodeError", "MessageParseError"}:
                raise AppError("LLM_PROTOCOL_ERROR", "Qoder SDK 消息格式异常，未保存分析。", 502) from None
            raise AppError(
                "LLM_SDK_ERROR", "Qoder SDK 调用失败，请通过请求编号检查脱敏调用记录。", 502
            ) from None

    async def _query(self, source: dict, *, probe: bool = False) -> AnalysisOutput | str:
        prepared_source = None if probe else model_source(source)
        self.telemetry.stage = "sdk_import"
        try:
            from qoder_agent_sdk import (
                AuthNotConfiguredError,
                ProcessError,
                QoderAgentOptions,
                ResultMessage,
                access_token,
                query,
            )
        except ImportError:
            raise AppError(
                "LLM_SDK_MISSING", "未安装可选 Qoder SDK，请执行 uv sync --extra qoder。", 503
            ) from None
        auth_expired = False
        model_requests = 0
        request_kind = "probe" if probe else "analysis"

        def resolve_single_model(context):
            nonlocal model_requests
            model_requests += 1
            self.telemetry.diagnostic[f"{request_kind}_policy_requests"] = model_requests
            if model_requests != 1 or context.get("purpose") != "main":
                self.telemetry.diagnostic[f"{request_kind}_extra_request_blocked"] = True
                raise AppError(
                    "SDK_PROBE_REQUEST_BLOCKED" if probe else "LLM_REQUEST_LIMIT_REACHED",
                    "不允许额外或辅助模型请求。", 409,
                )
            self.telemetry.diagnostic[f"{request_kind}_requests_authorized"] = 1
            return {"model": self.settings.llm_model}

        def record_model(value, field):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}", value):
                return
            if value.startswith(("pt-", "sk-")) or self.settings.qoder_access_token.get_secret_value() in value:
                return
            models = self.telemetry.diagnostic.setdefault(field, [])
            if value not in models and len(models) < 8:
                models.append(value)

        def on_auth_expired():
            nonlocal auth_expired
            auth_expired = True
            self.telemetry.diagnostic["auth_expired"] = True

        def check_auth_expired():
            if auth_expired:
                raise AppError(
                    "LLM_AUTH_FAILED", "Qoder SDK 认证失败，请检查显式配置的独立授权。", 502
                ) from None

        try:
            self.telemetry.stage = "workspace"
            with TemporaryDirectory(prefix="futurelens-analysis-") as workspace:
                self.telemetry.stage = "sdk_options"
                options = QoderAgentOptions(
                    auth=access_token(self.settings.qoder_access_token.get_secret_value()),
                    model=self.settings.llm_model,
                    tools=[],
                    skills=[],
                    setting_sources=[],
                    mcp_servers={},
                    plugins=[],
                    strict_mcp_config=True,
                    permission_mode="dontAsk",
                    max_turns=1,
                    resolve_model=resolve_single_model,
                    cwd=workspace,
                    debug_stderr=None,
                    stderr=lambda _: None,
                    on_auth_expired=on_auth_expired,
                    env={
                        "DATABASE_URL": None,
                        "LLM_API_KEY": None,
                        "QODER_ACCESS_TOKEN": None,
                        "QODER_PERSONAL_ACCESS_TOKEN": None,
                        "DEMO_ACCESS_PASSWORD": None,
                        "DEMO_ACCESS_USERNAME": None,
                        "POSTGRES_PASSWORD": None,
                    },
                    system_prompt=(
                        "仅按用户要求回复文本。" if probe else SYSTEM_PROMPT
                        + "\nJSON schema:\n"
                        + json.dumps(ModelAnalysisOutput.model_json_schema(), ensure_ascii=False)
                    ),
                )
                result = None
                self.telemetry.stage = "sdk_stream"
                self.telemetry.diagnostic.update(result_seen=False, stream_exhausted=False, message_count=0)
                # SDK 1.0.17 must finish its stream in this task before workspace cleanup.
                prompt = "请只回复：OK" if probe else json.dumps(prepared_source, ensure_ascii=False)
                async for message in query(prompt=prompt, options=options):
                    self.telemetry.diagnostic["message_count"] += 1
                    if type(message).__name__ == "AssistantMessage":
                        record_model(getattr(message, "model", None), "assistant_models")
                    if isinstance(message, ResultMessage):
                        result = message
                        self.telemetry.diagnostic["result_seen"] = True
                        self.telemetry.diagnostic["result_is_error"] = message.is_error if type(message.is_error) is bool else None
                        self.telemetry.diagnostic["result_subtype"] = (
                            message.subtype if message.subtype in {"success", "error_max_turns", "error_during_execution", "error_max_budget_usd"} else "other"
                        ) if isinstance(message.subtype, str) else None
                        for field in ("duration_ms", "duration_api_ms", "num_turns"):
                            self.telemetry.diagnostic[field] = safe_number(getattr(message, field, None))
                        model_usage = getattr(message, "model_usage", None)
                        if isinstance(model_usage, dict):
                            for model in model_usage:
                                record_model(model, "usage_models")
                        credits = safe_number(message.total_credits)
                        if credits is None and isinstance(message.usage, dict):
                            credits = safe_number(message.usage.get("credits"))
                        self.telemetry.capture_usage(message.usage, credits=credits)
                self.telemetry.diagnostic["stream_exhausted"] = True
                self.telemetry.stage = "sdk_result"
                check_auth_expired()
                if result is not None:
                    if (type(result.is_error) is not bool or not isinstance(result.subtype, str)
                            or (result.result is not None and not isinstance(result.result, str))):
                        raise AppError("LLM_PROTOCOL_ERROR", "Qoder SDK 结果字段类型异常，未保存分析。", 502)
                    self.telemetry.diagnostic["result_status"] = (
                        "success" if not result.is_error and result.subtype == "success" else "error"
                    )
                    if result.is_error or result.subtype != "success" or not result.result:
                        raise AppError("LLM_INCOMPLETE", "Qoder 未返回成功的分析结果。", 502)
                    if len(result.result.encode()) > 256_000:
                        raise AppError("LLM_RESPONSE_TOO_LARGE", "Qoder 模型响应超过安全大小限制。", 502)
                    self.telemetry.stage = "output_validation"
                    try:
                        output = result.result if probe else resolve_model_output(result.result, source)
                    except (ValueError, ValidationError) as exc:
                        self.telemetry.capture_error(exc)
                        raise AppError(
                            "LLM_INVALID_OUTPUT", "Qoder 模型输出不符合分析 JSON Schema，未保存分析。", 502
                        ) from None
                    self.telemetry.stage = "workspace_cleanup"
            if result is not None:
                self.telemetry.stage = "complete"
                return output
        except AuthNotConfiguredError as exc:
            self.telemetry.capture_error(exc)
            raise AppError(
                "LLM_NOT_CONFIGURED", "Qoder SDK 未配置显式授权，不会自动借用编辑器登录凭证。", 503
            ) from None
        except ProcessError as exc:
            self.telemetry.capture_error(exc)
            check_auth_expired()
            exit_code = exc.exit_code if type(exc.exit_code) is int else "unknown"
            if exit_code == 41:
                raise AppError(
                    "LLM_AUTH_FAILED", "Qoder SDK 认证失败，请检查显式配置的独立授权。", 502
                ) from None
            raise AppError(
                "LLM_SDK_ERROR", f"Qoder SDK 进程失败（exit code: {exit_code}），未保存分析。", 502
            ) from None
        except Exception:
            check_auth_expired()
            raise
        check_auth_expired()
        raise AppError("LLM_INCOMPLETE", "Qoder 未返回最终结果。", 502)
