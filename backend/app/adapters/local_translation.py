"""CPU-only English to Simplified Chinese inference using local OPUS-MT files."""

import json
import re
from decimal import Decimal
from pathlib import Path

from app.services.translations import HAN

NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
NUMBERS = re.compile(rf"(?P<sign>[+−-])?(?P<value>{NUMBER})(?P<percent>\s*[%％])?")
BOUND = {"more than": "超过", "up to": "最多", "at least": "至少", "at most": "最多", "fewer than": "少于"}
QUANTITY = rf"(?<![\w.])(?:{'|'.join(BOUND)})\s+{NUMBER}(?:\s*%)?(?!\d|\.\d)"
MONEY = rf"(?<!\w)[£€$]\s*{NUMBER}(?:\s?(?:bn|m|k))?(?!\w|\.\d)"
GROUPED = r"(?<![\w.,])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d])"
PERCENT = rf"(?<![\w.])[+-]?{NUMBER}\s*%"
PERCENT_RANGE = rf"(?<![\w.]){NUMBER}\s*(?:[-–—]|to)\s*{NUMBER}\s*%"
REDUCTION_BY = re.compile(
    rf"\b(?:cut|reduce[ds]?|decrease[ds]?|lower(?:ed|s)?|shorten(?:ed|s)?)\b[^.!?]*?\bby\s+({PERCENT_RANGE}|{PERCENT})",
    re.IGNORECASE,
)
ISO_DATE = r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)"
POUND_MILLIONS = re.compile(rf"£\s*({NUMBER})\s?m", re.IGNORECASE)
MARKERS = re.compile(r"[\[［]\s*X(?:Q|K)?\s*(\d+)\s*[\]］]", re.IGNORECASE)
FALLBACK_MARKERS = re.compile(r"[\[［]\s*Z\s*(\d+)\s*[\]］]", re.IGNORECASE)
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
    "Revolut": "Revolut",
    "raises ambition": "提高目标",
    "without lowering the bar": "保持标准",
    "financial crime investigations": "金融犯罪调查",
    "scale financial crime investigations": "扩大金融犯罪调查规模",
    "ChatGPT for Healthcare": "ChatGPT for Healthcare",
    "ChatGPT for Academic Researchers": "ChatGPT for Academic Researchers",
    "The King’s Trust": "The King’s Trust",
    "The King's Trust": "The King's Trust",
    "Le Groupe Figaro": "费加罗集团",
    "Le Figaro": "《费加罗报》",
    "AI Summit": "AI 峰会",
    "AI Minister": "人工智能事务大臣",
    "London Tech Week": "伦敦科技周",
    "on-device personal assistant": "端侧个人助理",
    "sub-billion-parameter": "参数量低于十亿的",
    "agentic language model": "智能体语言模型",
    "specialized multimodal models": "专用多模态模型",
    "robotics partnership": "机器人领域合作",
    "computer-use agents": "能够操作计算机的智能体",
    "AI agents": "AI 智能体",
    "card protections": "银行卡保障机制",
    "Google Gen AI Python SDK": "Google Gen AI Python SDK",
    "frontier models": "前沿模型",
    "healthcare software": "医疗软件",
    "NHS": "英国国民医疗服务体系（NHS）",
    "dots": "dots",
    "breakthrough AI": "突破性 AI",
}
PROPER_NAMES = (
    r"GPT-[\w.-]+|OpenAI|Anthropic|Hugging Face|GitHub|vLLM|PyTorch|CUDA|Gemini|Claude|Qwen|"
    r"DeepSeek|API|GPT|Gemma|Llama|Codex|Copilot|Google|Microsoft|Meta|NVIDIA|arXiv"
)
TERM_LOOKUP = {key.casefold(): value for key, value in TERMS.items()}
TERM_OPTIONS = "|".join(map(re.escape, sorted(TERMS, key=len, reverse=True)))
MINISTER_WITH_NAME = r"AI Minister (?P<minister_name>(?-i:[A-Z][a-z'-]+ [A-Z][a-z'-]+))"
PROTECTED = re.compile(
    rf"(?P<term>(?<!\w)(?:{MINISTER_WITH_NAME}|{TERM_OPTIONS}|{PROPER_NAMES})(?!\w))|"
    rf"(?P<quantity>{MONEY}|{QUANTITY}|{PERCENT_RANGE}|{PERCENT}|{ISO_DATE}|{GROUPED})",
    re.IGNORECASE,
)


def display_quantity(value: str) -> str:
    if match := POUND_MILLIONS.fullmatch(value):
        amount = Decimal(match[1].replace(",", "")) * 100
        return f"{amount.normalize():f}万英镑"
    for qualifier, label in BOUND.items():
        if value.casefold().startswith(qualifier + " "):
            return label + value[len(qualifier):].strip()
    return value


def numeric_signature(value: str) -> list[tuple[str, str, bool]]:
    return sorted(((match["sign"] or "").replace("−", "-"), match["value"].replace(",", ""), bool(match["percent"]))
                  for match in NUMBERS.finditer(value))


class TranslationError(ValueError):
    pass


