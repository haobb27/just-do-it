"""CPU-only English to Simplified Chinese inference using local OPUS-MT files."""

import json
import re
from pathlib import Path

from app.services.translations import HAN

NUMBERS = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
TERMS = {
    "Sovereign AI": "主权人工智能计划",
    "Ineffable Intelligence": "Ineffable Intelligence",
    "British Business Bank": "英国商业银行",
    "self-learning AI": "自学习 AI",
    "European Chips Act": "欧盟《芯片法》",
    "European Central Bank": "欧洲央行",
    "AI": "AI",
    "ChatGPT Wallet": "ChatGPT Wallet",
    "ChatGPT Work": "ChatGPT Work",
    "ChatGPT": "ChatGPT",
    "AWS Trainium": "AWS Trainium",
    "multimodal models": "多模态模型",
    "language model": "语言模型",
    "open-source AI": "开源 AI",
    "Hugging Face Transformers": "Hugging Face Transformers",
    "BotPsy": "BotPsy",
    "LFM3": "LFM3",
}
PROPER_NAMES = (
    r"GPT-[\w.-]+|OpenAI|Anthropic|Hugging Face|GitHub|vLLM|PyTorch|CUDA|Gemini|Claude|Qwen|"
    r"DeepSeek|API|GPT|Gemma|Llama|Codex|Copilot|Google|Microsoft|Meta|NVIDIA|arXiv"
)
TECHNICAL_NAMES = re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, TERMS))}|{PROPER_NAMES})(?!\w)")


class TranslationError(ValueError):
    pass


class LocalTranslator:
    method = "opus-mt-en-zh/046f55a/onnx-int8/v3"

    def __init__(self, directory: Path, threads: int):
        import numpy as np
        import onnxruntime as ort
        from opencc import OpenCC
        from sentencepiece import SentencePieceProcessor

        self.np = np
        self.simplify = OpenCC("t2s").convert
        self.source = SentencePieceProcessor(model_file=str(directory / "source.spm"))
        self.target = SentencePieceProcessor(model_file=str(directory / "target.spm"))
        self.vocab = json.loads((directory / "vocab.json").read_text(encoding="utf-8"))
        self.tokens = {index: token for token, index in self.vocab.items()}
        config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        self.eos = config["eos_token_id"]
        self.start = config["decoder_start_token_id"]
        self.heads = config["decoder_attention_heads"]
        self.head_size = config["d_model"] // self.heads
        self.language = self.vocab[">>cmn_Hans<<"]
        self.unknown = self.vocab["<unk>"]
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self.encoder = ort.InferenceSession(str(directory / "onnx/encoder_model_quantized.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.decoder = ort.InferenceSession(str(directory / "onnx/decoder_model_merged_quantized.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.past_names = [item.name for item in self.decoder.get_inputs() if item.name.startswith("past_key_values.")]
        self.output_names = [item.name for item in self.decoder.get_outputs()]

    def segment(self, text: str) -> str:
        np = self.np
        ids = [self.language, *(self.vocab.get(word, self.unknown) for word in self.source.encode(text, out_type=str)), self.eos]
        if len(ids) > 500:
            raise TranslationError("input_too_long")
        attention = np.ones((1, len(ids)), dtype=np.int64)
        hidden = self.encoder.run(None, {"input_ids": np.array([ids], dtype=np.int64), "attention_mask": attention})[0]
        feed = {"encoder_hidden_states": hidden, "encoder_attention_mask": attention}
        for name in self.past_names:
            feed[name] = np.empty((1, self.heads, 0, self.head_size), dtype=np.float32)
        token = self.start
        output = []
        for step in range(min(500, max(50, len(ids) * 3))):
            feed["input_ids"] = np.array([[token]], dtype=np.int64)
            feed["use_cache_branch"] = np.array([bool(step)], dtype=np.bool_)
            values = dict(zip(self.output_names, self.decoder.run(None, feed), strict=True))
            scores = values["logits"][0, -1]
            scores[self.unknown] = -np.inf
            scores[self.start] = -np.inf
            token = int(np.argmax(scores))
            if token == self.eos:
                return self.target.decode([self.tokens[value] for value in output]).strip()
            output.append(token)
            for name in self.past_names:
                if not step or ".decoder." in name:
                    feed[name] = values[name.replace("past_key_values.", "present.", 1)]
        raise TranslationError("incomplete_output")

    def __call__(self, text: str) -> str:
        names = []

        def protect(match):
            names.append(TERMS.get(match[0], match[0]))
            return f"[XQ{len(names) - 1}]"

        masked = TECHNICAL_NAMES.sub(protect, text)
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])|\n+", masked.strip())
        result = self.simplify("".join(self.segment(sentence) for sentence in sentences if sentence.strip()))
        for index, name in enumerate(names):
            placeholder = re.compile(rf"[\[［]\s*XQ\s*{index}\s*[\]］]", re.IGNORECASE)
            result, occurrences = placeholder.subn(lambda _: name, result)
            if occurrences != 1:
                raise TranslationError("technical_name_changed")
        if not HAN.search(result):
            raise TranslationError("no_chinese_text")
        if "ECB" in text:
            result = result.replace("欧洲中央银行", "欧洲央行")
        if re.search(r"\bmodels?\b", text, re.IGNORECASE):
            result = result.replace("模特儿", "模型").replace("多式联运模式", "多模态模型")
        result = result.translate(str.maketrans({",": "，", ":": "："})) if not re.search(r"\d[,:]\d", result) else result
        result = re.sub(r"(?<=[\u3400-\u9fff》]) +(?=[\u3400-\u9fff])", "", result)
        original_numbers = sorted(number.replace(",", "") for number in NUMBERS.findall(text))
        translated_numbers = sorted(number.replace(",", "") for number in NUMBERS.findall(result))
        if original_numbers != translated_numbers:
            raise TranslationError("number_mismatch")
        if text.rstrip().endswith((".", "?", "!")) and result.endswith((",", "，", "、", ":", "：", ";", "；")):
            raise TranslationError("incomplete_sentence")
        return result
