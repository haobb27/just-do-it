import re
from dataclasses import dataclass, field


def safe_number(value):
    return value if type(value) in (int, float) and 0 <= value <= 10**15 else None


def exception_diagnostic(exc: BaseException) -> dict:
    pending = [exc]
    errors = []
    while pending and len(errors) < 8:
        error = pending.pop(0)
        name = type(error).__name__
        entry = {"type": name if name in {
            "ExceptionGroup", "BaseExceptionGroup", "RuntimeError", "ValueError", "TypeError",
            "KeyError", "IndexError", "AttributeError", "PermissionError", "FileNotFoundError",
            "OSError", "TimeoutError", "CancelledError", "ValidationError", "JSONDecodeError",
            "ProcessError", "AuthNotConfiguredError", "CLIJSONDecodeError", "MessageParseError",
            "CLIConnectionError", "CLINotFoundError", "QoderSDKError", "ControlProtocolError",
            "ModelPolicyTimeoutError", "AppError", "OperationalError",
            "IntegrityError", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout",
            "HTTPStatusError", "ConnectError", "ReadError", "RemoteProtocolError",
        } else "OtherError"}
        for key in ("exit_code", "errno", "winerror"):
            value = getattr(error, key, None)
            if type(value) is int:
                entry[key] = value
        code = getattr(error, "code", None)
        if name == "ControlProtocolError" and isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", code):
            entry["code"] = code
        errors.append(entry)
        if isinstance(error, BaseExceptionGroup):
            pending.extend(error.exceptions)
        elif error.__cause__ is not None:
            pending.append(error.__cause__)
    return {"exceptions": errors}


def is_timeout(exc: BaseException, depth: int = 0) -> bool:
    if depth >= 8:
        return False
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return all(is_timeout(child, depth + 1) for child in exc.exceptions)
    return exc.__cause__ is not None and is_timeout(exc.__cause__, depth + 1)


@dataclass
class CallTelemetry:
    stage: str = "preflight"
    usage: dict = field(default_factory=lambda: {"credits": None})
    diagnostic: dict = field(default_factory=dict)

    def capture_usage(self, usage, *, credits=None):
        if isinstance(usage, dict):
            for key in ("input_tokens", "output_tokens", "prompt_tokens", "completion_tokens", "total_tokens",
                        "cache_read_input_tokens", "cache_creation_input_tokens"):
                value = safe_number(usage.get(key))
                if type(value) is int:
                    self.usage[key] = value
        value = safe_number(credits)
        if value is not None:
            self.usage["credits"] = value
            self.usage["credits_source"] = "sdk_result"

    def capture_error(self, exc: BaseException):
        self.diagnostic.update(exception_diagnostic(exc))
        validation = getattr(exc, "validation_diagnostic", None)
        if validation is not None:
            self.diagnostic["validation"] = dict(validation)
