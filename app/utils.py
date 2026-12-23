import hashlib
import json
import re

_PLACEHOLDER_RE = re.compile(r"^\$\{\s*\w+\s*\}$")
_WHITESPACE_RE = re.compile(r"\s+")
_LABEL_ONLY = re.compile(r"(?:[（(]\s*([a-zA-Z])\s*[)）]|([a-zA-Z])[.．、:：)）])")
_OPTION_PREFIX_RE = re.compile(
    r"^\s*(?:[\(（]\s*([A-Za-z])\s*[\)）]|([A-Za-z])\s*[\.\、．\)\）:：\s])\s*(.+)$"
)

_TYPE_MAP: dict[str, str] = {
    "single": "single",
    "1": "single",
    "单选": "single",
    "单选题": "single",
    "单项选择题": "single",
    "multiple": "multiple",
    "2": "multiple",
    "多选": "multiple",
    "多选题": "multiple",
    "多项选择题": "multiple",
    "judgement": "judgement",
    "judgment": "judgement",
    "3": "judgement",
    "判断": "judgement",
    "判断题": "judgement",
    "是非题": "judgement",
    "completion": "completion",
    "4": "completion",
    "填空": "completion",
    "填空题": "completion",
    "short_answer": "short_answer",
    "简答": "short_answer",
    "简答题": "short_answer",
    "问答": "short_answer",
    "问答题": "short_answer",
}


def normalize(text: str | None) -> str:
    """Strip whitespace and clear unreplaced OCS placeholders like ${options}."""
    if text is None:
        return ""
    cleaned = str(text).strip()
    if _PLACEHOLDER_RE.match(cleaned):
        return ""
    return cleaned


def normalize_type(qtype: str | int | None) -> str:
    """Normalize OCS question type (string, numeric code, or Chinese label)."""
    if qtype is None:
        return ""
    raw = normalize(str(qtype)).lower()
    if not raw or raw == "0":
        return ""
    return _TYPE_MAP.get(raw, raw)


def normalize_options(options: str | list[str] | None) -> str:
    """Normalize options from string or list[str] into a clean newline-separated string."""
    if options is None:
        return ""
    if isinstance(options, list):
        lines = [normalize(item) for item in options]
        return "\n".join(line for line in lines if line)
    cleaned = normalize(options)
    if not cleaned:
        return ""
    lines = [line.strip() for line in cleaned.replace("\r\n", "\n").split("\n")]
    return "\n".join(line for line in lines if line)


_DATA_URL_SPLIT_RE = re.compile(r"(?=data:image/[^;]+;base64,)")


def normalize_images(images: list[str] | str | None) -> list[str]:
    """Normalize OCS v2 `images` field into a clean list of image data URLs or URLs.

    Handles both proper JSON arrays (from `{ handler: 'return (env) => env.images' }`)
    and comma-joined strings (if someone used string placeholder '${images}').
    """
    if not images:
        return []
    raw_list: list[str] = []
    if isinstance(images, list):
        raw_list = [normalize(item) for item in images]
    elif isinstance(images, str):
        cleaned = normalize(images)
        if not cleaned:
            return []
        if "data:image/" in cleaned:
            # Split cleanly right before each `data:image/...;base64,` and trim trailing commas
            parts = _DATA_URL_SPLIT_RE.split(cleaned)
            raw_list = [p.strip().rstrip(",") for p in parts if p.strip()]
        else:
            raw_list = [p.strip() for p in cleaned.split(",") if p.strip()]

    result: list[str] = []
    for item in raw_list:
        if not item:
            continue
        if item.startswith(("data:image/", "http://", "https://")):
            result.append(item)
    return result


def parse_options(options: str | list[str] | None) -> list[str]:
    """Split normalized options into a list of non-empty option strings."""
    norm = normalize_options(options)
    if not norm:
        return []
    lines = norm.splitlines()
    result = []
    i = 0
    while i < len(lines):
        label = _LABEL_ONLY.fullmatch(lines[i])
        if label and i + 1 < len(lines) and not _LABEL_ONLY.fullmatch(lines[i + 1]):
            letter = (label[1] or label[2]).upper()
            result.append(f"{letter}. {lines[i + 1]}")
            i += 2
        else:
            result.append(lines[i])
            i += 1
    return result


def strip_option_prefix(opt: str) -> str:
    """Strip leading option label like 'A.', 'A、', '(A)' and return pure option text."""
    m = _OPTION_PREFIX_RE.match(opt.strip())
    if m:
        return m.group(3).strip()
    return opt.strip()


def extract_option_map(options: str | list[str] | None) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """Build canonical (letter, pure_text) pairs and a letter -> pure_text lookup map.

    Supports both prefixed options ('A. 北京') and plain options ('北京').
    """
    raw_opts = parse_options(options)
    labeled: list[tuple[str, str]] = []
    letter_map: dict[str, str] = {}

    for idx, raw in enumerate(raw_opts):
        m = _OPTION_PREFIX_RE.match(raw)
        if m:
            letter = (m.group(1) or m.group(2)).upper()
            text = m.group(3).strip()
        else:
            letter = chr(ord("A") + idx) if idx < 26 else str(idx + 1)
            text = raw.strip()

        # Avoid duplicate keys if malformed input repeats a letter
        if letter in letter_map:
            letter = chr(ord("A") + idx) if idx < 26 else str(idx + 1)

        labeled.append((letter, text))
        letter_map[letter] = text

    return labeled, letter_map


def compute_fingerprint(title: str, qtype: str, options: str, *,
                        images: list[str] | None = None, suggestion_title: str = "",
                        suggestion_options: str = "") -> str:
    """Compute an order-insensitive SHA-256 fingerprint for caching.

    Sorting pure option texts ensures shuffled options on different accounts
    still hit the same cache entry when answers are stored as option text.
    """
    norm_title = _WHITESPACE_RE.sub(" ", normalize(title))
    norm_type = normalize_type(qtype)
    pure_opts = sorted(strip_option_prefix(o) for o in parse_options(options))
    if images:
        # Preserve image order and the association between placeholders and options.
        digests = [hashlib.sha256(img.encode()).hexdigest() for img in images]
        payload = [norm_title, norm_type, options, suggestion_title, suggestion_options, digests]
        raw = "vision:" + json.dumps(payload, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
    raw = f"{norm_title}|{norm_type}|{'||'.join(pure_opts)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def legacy_split_key(title: str, qtype: str, options: str) -> str | None:
    """Recover old text-only OCS keys where each A. label was counted as an option."""
    labels, _ = extract_option_map(options)
    if not labels or len(labels) > 26:
        return None
    parts = [f"{chr(65 + i)}." for i in range(len(labels))]
    parts.extend(strip_option_prefix(text) for _, text in labels)
    title = _WHITESPACE_RE.sub(" ", normalize(title))
    raw = f"{title}|{normalize_type(qtype)}|{'||'.join(sorted(parts))}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_options_hash(options: str) -> str:
    pure_opts = sorted(strip_option_prefix(o) for o in parse_options(options))
    return hashlib.sha256("||".join(pure_opts).encode("utf-8")).hexdigest()
