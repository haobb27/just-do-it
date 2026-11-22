"""Official release repositories approved for the V1 data adapters."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ReleaseProject:
    repository: str
    label: str

    @property
    def page(self) -> str:
        return f"https://github.com/{self.repository}/releases"

    @property
    def api(self) -> str:
        return f"https://api.github.com/repos/{self.repository}/releases"


VLLM = ReleaseProject("vllm-project/vllm", "vLLM")
TRANSFORMERS = ReleaseProject("huggingface/transformers", "Hugging Face Transformers")
GOOGLE_GENAI = ReleaseProject("googleapis/python-genai", "Google Gen AI Python SDK")