class LocalTranslator:
    method = "opus-mt-en-zh/046f55a/onnx-int8/v4"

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
        trigrams = {}
        for step in range(min(500, max(50, len(ids) * 3))):
            feed["input_ids"] = np.array([[token]], dtype=np.int64)
            feed["use_cache_branch"] = np.array([bool(step)], dtype=np.bool_)
            values = dict(zip(self.output_names, self.decoder.run(None, feed), strict=True))
            scores = values["logits"][0, -1]
            scores[self.unknown] = -np.inf
            scores[self.start] = -np.inf
            if len(output) >= 2:
                prefix = (output[-2], output[-1])
                for repeated, count in trigrams.get(prefix, {}).items():
                    if count >= 2:
                        scores[repeated] = -np.inf
            token = int(np.argmax(scores))
            if token == self.eos:
                return self.target.decode([self.tokens[value] for value in output]).strip()
            if len(output) >= 2:
                counts = trigrams.setdefault(prefix, {})
                counts[token] = counts.get(token, 0) + 1
            output.append(token)
            for name in self.past_names:
                if not step or ".decoder." in name:
                    feed[name] = values[name.replace("past_key_values.", "present.", 1)]
        raise TranslationError("incomplete_output")

    def translate_sentence(self, sentence: str) -> str:
        replacements = []

        def protect(match):
            text = match[0]
            if match["minister_name"]:
                value = f"人工智能事务大臣 {match['minister_name']}"
            elif match.lastgroup == "quantity":
                value = display_quantity(text)
            else:
                value = TERM_LOOKUP.get(text.casefold(), text)
            replacements.append(value)
            return f"[XQ{len(replacements) - 1}]"

        masked = PROTECTED.sub(protect, sentence)
        try:
            result = self.restore(masked, MARKERS, replacements)
        except TranslationError as exc:
            if not replacements or str(exc) not in {"protected_value_changed", "incomplete_output"}:
                raise
            fallback = MARKERS.sub(lambda match: f"[Z{match[1]}]", masked)
            result = self.restore(fallback, FALLBACK_MARKERS, replacements)
        original_values = MARKERS.sub(lambda match: replacements[int(match[1])], masked)
        if numeric_signature(original_values) != numeric_signature(result):
            raise TranslationError("number_mismatch")
        for amount in REDUCTION_BY.findall(sentence):
            result = re.sub(rf"(缩短|降低|减少)[至到](?=\s*{re.escape(amount)})", r"\1", result)
            result = re.sub(rf"降至(?=\s*{re.escape(amount)})", "降低", result)
        if sentence.rstrip().endswith((".", "?", "!")) and result.endswith((",", "，", "、", ":", "：", ";", "；")):
            raise TranslationError("incomplete_sentence")
        return result

    def restore(self, masked: str, markers: re.Pattern[str], replacements: list[str]) -> str:
        result = self.simplify(self.segment(masked))
        slots = [int(match[1]) for match in markers.finditer(result)]
        if sorted(slots) != list(range(len(replacements))):
            raise TranslationError("protected_value_changed")
        return markers.sub(lambda match: replacements[int(match[1])], result)

    def __call__(self, text: str) -> str:
        text = re.sub(r"(?i)\b(company|startup) building\b", r"\1 developing", text)
        text = re.sub(r"(?i)\bmove care forward\b", "improve healthcare delivery", text)
        sentences = re.split(r"(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])|\n+", text.strip())
        result = "".join(self.translate_sentence(sentence) for sentence in sentences if sentence.strip())
        if not HAN.search(result):
            raise TranslationError("no_chinese_text")
        if "ECB" in text:
            result = result.replace("欧洲中央银行", "欧洲央行")
        if re.search(r"\bmodels?\b", text, re.IGNORECASE):
            result = result.replace("模特儿", "模型").replace("多式联运模式", "多模态模型")
        if re.search(r"\bagents\b", text, re.IGNORECASE):
            result = result.replace("代理商", "智能体").replace("代理人", "智能体")
        if re.search(r"\blaunch(?:es|ed)?\b[^.!?]*\bpartnership\b", text, re.IGNORECASE):
            result = re.sub(r"(?:发射|发起|启动)([^。！？]{0,60}?)(?:伙伴关系|合伙关系|合伙企业)", r"启动\1合作项目", result)
        if "partner to" in text.casefold():
            result = result.replace("伙伴将", "合作，将").replace("伙伴通过", "合作，通过")
        if "original stories" in text.casefold():
            result = result.replace("原始故事", "原文")
        if "journalism" in text.casefold():
            result = result.replace("新闻工作", "报道")
        if "open-source ai builders" in text.casefold():
            result = result.replace("开源 AI 建造者", "开源 AI 开发者")
        if "free access to" in text.casefold() and "model" in text.casefold():
            result = result.replace("免费进入", "免费使用").replace("免费访问", "免费使用")
        if re.search(r"\b(scientists|researchers|young people)\b", text, re.IGNORECASE):
            result = re.sub(r"(\d[\d,]*)\s+(世界各地的|全球的?)(?=研究人员|科学家)", r"\2\1", result)
            result = re.sub(r"(\d)\s*(?=科学家|研究人员|年轻人|青年)", r"\1名", result)
            result = re.sub(r"(\d)\s+名(?=科学家|研究人员|年轻人|青年)", r"\1名", result)
        result = re.sub(r"(?<!\d)[,:]|[,:](?!\d)", lambda match: {",": "，", ":": "："}[match[0]], result)
        result = re.sub(r"(?<=[\u3400-\u9fff》]) +(?=[\u3400-\u9fff])| +(?=[，。？！；：?])", "", result)
        return result.replace("?", "？")
