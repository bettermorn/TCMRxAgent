"""文本嵌入。

默认：本地哈希 n-gram 嵌入（对中文字/二元/三元组做特征哈希，L2 归一化）——零依赖、可复现，
对于术语密集的古籍文本检索效果可用。生产建议切换 provider=openai（任何 OpenAI 兼容的
嵌入服务，如 bge-m3），只需要改配置，替换点即 embed()。
"""
from __future__ import annotations

import hashlib
import math
import re
from typing import Sequence

import numpy as np

from .config import get_settings

_CJK = re.compile(r"[\u4e00-\u9fff]")
_TOKEN = re.compile(r"[\u4e00-\u9fff]|[A-Za-z0-9]+")


def _tokens(text: str) -> list[str]:
    chars = _TOKEN.findall(text)
    toks: list[str] = list(chars)
    for n in (2, 3):
        for i in range(len(chars) - n + 1):
            seg = chars[i:i + n]
            if sum(1 for c in seg if _CJK.fullmatch(c)) >= 2:
                toks.append("".join(seg))
    return toks


def _hash_embed(text: str, dim: int) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    for tok in _tokens(text):
        h = hashlib.md5(tok.encode("utf-8")).digest()
        idx = int.from_bytes(h[:4], "little") % dim
        sign = 1.0 if h[4] & 1 else -1.0
        w = 1.0 + 0.5 * (len(tok) - 1)      # 更长的 n-gram 权重更高
        v[idx] += sign * w
    # sublinear tf
    v = np.sign(v) * np.log1p(np.abs(v))
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def _remote_embed(texts: Sequence[str]) -> list[list[float]]:
    from openai import OpenAI

    s = get_settings()
    client = OpenAI(api_key=s.embedding_api_key or s.llm_api_key, base_url=s.embedding_base_url or s.llm_base_url)
    out: list[list[float]] = []
    for i in range(0, len(texts), 64):
        resp = client.embeddings.create(model=s.embedding_model, input=list(texts[i:i + 64]))
        out.extend(d.embedding for d in resp.data)
    return out


def embed(texts: Sequence[str]) -> list[list[float]]:
    s = get_settings()
    if s.embedding_provider == "openai":
        try:
            vecs = _remote_embed(texts)
            if vecs and len(vecs[0]) == s.embedding_dim:
                return vecs
        except Exception:
            pass  # 失败回退本地嵌入（注意：混用会降低一致性，生产应固定一种）
    return [_hash_embed(t, s.embedding_dim).tolist() for t in texts]


def embed_one(text: str) -> list[float]:
    return embed([text])[0]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(x * x for x in b)) or 1.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)
