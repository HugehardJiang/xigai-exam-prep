#!/usr/bin/env python3
"""Parse study PDFs from a zip archive and pack them into an encrypted vault JSON.

Usage:
  python scripts/pack_vault.py --zip <path.zip> --out src/data/vault.enc.json \
      --questions scripts/vault_questions.local.json \
      --telemetry-out public/data/vault_telemetry_catalog.json

Passcode is read from --passcode or the VAULT_PASSCODE environment variable.
Never hardcode or commit the passcode or plaintext output.
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import gzip
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys
import zipfile

try:
    import pymupdf
except ImportError as exc:  # pragma: no cover
    raise SystemExit("pymupdf is required to run pack_vault.py") from exc


# ---------------------------------------------------------------------------
# Pure-Python AES-256-CTR (FIPS-197) + PBKDF2-HMAC-SHA256 + Encrypt-then-MAC
# ---------------------------------------------------------------------------

_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else (a << 1)


def _aes256_key_schedule(key: bytes) -> list[list[int]]:
    if len(key) != 32:
        raise ValueError("AES-256 requires a 32-byte key")
    w: list[list[int]] = [[key[4 * i + j] for j in range(4)] for i in range(8)]
    for i in range(8, 60):
        temp = list(w[i - 1])
        if i % 8 == 0:
            temp = [_SBOX[temp[1]] ^ _RCON[i // 8 - 1], _SBOX[temp[2]], _SBOX[temp[3]], _SBOX[temp[0]]]
        elif i % 8 == 4:
            temp = [_SBOX[b] for b in temp]
        w.append([w[i - 8][j] ^ temp[j] for j in range(4)])
    return [sum(w[4 * r : 4 * (r + 1)], []) for r in range(15)]


def _aes256_encrypt_block(round_keys: list[list[int]], block: bytes) -> bytes:
    s = [block[i] ^ round_keys[0][i] for i in range(16)]
    for rnd in range(1, 15):
        s = [_SBOX[b] for b in s]
        s = [
            s[0], s[5], s[10], s[15],
            s[4], s[9], s[14], s[3],
            s[8], s[13], s[2], s[7],
            s[12], s[1], s[6], s[11],
        ]
        if rnd < 14:
            for c in range(4):
                i = 4 * c
                a0, a1, a2, a3 = s[i], s[i + 1], s[i + 2], s[i + 3]
                t = a0 ^ a1 ^ a2 ^ a3
                s[i] ^= t ^ _xtime(a0 ^ a1)
                s[i + 1] ^= t ^ _xtime(a1 ^ a2)
                s[i + 2] ^= t ^ _xtime(a2 ^ a3)
                s[i + 3] ^= t ^ _xtime(a3 ^ a0)
        rk = round_keys[rnd]
        s = [s[i] ^ rk[i] for i in range(16)]
    return bytes(s)


def aes256_ctr_crypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    """Encrypt/decrypt with AES-256-CTR (64-bit big-endian counter in bytes 8..15)."""
    if len(iv) != 16:
        raise ValueError("IV must be 16 bytes")
    round_keys = _aes256_key_schedule(key)
    counter = bytearray(iv)
    out = bytearray(len(data))
    for offset in range(0, len(data), 16):
        ks = _aes256_encrypt_block(round_keys, bytes(counter))
        chunk = data[offset : offset + 16]
        for j, b in enumerate(chunk):
            out[offset + j] = b ^ ks[j]
        for idx in range(15, 7, -1):
            counter[idx] = (counter[idx] + 1) & 0xFF
            if counter[idx] != 0:
                break
    return bytes(out)


def encrypt_vault_payload(payload: dict, passcode: str, iterations: int = 100_000) -> dict:
    raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    compressed = gzip.compress(raw_json, compresslevel=9, mtime=0)
    salt = secrets.token_bytes(16)
    iv = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", passcode.encode("utf-8"), salt, iterations, dklen=64)
    enc_key, mac_key = dk[:32], dk[32:]
    ct = aes256_ctr_crypt(enc_key, iv, compressed)
    mac = hmac.new(mac_key, iv + ct, "sha256").digest()
    return {
        "v": 1,
        "alg": "PBKDF2-SHA256/AES-256-CTR+HMAC-SHA256",
        "enc": "gzip",
        "iter": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "mac": base64.b64encode(mac).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }


# ---------------------------------------------------------------------------
# PDF extraction helpers
# ---------------------------------------------------------------------------

SELLER_HEADER_RE = re.compile(
    r"思政有困难|戴旭昊|mengyangxiaoyue|2297868122|3819202725|为我投票|"
    r"专业思政代写|夹带太多私货|支持正版|认准正品|版权所有严禁私自转发打印|"
    r"MoMoFish|momofish|20¥|15¥|10¥|打包=一份",
    re.IGNORECASE,
)
PURE_PAGE_NUM_RE = re.compile(r"^\d{1,2}$")
PUA_BULLET_RE = re.compile(r"[\ue000-\uf8ff\ufe0e\ufe0f\u2b06]")

WATERMARK_FORBIDDEN_SUBSTRINGS = (
    "思政有困难",
    "戴旭昊",
    "mengyangxiaoyue",
    "2297868122",
    "3819202725",
    "为我投票",
    "代写",
    "夹带太多私货",
    "momofish",
    "20¥",
    "15¥",
    "10¥",
)


def clean_pdf_glyphs(text: str) -> str:
    text = text.replace("\uf022", "→")
    return PUA_BULLET_RE.sub("", text)


def decode_zip_filename(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("utf-8")
    except UnicodeDecodeError:
        return info.filename.encode("cp437").decode("gbk", errors="replace")


def is_noise_header_line(text: str, y0: float, page_height: float) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if SELLER_HEADER_RE.search(stripped):
        return True
    if y0 < page_height * 0.12 and PURE_PAGE_NUM_RE.match(stripped):
        return True
    return False


def coalesce_runs(runs: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for run in runs:
        t = run.get("t", "")
        if not t:
            continue
        k = run.get("k")
        if merged and merged[-1].get("k") == k:
            merged[-1]["t"] += t
        else:
            item = {"t": t}
            if k:
                item["k"] = k
            merged.append(item)
    return merged


def extract_page_lines(
    page: pymupdf.Page, *, detect_blue: bool = False, detect_red: bool = False
) -> list[dict]:
    """Return logical visual lines with styled runs and bounding-box geometry."""
    flags = pymupdf.TEXTFLAGS_DICT | getattr(pymupdf, "TEXT_COLLECT_STYLES", 0)
    data = page.get_text("dict", flags=flags)
    width = float(page.rect.width)
    height = float(page.rect.height)
    raw_lines: list[dict] = []
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            x0, y0, x1, y1 = (float(v) for v in line["bbox"])
            runs: list[dict] = []
            max_size = 0.0
            for span in line.get("spans", []):
                txt = clean_pdf_glyphs(span.get("text", ""))
                if not txt:
                    continue
                max_size = max(max_size, float(span.get("size", 10.0)))
                color = int(span.get("color", 0))
                cf = int(span.get("char_flags", 0))
                sf = int(span.get("flags", 0))
                is_bold = bool(cf & 32) or bool(sf & 16)
                if detect_red and color == 0xFF0000:
                    k = "red"
                elif detect_blue and color in (0x0070C0, 0x0000FF):
                    k = "blue"
                elif color == 0x7F7F7F:
                    k = "g"
                elif is_bold:
                    k = "b"
                else:
                    k = None
                entry = {"t": txt}
                if k:
                    entry["k"] = k
                runs.append(entry)
            runs = coalesce_runs(runs)
            plain = "".join(r["t"] for r in runs).strip()
            if is_noise_header_line(plain, y0, height):
                continue
            raw_lines.append(
                {
                    "x0": x0,
                    "y0": y0,
                    "x1": x1,
                    "y1": y1,
                    "page_width": width,
                    "size": max_size,
                    "runs": runs,
                    "text": plain,
                }
            )

    # Merge same-baseline adjacent fragments (e.g. "第五讲" + "以新发展理念引领高质量发展")
    merged: list[dict] = []
    for ln in raw_lines:
        if (
            merged
            and abs(ln["y0"] - merged[-1]["y0"]) < 3.5
            and -4.0 <= (ln["x0"] - merged[-1]["x1"]) <= 21.0
        ):
            prev = merged[-1]
            prev["runs"] = join_run_lists(prev["runs"], ln["runs"])
            prev["text"] = "".join(r["t"] for r in prev["runs"]).strip()
            prev["x1"] = max(prev["x1"], ln["x1"])
            prev["y1"] = max(prev["y1"], ln["y1"])
            prev["size"] = max(prev["size"], ln["size"])
        else:
            merged.append(ln)
    return merged


def join_run_lists(prev_runs: list[dict], next_runs: list[dict]) -> list[dict]:
    if not prev_runs:
        return coalesce_runs(next_runs)
    if not next_runs:
        return prev_runs
    prev_tail = prev_runs[-1]["t"]
    next_head = next_runs[0]["t"]
    need_space = bool(
        prev_tail
        and next_head
        and prev_tail[-1].isascii()
        and prev_tail[-1].isalnum()
        and next_head[0].isascii()
        and next_head[0].isalnum()
    )
    combined = [dict(r) for r in prev_runs]
    if need_space:
        combined.append({"t": " ", **({"k": next_runs[0]["k"]} if "k" in next_runs[0] else {})})
    combined.extend(dict(r) for r in next_runs)
    return coalesce_runs(combined)


# ---------------------------------------------------------------------------
# 1. 70h速通习概.pdf
# ---------------------------------------------------------------------------

GUIDE_NOISE_RE = re.compile(
    r"(15¥|10¥|20¥|打包=一份|附赠分章节题库|非原创，市面几乎所有题|集市网站开源|当然也可以问我|momofish)",
    re.IGNORECASE,
)
GUIDE_BLOCK_HEAD_RE = re.compile(
    r"^(全面版|押题版|题库|补充说明|[一二三四五六]、.+)$"
)


def _clean_guide_line(text: str) -> str:
    text = text.replace("以及momofish 刷题软件", "以及本系统内置刷题模式")
    text = text.replace("以及MoMoFish 刷题软件", "以及本系统内置刷题模式")
    text = re.sub(r"，当然也可以问我，看到一定会回复", "", text)
    return text.strip()


def parse_guide(doc: pymupdf.Document) -> dict:
    raw_lines: list[str] = []
    for page in doc:
        for ln in page.get_text().splitlines():
            t = _clean_guide_line(clean_pdf_glyphs(ln).strip())
            if not t or SELLER_HEADER_RE.search(t) or GUIDE_NOISE_RE.search(t):
                continue
            if t in ("使用指南", "70h 以内速通习概"):
                continue
            raw_lines.append(t)

    blocks: list[dict] = []
    current: dict | None = None
    for line in raw_lines:
        if line.startswith(("全面版——", "押题版——", "题库——", "补充说明：")):
            heading = line.split("——")[0].split("：")[0].strip()
            rest = line[len(heading) :].lstrip("—： ")
            current = {"heading": f"资料说明 · {heading}", "lines": []}
            blocks.append(current)
            if rest:
                current["lines"].append(rest)
            continue
        if re.match(r"^[一二三四五六]、", line):
            current = {"heading": line, "lines": []}
            blocks.append(current)
            continue
        if current is None:
            current = {"heading": "复习建议", "lines": []}
            blocks.append(current)
        if re.match(r"^\d+[.、．]", line) or line.startswith(("据说", "学有余力", "同时建议", "遇到不懂", "希望大家")):
            current["lines"].append(line)
        elif current["lines"] and not current["lines"][-1].endswith(("。", "！", "？")):
            current["lines"][-1] += line
        else:
            current["lines"].append(line)

    return {
        "title": "70h 速通习概 · 冲刺指南",
        "subtitle": "考前 70 小时分阶段规划与押题查漏补缺建议",
        "blocks": blocks,
    }


# ---------------------------------------------------------------------------
# 2. 全面版.pdf (Paragraph Merging + Semantic Cloze Annotation)
# ---------------------------------------------------------------------------

COMP_CHAPTER_RE = re.compile(r"^(导论|第[一二三四五六七八九十]+章)(.*)$")
COMP_SECTION_RE = re.compile(r"^(第[一二三四五六七八九十]+节)(.*)$")
COMP_HEADING_PARA_RE = re.compile(r"^([一二三四五六七八九十]+、|[（(][一二三四五六七八九十]+[)）])")
COMP_PARA_START_RE = re.compile(
    r"^("
    r"[一二三四五六七八九十]+、"
    r"|[（(][一二三四五六七八九十]+[)）]"
    r"|[①②③④⑤⑥⑦⑧⑨⑩⑪⑫]"
    r"|[（(]\d+[)）]"
    r"|\d+[.、．\s]"
    r"|第[一二三四五六七八九十]+[，,：:]"
    r"|注[：:]"
    r"|注意[：:]"
    r"|总结[：:]"
    r"|区别[：:]"
    r"|ps[.：:]"
    r"|Ps[.：:]"
    r")"
)

SIGNPOST_VOCAB_RE = re.compile(
    r"^("
    r".*[：:]"
    r"|研究对象|主要内容|三个基本组成部分|基本方法|理论来源|思想|经济社会|时代产物"
    r"|德国古典哲学|英国古典政治经济学|英法空想社会主义|三大科学发现|19\s*世纪.*"
    r"|含义|分类|特点|特征|内容|意义|作用|原因|条件|依据|原则|方法|表现|本质|实质|形式"
    r"|来源|渊源|根源|阶段|因素|关系|基础|前提|途径|目的|结果|后果|局限性"
    r"|基本特征|基本原则|历史条件|历史形态|历史局限性|方法论原则|重要意义|重要作用"
    r"|突出表现|本质特点|根本原因|根本的原因|直接思想来源|自由竞争阶段|两个因素"
    r"|三种历史形态|三个阶段|三个方面的前提和条件|其结果是|重要特点|基本内容|主要表现"
    r"|积极作用|消极后果|共同特性|根本属性|基本问题|分水岭|试金石|理论品质|社会理想"
    r"|主要矛盾|主要表现在|核心内容|一般原则"
    r")$"
)

BOOK_TITLE_RE = re.compile(r"(《[^》]{2,30}》)")
CLOZE_ANSWER_STOP_WORDS = frozenset({"等", "等等", "包括", "主要包括", "即", "是", "和", "与", "或", "以及"})


def _starts_new_comp_paragraph(line_info: dict, prev_line: dict | None) -> bool:
    txt = line_info["text"]
    if prev_line is None:
        return True
    if COMP_PARA_START_RE.match(txt):
        return True
    if re.match(r"^[\u4e00-\u9fffA-Za-z0-9“”\"（）()]{2,20}[：:]", txt):
        return True
    if all(r.get("k") == "g" for r in line_info["runs"]):
        return True
    prev_txt = prev_line["text"]
    if COMP_HEADING_PARA_RE.match(prev_txt) and len(prev_txt) <= 36:
        return True
    if prev_line["runs"] and prev_line["runs"][-1].get("k") == "g":
        return True
    # Hard line break detection using right-edge x1 geometry (wrapped lines reach >= 0.85 * page_width)
    if prev_line["x1"] < prev_line["page_width"] * 0.85:
        return True
    if line_info["y0"] - prev_line["y1"] > 6.5:
        return True
    return False


def _split_non_empty_clause_to_clozes(text: str) -> list[dict]:
    """Mark concise memorizable phrases inside an answer clause as 'c'."""
    if not text:
        return []
    # Keep surrounding structural prefix/punctuation un-clozed, cloze items separated by 、 / ； / ，
    parts = re.split(r"([、；，,;。：:（）()“”\"])", text)
    out: list[dict] = []
    for part in parts:
        if not part:
            continue
        if len(part) == 1 and part in "、；，,;。：:（）()“”\"":
            out.append({"t": part})
            continue
        stripped = part.strip()
        # Strip leading/trailing dashes or "等"
        if stripped in ("—", "——", "等", "等等"):
            out.append({"t": part})
            continue
        # Only cloze substantive phrases of length 2..28 that aren't stop-words or pure numbers
        if (
            2 <= len(stripped) <= 28
            and stripped not in CLOZE_ANSWER_STOP_WORDS
            and not re.match(r"^[\d\s.%—\-]+$", stripped)
            and not re.match(r"^(主要是|主要包括|表现为|具体表现在|有|包括|即|分为|可分为)$", stripped)
        ):
            leading = part[: len(part) - len(part.lstrip())]
            trailing = part[len(part.rstrip()) :]
            core = stripped
            if core.endswith("等") and len(core) > 3:
                core = core[:-1]
                trailing = "等" + trailing
            if leading:
                out.append({"t": leading})
            out.append({"t": core, "k": "c"})
            if trailing:
                out.append({"t": trailing})
        else:
            out.append({"t": part})
    return out


def _annotate_books_in_plain_run(text: str) -> list[dict]:
    parts = BOOK_TITLE_RE.split(text)
    out: list[dict] = []
    for p in parts:
        if not p:
            continue
        if BOOK_TITLE_RE.fullmatch(p):
            out.append({"t": p, "k": "c"})
        else:
            out.append({"t": p})
    return out


def annotate_comprehensive_clozes(paragraphs: list[list[dict]]) -> list[list[dict]]:
    """Distinguish bold topic signposts ('b') from clozable answers ('bc' / 'c')."""
    annotated: list[list[dict]] = []

    for para in paragraphs:
        plain = "".join(r["t"] for r in para).strip()
        is_heading = bool(COMP_HEADING_PARA_RE.match(plain)) and len(plain) <= 44
        if is_heading or all(r.get("k") == "g" for r in para):
            # Headings and pure gray commentary stay completely visible
            annotated.append(para)
            continue

        # Locate first colon/dash position in plain text for signpost-vs-answer classification
        colon_match = re.search(r"[：:]|——", plain)
        colon_pos = colon_match.start() if colon_match else -1

        # Pass 1: Split dash-joined bold runs like "共同特性—客观实在性" and classify 'b' -> 'b' vs 'bc'
        pass1: list[dict] = []
        cursor = 0
        for idx, run in enumerate(para):
            t = run["t"]
            k = run.get("k")
            run_start = cursor
            cursor += len(t)

            if k != "b":
                pass1.append(dict(run))
                continue

            # Split "共同特性—客观实在性" if an em-dash separates label from answer
            if "—" in t and not t.startswith("—") and not t.endswith("—"):
                left, right = t.split("—", 1)
                if left and right:
                    pass1.append({"t": f"{left}—", "k": "b"})
                    pass1.append({"t": right, "k": "bc"})
                    continue

            next_t = para[idx + 1]["t"] if idx + 1 < len(para) else ""
            stripped = t.strip(" ：:，,。")
            is_before_colon = colon_pos != -1 and run_start < colon_pos and run_start < 28
            followed_by_colon = t.rstrip().endswith(("：", ":")) or next_t.lstrip().startswith(("：", ":"))
            is_signpost_vocab = bool(SIGNPOST_VOCAB_RE.match(stripped))

            if followed_by_colon or is_before_colon or is_signpost_vocab or stripped == "19":
                pass1.append({"t": t, "k": "b"})
            elif 2 <= len(stripped) <= 28:
                pass1.append({"t": t, "k": "bc"})
            else:
                pass1.append({"t": t, "k": "b"})

        # Pass 2: Mark concrete answers after colons / dashes / predicates ONLY when no 'bc' already exists after trigger
        pass2: list[dict] = []
        char_offset = 0

        # Find trigger index after which answer phrases appear
        trigger_pos = -1
        trig_m = re.search(r"(?:[：:]|——|主要包括|包括|分为|可分为|取决于|决定于|在于|本质是|实质是|标志是)", plain)
        if trig_m:
            trigger_pos = trig_m.end()

        has_bc_after_trigger = False
        if trigger_pos != -1:
            pos = 0
            for r in pass1:
                r_end = pos + len(r["t"])
                if r.get("k") == "bc" and r_end > trigger_pos:
                    has_bc_after_trigger = True
                    break
                pos = r_end

        for run in pass1:
            t = run["t"]
            k = run.get("k")
            start = char_offset
            end = char_offset + len(t)
            char_offset = end

            if k is not None:
                pass2.append(run)
                continue

            # If this plain run lies after a colon/definition trigger and wasn't already 'bc'-annotated
            if trigger_pos != -1 and not has_bc_after_trigger and end > trigger_pos:
                if start >= trigger_pos:
                    pass2.extend(_split_non_empty_clause_to_clozes(t))
                else:
                    split_at = trigger_pos - start
                    head, tail = t[:split_at], t[split_at:]
                    pass2.extend(_annotate_books_in_plain_run(head))
                    pass2.extend(_split_non_empty_clause_to_clozes(tail))
            else:
                pass2.extend(_annotate_books_in_plain_run(t))

        annotated.append(coalesce_runs(pass2))

    return annotated


def parse_comprehensive(doc: pymupdf.Document) -> list[dict]:
    chapters: list[dict] = []
    cur_ch: dict | None = None
    cur_sec: dict | None = None
    prev_line: dict | None = None

    for page_idx in range(1, len(doc)):  # Skip page 0 (TOC)
        lines = extract_page_lines(doc[page_idx], detect_blue=False)
        for line in lines:
            txt = line["text"]
            ch_m = COMP_CHAPTER_RE.match(txt)
            if ch_m and (txt == "导论" or len(txt) <= 45):
                ch_id = f"comp-ch-{len(chapters) + 1}"
                cur_ch = {"id": ch_id, "title": txt.strip(), "sections": []}
                chapters.append(cur_ch)
                cur_sec = None
                prev_line = None
                continue

            sec_m = COMP_SECTION_RE.match(txt)
            if sec_m and cur_ch is not None and len(txt) <= 55:
                sec_id = f"{cur_ch['id']}-sec-{len(cur_ch['sections']) + 1}"
                cur_sec = {"id": sec_id, "title": txt, "paragraphs": []}
                cur_ch["sections"].append(cur_sec)
                prev_line = None
                continue

            if cur_ch is None:
                continue

            if cur_sec is None:
                sec_id = f"{cur_ch['id']}-sec-1"
                cur_sec = {"id": sec_id, "title": "核心内容", "paragraphs": []}
                cur_ch["sections"].append(cur_sec)

            if not cur_sec["paragraphs"] or _starts_new_comp_paragraph(line, prev_line):
                cur_sec["paragraphs"].append(line["runs"])
            else:
                cur_sec["paragraphs"][-1] = join_run_lists(cur_sec["paragraphs"][-1], line["runs"])
            prev_line = line

    for ch in chapters:
        for sec in ch["sections"]:
            sec["paragraphs"] = annotate_comprehensive_clozes(sec["paragraphs"])

    return chapters


# ---------------------------------------------------------------------------
# 3. 旧教材-押题版.pdf
# ---------------------------------------------------------------------------

PRED_LECTURE_RE = re.compile(r"^(第[一二三四五六七八九十]+讲)\s*(.*)$")
PRED_MAJOR_RE = re.compile(r"^([一二三四五六七八九十]+)[、.．]\s*(.+)$")
PRED_SUB_TOPIC_RE = re.compile(r"^[（(]([一二三四五六七八九十]+)[)）]\s*(.+)$")
PRED_SUB_START_RE = re.compile(
    r"^("
    r"\d+[.、．)）]"
    r"|[①②③④⑤⑥⑦⑧⑨⑩]"
    r"|[（(]\d+[)）]"
    r"|[a-zA-Z][)）.]"
    r"|十[一二三四五六七八九]?个"
    r"|四个|三个|两个|五个|六个"
    r"|初次分配|再分配|三次分配"
    r"|系统治理|综合治理|依法治理|源头治理"
    r"|维护政治安全|维护国土安全|维护经济安全|维护社会安全|维护网络安全|维护外部安全"
    r"|黑天鹅|灰犀牛"
    r"|选人[：:]|议事[：:]|定策[：:]|用权[：:]"
    r"|行动理念|行为主体|行动取向"
    r"|中国特色社会主义文化|哲学方面|经济学方面|科学社会主义方面"
    r"|推进社会主义现代化"
    r")"
)

LECTURE_CANONICAL: dict[str, tuple[int, str]] = {
    "第一讲": (1, "马克思主义中国化的新飞跃"),
    "第二讲": (2, "坚持和发展中国特色社会主义的总任务"),
    "第三讲": (3, "坚持党的领导"),
    "第四讲": (4, "坚持以人民为中心"),
    "第五讲": (5, "以新发展理念引领高质量发展"),
    "第七讲": (7, "发展全过程人民民主"),
    "第八讲": (8, "全面依法治国"),
    "第九讲": (9, "建设社会主义文化强国"),
    "第十讲": (10, "加强以民生为重点的社会建设"),
    "第十三讲": (13, "全面贯彻落实总体国家安全观"),
    "第十七讲": (17, "全面从严治党"),
}

TRAILING_QNUM_RE = re.compile(
    r"(?<!\d)"
    r"(\d{1,3}(?:\s*[-—/、]\s*\d{1,3})*)"
    r"\s*(?:[（(]?(?:全选|三选|四选|选三个|帽子题|对应|三个体现|五个特征|这句话全选|选这些|可能是一整个|当心二合一|三个标题|标题四个|所有制结构|收入分配制度|三次分配|两个维护)[)）]?)?\s*$"
)
UNIT_AFTER_NUM_RE = re.compile(r"^(?:\s*(?:年|月|日|世纪|大|%|％|亿|万|步|个|．|\.|、|[)）]))")
COLORED_QNUM_RE = re.compile(r"(?<![\d(（.])(\d{1,3}(?:\s*[-—/、]\s*\d{1,3})*)(?!\d)")


def _extract_tips_from_colored_text(text: str, kind: str) -> tuple[str, list[str]]:
    """Strip raw question numbers from red/blue spans and convert to clean tips."""
    label = "单选押题" if kind == "red" else "多选押题"
    tips: list[str] = []

    def _add_nums(num_expr: str) -> None:
        for m in re.finditer(r"\d{1,3}", num_expr):
            val = int(m.group(0))
            if 1 <= val <= 310:
                tag = f"{label} #{val}"
                if tag not in tips:
                    tips.append(tag)

    # First handle trailing question numbers with optional editorial hint ("242-245", "165 全选", "87 88 三个层面的对应")
    cleaned = text
    m = TRAILING_QNUM_RE.search(cleaned)
    if m:
        num_str = m.group(1)
        prefix = cleaned[: m.start(1)]
        if not re.search(r"(?:20|19)$", prefix) and not re.match(r"^\d{4}$", num_str.strip()):
            _add_nums(num_str)
            tail = cleaned[m.end(1) :].strip("（）() ")
            cleaned = cleaned[: m.start(1)].rstrip(" （(")
            if tail and not tail.isdigit():
                cleaned = f"{cleaned}（{tail}）" if cleaned else f"（{tail}）"

    # Then strip any mid-span question numbers (1..310) that are not 4-digit years or unit-bound numbers
    out_parts: list[str] = []
    pos = 0
    for qm in COLORED_QNUM_RE.finditer(cleaned):
        start, end = qm.span(1)
        after = cleaned[end:]
        before = cleaned[:start]
        if UNIT_AFTER_NUM_RE.match(after):
            continue
        # Preserve "(1)" / "1." list numbering if a closing paren/dot follows a single digit
        raw_expr = qm.group(1)
        # Verify every component is in 1..310
        nums = [int(x) for x in re.findall(r"\d+", raw_expr)]
        if not nums or any(n < 1 or n > 310 for n in nums):
            continue
        # Skip if preceded by opening paren like "(99-111" only after handling the paren cleanly
        out_parts.append(cleaned[pos:start].rstrip("（(") if before.endswith(("(", "（")) and (end == len(cleaned) or cleaned[end : end + 1] in ("", " ", ")", "）")) else cleaned[pos:start])
        _add_nums(raw_expr)
        pos = end
    out_parts.append(cleaned[pos:])
    cleaned = "".join(out_parts)
    # Clean dangling empty parens or leftover spaces around punctuation
    cleaned = re.sub(r"[（(]\s*[)）]", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned, tips


def _clean_runs_and_collect_tips(runs: list[dict]) -> tuple[list[dict], list[str]]:
    coalesced = coalesce_runs(runs)
    out: list[dict] = []
    tips: list[str] = []
    for run in coalesced:
        k = run.get("k")
        t = run["t"]
        if k in ("red", "blue"):
            cleaned_t, run_tips = _extract_tips_from_colored_text(t, k)
            for tp in run_tips:
                if tp not in tips:
                    tips.append(tp)
            if cleaned_t.strip():
                out.append({"t": cleaned_t, "k": k})
        else:
            # Strip trailing standalone editorial question numbers in black text after closing paren/quote
            cleaned_t = re.sub(r"^\s*\d{1,3}\s*$", "", t)
            if cleaned_t:
                out.append({"t": cleaned_t, **({"k": k} if k else {})})
    return coalesce_runs(out), tips


def _reorder_page_columns(lines: list[dict]) -> list[dict]:
    """Reorder interleaved two-column or multi-column table lines on a page."""
    if not lines:
        return lines
    out: list[dict] = []
    i = 0
    n = len(lines)
    while i < n:
        # Detect interleaved 2-column bands (e.g., x0 < 150 alternating with x0 >= 250 on close y)
        if lines[i]["x0"] < 200 and i + 1 < n and lines[i + 1]["x0"] >= 260 and abs(lines[i + 1]["y0"] - lines[i]["y0"]) < 12:
            left_col: list[dict] = []
            right_col: list[dict] = []
            j = i
            last_y = lines[i]["y0"]
            while j < n and (lines[j]["y0"] - last_y) <= 22.0:
                ln = lines[j]
                if ln["x0"] >= 260:
                    right_col.append(ln)
                else:
                    left_col.append(ln)
                last_y = max(last_y, ln["y0"])
                j += 1
            out.extend(left_col)
            out.extend(right_col)
            i = j
            continue
        out.append(lines[i])
        i += 1
    return out


def parse_predicted(doc: pymupdf.Document) -> list[dict]:
    chapters: list[dict] = []
    cur_ch: dict | None = None
    cur_major_title = ""
    cur_item: dict | None = None
    prev_line: dict | None = None

    def _new_item(title: str, tips: list[str] | None = None, *, is_sub: bool = False) -> dict:
        assert cur_ch is not None
        num = len(cur_ch["items"]) + 1
        item = {
            "id": f"{cur_ch['id']}-item-{num}",
            "number": num,
            "title": title,
            "tips": list(tips or []),
            "paragraphs": [],
            "_is_sub": is_sub,
            "_has_colored_title": False,
            "_title_runs": [],
            "_major_title": cur_major_title,
        }
        cur_ch["items"].append(item)
        return item

    for page in doc:
        lines = _reorder_page_columns(extract_page_lines(page, detect_blue=True, detect_red=True))
        for line in lines:
            raw_runs = coalesce_runs(line["runs"])
            txt = "".join(r["t"] for r in raw_runs).strip()
            if not txt:
                continue

            lec_m = PRED_LECTURE_RE.match(txt)
            if lec_m:
                lec_key = lec_m.group(1)
                lec_num, default_sub = LECTURE_CANONICAL.get(lec_key, (len(chapters) + 1, ""))
                clean_runs, lec_tips = _clean_runs_and_collect_tips(raw_runs)
                full_lec_txt = "".join(r["t"] for r in clean_runs).strip()
                sub_m = PRED_LECTURE_RE.match(full_lec_txt)
                sub = sub_m.group(2).strip() if sub_m and sub_m.group(2).strip() else default_sub
                cur_ch = {
                    "id": f"pred-ch-{lec_num}",
                    "title": lec_key,
                    "subtitle": sub,
                    "_order": lec_num,
                    "_pending_tips": lec_tips,
                    "items": [],
                }
                chapters.append(cur_ch)
                cur_major_title = ""
                cur_item = None
                prev_line = None
                continue

            if cur_ch is None:
                continue

            clean_heading_runs, heading_tips = _clean_runs_and_collect_tips(raw_runs)
            clean_heading_txt = "".join(r["t"] for r in clean_heading_runs).strip()

            # Major subtopic: "一、...", "二、..."
            maj_m = PRED_MAJOR_RE.match(clean_heading_txt)
            is_inner_short = (
                cur_ch["id"] == "pred-ch-3"
                and maj_m
                and len(clean_heading_txt) <= 14
                and clean_heading_txt.startswith(("一、", "二、"))
            )
            if maj_m and not is_inner_short:
                cur_major_title = clean_heading_txt
                cur_item = _new_item(cur_major_title, heading_tips, is_sub=False)
                if any(r.get("k") in ("red", "blue") for r in clean_heading_runs):
                    cur_item["_has_colored_title"] = True
                    cur_item["_title_runs"] = clean_heading_runs
                prev_line = None
                continue

            # Subtopic: "（一）...", "(一)..."
            sub_m = PRED_SUB_TOPIC_RE.match(clean_heading_txt)
            is_era_question_bullet = (
                cur_ch["id"] == "pred-ch-1"
                and cur_item is not None
                and cur_item["title"].startswith("二、")
                and bool(cur_item["paragraphs"])
                and "三个重大时代课题" in "".join(r["t"] for r in cur_item["paragraphs"][0])
                and all(r.get("k") == "blue" for r in clean_heading_runs)
            )
            if sub_m and not is_era_question_bullet:
                if (
                    cur_item is not None
                    and not cur_item["paragraphs"]
                    and cur_item["title"] == cur_major_title
                    and not cur_item["_has_colored_title"]
                ):
                    cur_item["title"] = (
                        f"{cur_major_title} · {clean_heading_txt}" if cur_major_title else clean_heading_txt
                    )
                    for tp in heading_tips:
                        if tp not in cur_item["tips"]:
                            cur_item["tips"].append(tp)
                    if any(r.get("k") in ("red", "blue") for r in clean_heading_runs):
                        cur_item["_has_colored_title"] = True
                        cur_item["_title_runs"] = clean_heading_runs
                    prev_line = None
                    continue
                full_title = (
                    f"{cur_major_title} · {clean_heading_txt}" if cur_major_title else clean_heading_txt
                )
                cur_item = _new_item(full_title, heading_tips, is_sub=True)
                if any(r.get("k") in ("red", "blue") for r in clean_heading_runs):
                    cur_item["_has_colored_title"] = True
                cur_item["_title_runs"] = clean_heading_runs
                prev_line = None
                continue

            # Lecture intro lines before first "一、"
            if cur_item is None:
                intro_tips = [*cur_ch.pop("_pending_tips", [])]
                cur_item = _new_item(f"{cur_ch['subtitle']} · 核心总览", intro_tips, is_sub=False)
                cur_item["paragraphs"].append(raw_runs)
                prev_line = line
                continue

            # Determine paragraph continuation using raw_runs BEFORE stripping numbers (preserves "到21 世纪")
            same_col_wrap = (
                prev_line is not None
                and abs(line["x0"] - prev_line["x0"]) <= 18.0
                and 0 < (line["y0"] - prev_line["y0"]) <= 18.0
                and (
                    prev_line["x1"] >= prev_line["page_width"] * 0.80
                    or (prev_line["x0"] >= 180 and prev_line["x1"] - prev_line["x0"] >= 85)
                )
            )
            should_new = (
                not cur_item["paragraphs"]
                or prev_line is None
                or bool(PRED_SUB_START_RE.match(txt))
                or txt.startswith(("——", "—"))
                or (abs(line["x0"] - prev_line["x0"]) > 40.0)
                or (line["y0"] < prev_line["y0"] - 2.0)
                or (line["y0"] - prev_line["y1"] > 6.5)
                or not same_col_wrap
            )
            if should_new:
                cur_item["paragraphs"].append(raw_runs)
            else:
                cur_item["paragraphs"][-1] = join_run_lists(cur_item["paragraphs"][-1], raw_runs)
            prev_line = line

    # Post-process paragraphs (extract tips AFTER line-wrap joining), fold bare sub-headings cleanly
    cleaned_chapters: list[dict] = []
    for ch in sorted(chapters, key=lambda c: c.pop("_order", 999)):
        ch.pop("_pending_tips", None)
        # First clean tips from all joined paragraphs in every item
        for it in ch["items"]:
            cleaned_paras: list[list[dict]] = []
            for p in it["paragraphs"]:
                cp, p_tips = _clean_runs_and_collect_tips(p)
                for tp in p_tips:
                    if tp not in it["tips"]:
                        it["tips"].append(tp)
                if cp and "".join(r["t"] for r in cp).strip():
                    cleaned_paras.append(cp)
            it["paragraphs"] = cleaned_paras

        # Fold bare-title sub-items (0 body paragraphs) & zero-point subtitle-only "一、" stubs cleanly
        merged_items: list[dict] = []
        raw_items = ch["items"]
        i = 0
        while i < len(raw_items):
            it = raw_items[i]
            has_body = len(it["paragraphs"]) > 0
            has_colored_body = any(r.get("k") in ("red", "blue") for p in it["paragraphs"] for r in p)
            is_subtitle_stub = (
                not has_colored_body
                and not it["_has_colored_title"]
                and not it["tips"]
                and len(it["paragraphs"]) <= 1
                and not it["_is_sub"]
                and i + 1 < len(raw_items)
                and raw_items[i + 1]["title"].startswith(it["title"] + " · ")
            )
            if is_subtitle_stub:
                if it["paragraphs"]:
                    raw_items[i + 1]["paragraphs"] = [*it["paragraphs"], *raw_items[i + 1]["paragraphs"]]
                i += 1
                continue

            if not has_body:
                if it["_is_sub"] and merged_items and merged_items[-1]["_major_title"] == it["_major_title"]:
                    # Fold bare sub-heading like "(二) 加强..." back into its parent item with its styled runs + tips
                    runs_to_add = it["_title_runs"] if it["_title_runs"] else [{"t": it["title"].split(" · ", 1)[-1], "k": "b"}]
                    merged_items[-1]["paragraphs"].append(runs_to_add)
                    for tp in it["tips"]:
                        if tp not in merged_items[-1]["tips"]:
                            merged_items[-1]["tips"].append(tp)
                    i += 1
                    continue
                elif it["_has_colored_title"] and it["_title_runs"]:
                    it["paragraphs"] = [it["_title_runs"]]
            elif it["_has_colored_title"] and it["_title_runs"] and not it["_is_sub"]:
                # Ensure colored part of a "一、..." heading (e.g. "一、为什么...: 根本力量") is rendered in paragraphs
                it["paragraphs"] = [it["_title_runs"], *it["paragraphs"]]

            merged_items.append(it)
            i += 1

        for idx, it in enumerate(merged_items, 1):
            it["number"] = idx
            it["id"] = f"{ch['id']}-item-{idx}"
            it.pop("_is_sub", None)
            it.pop("_has_colored_title", None)
            it.pop("_title_runs", None)
            it.pop("_major_title", None)
        ch["items"] = merged_items
        cleaned_chapters.append(ch)

    return cleaned_chapters


# ---------------------------------------------------------------------------
# 4. 速成版.pdf
# ---------------------------------------------------------------------------

SPRINT_CHAPTER_RE = re.compile(r"^(第[一二三四五六七八九十]+章)$")
SPRINT_POINT_RE = re.compile(r"^【重点\s*(\d+)\s*】\s*(.+)$")
SPRINT_MAPPING = {
    "第一章": "对应教材「导论」",
    "第二章": "对应教材「第一章 世界的物质性及发展规律」",
    "第三章": "对应教材「第二章 实践与认识及其发展规律」",
    "第四章": "对应教材「第三章 人类社会及其发展规律」",
    "第五章": "对应教材「第四章 资本主义的本质及规律」",
}


def parse_sprint(doc: pymupdf.Document) -> list[dict]:
    chapters: list[dict] = []
    cur_ch: dict | None = None
    cur_pt: dict | None = None
    prev_line: dict | None = None

    for page in doc:
        lines = extract_page_lines(page, detect_blue=False)
        for line in lines:
            txt = line["text"]
            if txt.startswith("考前半小时"):
                continue

            if SPRINT_CHAPTER_RE.match(txt):
                ch_id = f"sprint-ch-{len(chapters) + 1}"
                cur_ch = {
                    "id": ch_id,
                    "title": txt,
                    "mappingNote": SPRINT_MAPPING.get(txt),
                    "points": [],
                }
                chapters.append(cur_ch)
                cur_pt = None
                prev_line = None
                continue

            pt_m = SPRINT_POINT_RE.match(txt)
            if pt_m and cur_ch is not None:
                pt_id = f"{cur_ch['id']}-pt-{pt_m.group(1)}"
                cur_pt = {
                    "id": pt_id,
                    "title": f"重点 {pt_m.group(1)} · {pt_m.group(2).strip()}",
                    "lines": [],
                }
                cur_ch["points"].append(cur_pt)
                prev_line = None
                continue

            if cur_pt is None:
                continue

            has_colon_prefix = bool(re.match(r"^[\u4e00-\u9fffA-Za-z0-9（）()]{2,14}[：:]", txt))
            if (
                not cur_pt["lines"]
                or prev_line is None
                or has_colon_prefix
                or (line["y0"] - prev_line["y1"] > 4.5)
                or (prev_line["x1"] < prev_line["page_width"] * 0.85)
            ):
                cur_pt["lines"].append(txt)
            else:
                cur_pt["lines"][-1] += txt
            prev_line = line

    return chapters


# ---------------------------------------------------------------------------
# Question bank validation & text-free telemetry catalog generation
# ---------------------------------------------------------------------------

def validate_vault_questions(
    questions: list[dict],
    *,
    expected_bank_id: str,
    required_source_ids: set[str],
    label: str,
) -> list[str]:
    seen_ids: list[str] = []
    seen_set: set[str] = set()
    covered_sources: set[str] = set()

    for q in questions:
        qid = str(q.get("id", "")).strip()
        if not qid or qid in seen_set:
            raise SystemExit(f"[{label}] Invalid or duplicate question id: {qid!r}")
        seen_set.add(qid)
        seen_ids.append(qid)

        if q.get("bankId") != expected_bank_id:
            raise SystemExit(f"[{label}] {qid} has wrong bankId={q.get('bankId')!r}")

        src_id = str(q.get("sourceItemId", "")).strip()
        if src_id not in required_source_ids:
            raise SystemExit(f"[{label}] {qid} references unknown sourceItemId={src_id!r}")
        covered_sources.add(src_id)

        qtype = q.get("type")
        if qtype not in ("judge", "single", "multiple"):
            raise SystemExit(f"[{label}] {qid} has invalid type={qtype!r}")

        stem = str(q.get("stem", "")).strip()
        if not stem:
            raise SystemExit(f"[{label}] {qid} has empty stem")

        options = q.get("options", [])
        if len(options) < 2:
            raise SystemExit(f"[{label}] {qid} has fewer than 2 options")
        opt_keys = [str(o.get("key", "")).strip() for o in options]
        if any(not k or not str(o.get("text", "")).strip() for k, o in zip(opt_keys, options)):
            raise SystemExit(f"[{label}] {qid} has blank option key or text")

        answer = [str(a) for a in q.get("answer", [])]
        if not answer or not set(answer).issubset(set(opt_keys)):
            raise SystemExit(f"[{label}] {qid} answer {answer} not subset of {opt_keys}")
        if qtype in ("judge", "single") and len(answer) != 1:
            raise SystemExit(f"[{label}] {qid} ({qtype}) must have exactly 1 answer")
        if qtype == "multiple" and len(answer) < 2:
            raise SystemExit(f"[{label}] {qid} (multiple) must have at least 2 answers")

        if not str(q.get("explanation", "")).strip():
            raise SystemExit(f"[{label}] {qid} has empty explanation")

    missing = sorted(required_source_ids - covered_sources)
    if missing:
        raise SystemExit(f"[{label}] Missing coverage for {len(missing)} items: {missing[:10]}")

    return seen_ids


def build_telemetry_catalog(all_questions: list[dict]) -> dict:
    entries: list[dict] = []
    for q in all_questions:
        opts = q.get("options", [])
        text_len = len(str(q.get("stem", ""))) + sum(len(str(o.get("text", ""))) for o in opts)
        entries.append(
            {
                "id": str(q["id"]),
                "type": str(q["type"]),
                "optionKeys": [str(o["key"]) for o in opts],
                "answer": [str(a) for a in q["answer"]],
                "textLen": text_len,
            }
        )
    return {"version": 1, "questions": entries}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def load_pdfs_from_zip(zip_path: Path) -> dict[str, pymupdf.Document]:
    docs: dict[str, pymupdf.Document] = {}
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = decode_zip_filename(info)
            if "__MACOSX" in name or not name.endswith(".pdf"):
                continue
            base = Path(name).name
            docs[base] = pymupdf.open(stream=zf.read(info.filename), filetype="pdf")
    return docs


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Pack study PDFs into encrypted vault JSON.")
    parser.add_argument("--zip", required=True, help="Path to source zip archive containing the 4 PDFs")
    parser.add_argument("--out", default="src/data/vault.enc.json", help="Output encrypted JSON path")
    parser.add_argument(
        "--questions",
        default="scripts/vault_questions.local.json",
        help="Optional JSON containing predictedQuestions and sprintQuestions",
    )
    parser.add_argument(
        "--telemetry-out",
        default="public/data/vault_telemetry_catalog.json",
        help="Output text-free telemetry catalog path",
    )
    parser.add_argument("--passcode", default=None, help="Vault unlock passcode (or set VAULT_PASSCODE)")
    parser.add_argument("--iter", type=int, default=100_000, help="PBKDF2-SHA256 iteration count")
    args = parser.parse_args()

    passcode = args.passcode or os.environ.get("VAULT_PASSCODE", "")
    if not passcode:
        raise SystemExit("Passcode is required via --passcode or VAULT_PASSCODE env var.")

    zip_path = Path(args.zip)
    if not zip_path.exists():
        raise SystemExit(f"Archive not found: {zip_path}")

    docs = load_pdfs_from_zip(zip_path)
    required = ("70h速通习概.pdf", "旧教材-押题版.pdf")
    for req in required:
        if req not in docs:
            raise SystemExit(f"Missing required PDF inside archive: {req}")

    try:
        guide = parse_guide(docs["70h速通习概.pdf"])
        comprehensive: list[dict] = []
        predicted = parse_predicted(docs["旧教材-押题版.pdf"])
        sprint: list[dict] = []
    finally:
        for doc in docs.values():
            doc.close()

    predicted_questions: list[dict] = []
    sprint_questions: list[dict] = []
    q_path = Path(args.questions)
    if q_path.is_file():
        q_data = json.loads(q_path.read_text(encoding="utf-8"))
        predicted_questions = list(q_data.get("predictedQuestions", []))
        sprint_questions = list(q_data.get("sprintQuestions", []))

        pred_ids = {it["id"] for ch in predicted for it in ch["items"]}
        sprint_ids = {pt["id"] for ch in sprint for pt in ch["points"]}

        pred_qids = validate_vault_questions(
            predicted_questions,
            expected_bank_id="vault_pred",
            required_source_ids=pred_ids,
            label="predictedQuestions",
        )
        if sprint_ids or sprint_questions:
            sprint_qids = validate_vault_questions(
                sprint_questions,
                expected_bank_id="vault_sprint",
                required_source_ids=sprint_ids,
                label="sprintQuestions",
            )
        else:
            sprint_qids = []
        overlap = set(pred_qids) & set(sprint_qids)
        if overlap:
            raise SystemExit(f"Question IDs collide between predicted and sprint: {sorted(overlap)[:5]}")

        telemetry_catalog = build_telemetry_catalog([*predicted_questions, *sprint_questions])
        tel_out = Path(args.telemetry_out)
        tel_out.parent.mkdir(parents=True, exist_ok=True)
        tel_out.write_text(
            json.dumps(telemetry_catalog, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        print(f"Wrote text-free telemetry catalog -> {tel_out} ({len(telemetry_catalog['questions'])} questions)")

    payload = {
        "version": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "guide": guide,
        "comprehensive": comprehensive,
        "predicted": predicted,
        "sprint": sprint,
        "predictedQuestions": predicted_questions,
        "sprintQuestions": sprint_questions,
    }

    payload_check_str = json.dumps(payload, ensure_ascii=False).lower()
    for bad in WATERMARK_FORBIDDEN_SUBSTRINGS:
        if bad.lower() in payload_check_str:
            raise SystemExit(f"Watermark check failed: found forbidden substring {bad!r} in payload")

    envelope = encrypt_vault_payload(payload, passcode, iterations=args.iter)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    comp_secs = sum(len(ch["sections"]) for ch in comprehensive)
    comp_paras = sum(len(sec["paragraphs"]) for ch in comprehensive for sec in ch["sections"])
    comp_signposts = sum(
        1
        for ch in comprehensive
        for sec in ch["sections"]
        for p in sec["paragraphs"]
        for r in p
        if r.get("k") == "b"
    )
    comp_clozes = sum(
        1
        for ch in comprehensive
        for sec in ch["sections"]
        for p in sec["paragraphs"]
        for r in p
        if r.get("k") in ("bc", "c")
    )
    comp_gray = sum(
        1
        for ch in comprehensive
        for sec in ch["sections"]
        for p in sec["paragraphs"]
        for r in p
        if r.get("k") == "g"
    )
    pred_items = sum(len(ch["items"]) for ch in predicted)
    pred_tips = sum(len(it["tips"]) for ch in predicted for it in ch["items"])
    sprint_pts = sum(len(ch["points"]) for ch in sprint)

    print(f"Packed encrypted vault -> {out_path} ({out_path.stat().st_size} bytes)")
    print(
        f"  Comprehensive: {len(comprehensive)} chapters, {comp_secs} sections, {comp_paras} paragraphs, "
        f"{comp_signposts} bold signposts, {comp_clozes} clozes, {comp_gray} gray notes"
    )
    print(f"  Predicted: {len(predicted)} chapters, {pred_items} items, {pred_tips} tips, {len(predicted_questions)} questions")
    print(f"  Sprint: {len(sprint)} chapters, {sprint_pts} points, {len(sprint_questions)} questions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
