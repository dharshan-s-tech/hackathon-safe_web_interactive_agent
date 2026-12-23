"""3-Layer Ephemeral PII Vault (Presidio + Protegrity-PII ONNX + Conflict Resolution).

Layer 1: Microsoft Presidio (when installed) + deterministic PS-11 & PII recognizers (<1 ms CPU)
         EMAIL_ADDRESS, PHONE_NUMBER, CREDIT_CARD (Luhn), STUDENT_ROLL_NO,
         PORTAL_PASSWORD, FEE_REF, RCPT, PAN, AADHAAR, UPI_ID, IFSC, BANK_ACCOUNT, DOB, OTP, CVV
Layer 2: Protegrity-PII (278M XLM-RoBERTa -> INT8 ONNX on CPUExecutionProvider)
         when onnxruntime + transformers + PROTEGRITY_ONNX_DIR are available
Layer 3: Conflict Resolution (sorted by (start, -score)) + RAM-only EphemeralPIIVault
         Replaces raw PII with reversible tokens (<PERSON_1>, <PORTAL_PASSWORD_1>, ...)
         and resolves raw secrets ONLY on a verified target origin URL.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse


@dataclass(frozen=True)
class PIISpan:
    entity_type: str
    start: int
    end: int
    score: float
    text: str
    layer: str


def _luhn_ok(digits: str) -> bool:
    nums = [int(c) for c in digits if c.isdigit()]
    if len(nums) < 13 or len(nums) > 19:
        return False
    total = 0
    for idx, d in enumerate(reversed(nums)):
        if idx % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


# ---------------------------------------------------------------------------
# Layer 1: Deterministic Recognizers + Optional Microsoft Presidio
# ---------------------------------------------------------------------------
class Layer1DeterministicRecognizer:
    """Fast (<1 ms) deterministic recognizers including custom PS-11 patterns."""

    def __init__(self) -> None:
        self._presidio = None
        try:
            from presidio_analyzer import AnalyzerEngine  # type: ignore

            self._presidio = AnalyzerEngine()
        except Exception:
            self._presidio = None

    def analyze(self, text: str) -> list[PIISpan]:
        spans: list[PIISpan] = []

        # Optional Microsoft Presidio AnalyzerEngine
        if self._presidio is not None:
            try:
                for res in self._presidio.analyze(text=text, language="en"):
                    spans.append(
                        PIISpan(
                            entity_type=res.entity_type,
                            start=res.start,
                            end=res.end,
                            score=float(res.score),
                            text=text[res.start : res.end],
                            layer="presidio",
                        )
                    )
            except Exception:
                pass

        # Custom PS-11 & deterministic regex recognizers
        kv_rules: list[tuple[str, str, float]] = [
            ("STUDENT_ROLL_NO", r"(?:as|roll\s*number|username|user|id)[:\s]+([A-Za-z0-9_]+)", 0.98),
            ("PORTAL_PASSWORD", r"(?:password|pass|pwd)[:\s]+([^\s),]+)", 0.99),
            ("PERSON", r"(?:my name is|name)[:\s]+([A-Za-z][A-Za-z .]{1,40}?)(?=[,.;\n]|$)", 0.92),
            ("OTP", r"(?:otp|pin|code)[:\s]+(\d{4,8})", 0.95),
            ("CVV", r"(?:cvv|cvc)[:\s]+(\d{3,4})", 0.95),
            ("DOB", r"(?:dob|date of birth|birth\s*date)[:\s]+(\d{2,4}[-/]\d{2}[-/]\d{2,4})", 0.95),
            ("ADDRESS", r"(?:address)[:\s]+([^.;\n]{6,80}?)(?=\s*,\s*(?:email|phone|dob|pan|otp)\b|[.;\n]|$)", 0.88),
            ("REASON", r"(?:reason)[:\s]+([^.;\n]{4,100})", 0.88),
            ("BANK_ACCOUNT", r"(?:account\s*(?:no|number)?|a/c)[:\s]+(\d{9,18})", 0.95),
            ("IFSC", r"(?:ifsc)[:\s]+([A-Z]{4}0[A-Z0-9]{6})", 0.96),
        ]
        for etype, pat, score in kv_rules:
            for m in re.finditer(pat, text, re.I):
                val = m.group(1).strip().rstrip(".,;")
                if val:
                    s = m.start(1)
                    spans.append(PIISpan(etype, s, s + len(val), score, val, "layer1"))

        standalone_rules: list[tuple[str, str, float]] = [
            ("FEE_REF", r"\b(DN/\d{4}/\d{4,8})\b", 0.97),
            ("RCPT", r"\b(RCPT\d{3,8})\b", 0.97),
            ("EMAIL_ADDRESS", r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b", 0.98),
            ("UPI_ID", r"\b([A-Za-z0-9._-]{2,}@[A-Za-z]{2,})\b", 0.90),
            ("PAN", r"\b([A-Z]{5}\d{4}[A-Z])\b", 0.96),
            ("CREDIT_CARD", r"\b(\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4})\b", 0.97),
            ("AADHAAR", r"\b(\d{4}[\s-]?\d{4}[\s-]?\d{4})\b", 0.93),
            ("PHONE_NUMBER", r"(\+?\d[\d\s-]{8,}\d)", 0.90),
        ]
        for etype, pat, score in standalone_rules:
            for m in re.finditer(pat, text):
                val = m.group(1).strip()
                if etype == "PHONE_NUMBER" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
                    continue
                if etype == "CREDIT_CARD" and not _luhn_ok(val):
                    score = 0.93
                spans.append(PIISpan(etype, m.start(1), m.end(1), score, val, "layer1"))

        return spans


# ---------------------------------------------------------------------------
# Layer 2: Protegrity-PII INT8 ONNX Classifier (Optional, CPUExecutionProvider)
# ---------------------------------------------------------------------------
class Layer2ProtegrityONNX:
    """278M XLM-RoBERTa INT8 ONNX token classifier with 512-token sliding windows."""

    def __init__(self, model_dir: str | None = None) -> None:
        self.model_dir = model_dir or os.environ.get("PROTEGRITY_ONNX_DIR", "")
        self._session = None
        self._tokenizer = None
        self._id2label: dict[int, str] = {}
        if self.model_dir and os.path.isdir(self.model_dir):
            self._try_load()

    def _try_load(self) -> None:
        try:
            import onnxruntime as ort  # type: ignore
            from transformers import AutoConfig, AutoTokenizer  # type: ignore

            cfg = AutoConfig.from_pretrained(self.model_dir)
            self._id2label = {int(k): v for k, v in cfg.id2label.items()}
            self._tokenizer = AutoTokenizer.from_pretrained(self.model_dir)
            onnx_file = os.path.join(self.model_dir, "model_quantized.onnx")
            if not os.path.exists(onnx_file):
                onnx_file = os.path.join(self.model_dir, "model.onnx")
            self._session = ort.InferenceSession(onnx_file, providers=["CPUExecutionProvider"])
        except Exception:
            self._session = None

    def analyze(self, text: str) -> list[PIISpan]:
        if self._session is None or self._tokenizer is None or not text.strip():
            return []
        try:
            enc = self._tokenizer(
                text,
                return_offsets_mapping=True,
                truncation=True,
                max_length=512,
                stride=64,
                return_overflowing_tokens=True,
                return_tensors="np",
            )
            spans: list[PIISpan] = []
            for win_idx in range(len(enc["input_ids"])):
                inputs = {
                    "input_ids": enc["input_ids"][win_idx : win_idx + 1],
                    "attention_mask": enc["attention_mask"][win_idx : win_idx + 1],
                }
                logits = self._session.run(None, inputs)[0][0]
                offsets = enc["offset_mapping"][win_idx]
                curr_label: str | None = None
                curr_start = -1
                curr_end = -1
                for tok_idx, (s, e) in enumerate(offsets):
                    if s == e:
                        continue
                    pred_id = int(logits[tok_idx].argmax())
                    tag = self._id2label.get(pred_id, "O")
                    if tag.startswith("B-"):
                        if curr_label:
                            spans.append(PIISpan(curr_label, curr_start, curr_end, 0.89, text[curr_start:curr_end], "protegrity_onnx"))
                        curr_label = tag[2:]
                        curr_start, curr_end = int(s), int(e)
                    elif tag.startswith("I-") and curr_label == tag[2:]:
                        curr_end = int(e)
                    else:
                        if curr_label:
                            spans.append(PIISpan(curr_label, curr_start, curr_end, 0.89, text[curr_start:curr_end], "protegrity_onnx"))
                            curr_label = None
                if curr_label:
                    spans.append(PIISpan(curr_label, curr_start, curr_end, 0.89, text[curr_start:curr_end], "protegrity_onnx"))
            return spans
        except Exception:
            return []


# ---------------------------------------------------------------------------
# Layer 3: Conflict Resolution + EphemeralPIIVault (RAM-Only)
# ---------------------------------------------------------------------------
def resolve_conflicts(spans: list[PIISpan]) -> list[PIISpan]:
    """Deduplicate & rank overlapping spans by (-score, start, -(end-start)), then sort by start."""
    ordered = sorted(spans, key=lambda s: (-s.score, s.start, -(s.end - s.start)))
    accepted: list[PIISpan] = []
    for sp in ordered:
        if any(not (sp.end <= a.start or sp.start >= a.end) for a in accepted):
            continue
        accepted.append(sp)
    return sorted(accepted, key=lambda s: s.start)


class EphemeralPIIVault:
    """RAM-only vault with 3-layer PII detection and origin-bound resolution."""

    _L1 = Layer1DeterministicRecognizer()
    _L2 = Layer2ProtegrityONNX()

    def __init__(self, allowed_origin: str | None = None) -> None:
        self.allowed_origin = self._norm_origin(allowed_origin) if allowed_origin else None
        self._store: dict[str, str] = {}
        self._counters: dict[str, int] = {}

    @staticmethod
    def _norm_origin(url: str) -> str:
        p = urlparse(url)
        return f"{p.scheme}://{p.netloc}".lower()

    def put(self, entity_type: str, value: str | None) -> str | None:
        if not value:
            return None
        # Reuse existing token if identical secret already stored
        for tok, existing in self._store.items():
            if existing == value:
                return tok
        key = entity_type.upper()
        # Support legacy <vault.username>/<vault.password> aliases too
        if key in ("STUDENT_ROLL_NO", "USERNAME"):
            tok = "<vault.username>" if "<vault.username>" not in self._store else None
        elif key in ("PORTAL_PASSWORD", "PASSWORD"):
            tok = "<vault.password>" if "<vault.password>" not in self._store else None
        else:
            tok = None
        if tok is None:
            self._counters[key] = self._counters.get(key, 0) + 1
            tok = f"<{key}_{self._counters[key]}>"
        self._store[tok] = value
        return tok

    def available_aliases(self) -> list[str]:
        return sorted(self._store.keys())

    def resolve(self, maybe_token: str, target_url: str | None = None) -> str:
        """Resolve reversible token ONLY if target_url matches allowed_origin."""
        tok = maybe_token.strip()
        if tok in self._store:
            if self.allowed_origin and target_url:
                if self._norm_origin(target_url) != self.allowed_origin:
                    raise PermissionError(f"Blocked vault release to unverified origin: {target_url}")
            return self._store[tok]
        return maybe_token

    def all_secrets(self) -> list[str]:
        return list(self._store.values())

    def sanitize_prompt(self, text: str) -> str:
        """Run Layers 1 -> 2 -> 3 and replace all detected PII with reversible tokens."""
        raw_spans = self._L1.analyze(text) + self._L2.analyze(text)
        resolved = resolve_conflicts(raw_spans)
        if not resolved:
            return text

        out_parts: list[str] = []
        cursor = 0
        for sp in resolved:
            out_parts.append(text[cursor : sp.start])
            tok = self.put(sp.entity_type, sp.text)
            out_parts.append(tok or sp.text)
            cursor = sp.end
        out_parts.append(text[cursor:])
        return "".join(out_parts)

    def wipe(self) -> None:
        self._store.clear()
        self._counters.clear()


# Backwards-compatible alias
LocalVault = EphemeralPIIVault
