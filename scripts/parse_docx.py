#!/usr/bin/env python3
"""Parse all 3 Word question banks (1机考.docx, 103.docx, 1000.docx) into questions.json."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

CHINESE_NUM_MAP = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
}

CANONICAL_CHAPTERS: list[dict[str, Any]] = [
    {
        "id": "ch0",
        "index": 0,
        "title": "导论",
        "subtitle": "马克思主义是关于无产阶级和人类解放的科学",
        "sections": [
            {"id": "ch0-s1", "index": 1, "title": "马克思主义是关于无产阶级和人类解放的科学"},
        ],
    },
    {
        "id": "ch1",
        "index": 1,
        "title": "第一章",
        "subtitle": "世界的物质性及发展规律",
        "sections": [
            {"id": "ch1-s1", "index": 1, "title": "第一节 世界的多样性与物质统一性"},
            {"id": "ch1-s2", "index": 2, "title": "第二节 事物的普遍联系和变化发展"},
            {"id": "ch1-s3", "index": 3, "title": "第三节 唯物辩证法是认识世界和改造世界的根本方法"},
        ],
    },
    {
        "id": "ch2",
        "index": 2,
        "title": "第二章",
        "subtitle": "实践与认识及其发展规律",
        "sections": [
            {"id": "ch2-s1", "index": 1, "title": "第一节 实践与认识"},
            {"id": "ch2-s2", "index": 2, "title": "第二节 真理与价值"},
            {"id": "ch2-s3", "index": 3, "title": "第三节 认识世界和改造世界"},
        ],
    },
    {
        "id": "ch3",
        "index": 3,
        "title": "第三章",
        "subtitle": "人类社会及其发展规律",
        "sections": [
            {"id": "ch3-s1", "index": 1, "title": "第一节 人类社会的存在与发展"},
            {"id": "ch3-s2", "index": 2, "title": "第二节 社会历史发展的动力"},
            {"id": "ch3-s3", "index": 3, "title": "第三节 人民群众在历史发展中的作用"},
        ],
    },
    {
        "id": "ch4",
        "index": 4,
        "title": "第四章",
        "subtitle": "资本主义的本质及规律",
        "sections": [
            {"id": "ch4-s1", "index": 1, "title": "第一节 商品经济和价值规律"},
            {"id": "ch4-s2", "index": 2, "title": "第二节 资本主义经济制度"},
            {"id": "ch4-s3", "index": 3, "title": "第三节 资本主义上层建筑"},
        ],
    },
    {
        "id": "ch5",
        "index": 5,
        "title": "第五章",
        "subtitle": "资本主义的发展及其趋势",
        "sections": [
            {"id": "ch5-s1", "index": 1, "title": "第一节 垄断资本主义的形成与发展"},
            {"id": "ch5-s2", "index": 2, "title": "第二节 正确认识当代资本主义的新变化"},
            {"id": "ch5-s3", "index": 3, "title": "第三节 资本主义的历史地位和发展趋势"},
        ],
    },
    {
        "id": "ch6",
        "index": 6,
        "title": "第六章",
        "subtitle": "社会主义的发展及其规律",
        "sections": [
            {"id": "ch6-s1", "index": 1, "title": "第一节 社会主义五百年的历史进程"},
            {"id": "ch6-s2", "index": 2, "title": "第二节 科学社会主义基本原则"},
            {"id": "ch6-s3", "index": 3, "title": "第三节 在实践中探索社会主义的发展规律"},
        ],
    },
    {
        "id": "ch7",
        "index": 7,
        "title": "第七章",
        "subtitle": "共产主义崇高理想及其最终实现",
        "sections": [
            {"id": "ch7-s1", "index": 1, "title": "第一节 展望未来共产主义新社会"},
            {"id": "ch7-s2", "index": 2, "title": "第二节 实现共产主义是历史发展的必然趋势"},
            {"id": "ch7-s3", "index": 3, "title": "第三节 共产主义远大理想与中国特色社会主义共同理想"},
        ],
    },
]

SECTION_META_MAP: dict[str, dict[str, str]] = {}
for _ch in CANONICAL_CHAPTERS:
    _ch_title = _ch["title"] if _ch["index"] == 0 else f"{_ch['title']} {_ch['subtitle']}"
    for _sec in _ch["sections"]:
        SECTION_META_MAP[_sec["id"]] = {
            "chapterId": _ch["id"],
            "chapterTitle": _ch_title,
            "sectionId": _sec["id"],
            "sectionTitle": _sec["title"],
        }

CHAPTER_RE = re.compile(r"^第([一二三四五六七])章\s+(.+)$")
SECTION_RE = re.compile(r"^第([一二三])节\s+(.+)$")
SUB_INTRO_RE = re.compile(r"^([一二三四五])\s+(.+)$")

STD_JUDGE_HEAD_RE = re.compile(r"^一、判断题（共\s*(\d+)\s*题）$")
STD_SINGLE_HEAD_RE = re.compile(r"^[一二]、单选题（共\s*(\d+)\s*题）$")
STD_MULTI_HEAD_RE = re.compile(r"^[二三]、多选题（共\s*(\d+)\s*题）$")
STD_Q_RE = re.compile(r"^(\d+)．(.*)$")
STD_OPT_RE = re.compile(r"^([A-E])．(.*)$")
STD_ANS_ITEM_RE = re.compile(r"(\d+)．([A-E]+)")
STD_JUDGE_ANS_RE = re.compile(r"(\d+)．([对错])")

Q1000_COUNT_RE = re.compile(r"^本节共\s*(\d+)\s*题$")
Q1000_Q_RE = re.compile(r"^(\d+)\.\s*(.*)$")
Q1000_OPT_RE = re.compile(r"^([A-E])\.\s*(.*)$")
Q1000_NOTE_RE = re.compile(r"^第\s*(\d+)\s*题\s*原题说明[：:](.*)$")

# Verified textbook answers for the 6 items marked "未标注" in 1000.docx
Q1000_UNMARKED_FIXES: list[tuple[str, int, str, str]] = [
    ("ch1-s1", 95, "马克思主义哲学认为世界统一于", "C"),
    ("ch1-s2", 106, "发展的本质是", "C"),
    ("ch4-s2", 42, "某资本家的全部预付资本为200万元", "D"),
    ("ch5-s1", 13, "在垄断资本主义阶段，占统治地位的资本形式是", "C"),
    ("ch5-s1", 34, "冷战结束后，欧共体进一步加快一体化的进程", "B"),
    ("ch5-s1", 36, "资本国际化逐步扩展的进程是", "A"),
]


def parse_standard_bank(
    input_path: Path,
    bank_id: str,
    bank_name: str,
    allow_judge: bool,
) -> list[dict[str, Any]]:
    doc = Document(str(input_path))
    paragraphs = [p.text.strip() for p in doc.paragraphs]

    start_idx = next((i for i, t in enumerate(paragraphs) if t == "导论"), None)
    if start_idx is None:
        raise ValueError(f"{input_path.name}: 未能找到起始章节「导论」")

    cur_ch_id: str | None = None
    cur_sec_id: str | None = None
    cur_type: str | None = None
    in_answers = False
    cur_q: dict[str, Any] | None = None
    sections: list[dict[str, Any]] = []
    cur_sec_obj: dict[str, Any] | None = None

    for idx in range(start_idx, len(paragraphs)):
        text = paragraphs[idx]
        if not text:
            continue

        if text == "导论":
            cur_ch_id = "ch0"
            cur_sec_obj = None
            continue

        m_ch = CHAPTER_RE.match(text)
        if m_ch:
            cur_ch_id = f"ch{CHINESE_NUM_MAP[m_ch.group(1)]}"
            cur_sec_obj = None
            continue

        if cur_ch_id is None:
            raise ValueError(f"{input_path.name} 第 {idx} 段出现在章节之前: {text}")

        m_sec = SECTION_RE.match(text)
        if (cur_ch_id == "ch0" and text == "马克思主义是关于无产阶级和人类解放的科学") or m_sec:
            sec_idx = CHINESE_NUM_MAP[m_sec.group(1)] if m_sec else 1
            cur_sec_id = f"{cur_ch_id}-s{sec_idx}"
            if cur_sec_id not in SECTION_META_MAP:
                raise ValueError(f"{input_path.name}: 未知小节 {cur_sec_id}")
            cur_sec_obj = {
                "sectionId": cur_sec_id,
                "declared": {"judge": 0, "single": 0, "multiple": 0},
                "questions": {"judge": [], "single": [], "multiple": []},
                "answers": {"judge": {}, "single": {}, "multiple": {}},
            }
            sections.append(cur_sec_obj)
            cur_type = None
            in_answers = False
            cur_q = None
            continue

        if cur_sec_obj is None:
            raise ValueError(f"{input_path.name} 第 {idx} 段出现在小节之前: {text}")

        if text.startswith("（原题库未涉及"):
            continue

        m_j = STD_JUDGE_HEAD_RE.match(text) if allow_judge else None
        if m_j:
            cur_type = "judge"
            in_answers = False
            cur_sec_obj["declared"]["judge"] = int(m_j.group(1))
            cur_q = None
            continue

        m_s = STD_SINGLE_HEAD_RE.match(text)
        if m_s:
            cur_type = "single"
            in_answers = False
            cur_sec_obj["declared"]["single"] = int(m_s.group(1))
            cur_q = None
            continue

        m_m = STD_MULTI_HEAD_RE.match(text)
        if m_m:
            cur_type = "multiple"
            in_answers = False
            cur_sec_obj["declared"]["multiple"] = int(m_m.group(1))
            cur_q = None
            continue

        if text == "【本节参考答案】":
            in_answers = True
            cur_q = None
            continue

        if in_answers:
            if allow_judge and text.startswith("判断题："):
                for num_s, ans_s in STD_JUDGE_ANS_RE.findall(text):
                    num = int(num_s)
                    if num in cur_sec_obj["answers"]["judge"]:
                        raise ValueError(f"{input_path.name} {cur_sec_id} 判断题答案重复: {num}")
                    cur_sec_obj["answers"]["judge"][num] = ans_s
                continue
            if text.startswith("单选题："):
                for num_s, ans_s in STD_ANS_ITEM_RE.findall(text):
                    num = int(num_s)
                    if num in cur_sec_obj["answers"]["single"]:
                        raise ValueError(f"{input_path.name} {cur_sec_id} 单选题答案重复: {num}")
                    cur_sec_obj["answers"]["single"][num] = ans_s
                continue
            if text.startswith("多选题："):
                for num_s, ans_s in STD_ANS_ITEM_RE.findall(text):
                    num = int(num_s)
                    if num in cur_sec_obj["answers"]["multiple"]:
                        raise ValueError(f"{input_path.name} {cur_sec_id} 多选题答案重复: {num}")
                    cur_sec_obj["answers"]["multiple"][num] = ans_s
                continue
            raise ValueError(f"{input_path.name} {cur_sec_id} 未知答案行: {text}")

        m_q = STD_Q_RE.match(text)
        if m_q and cur_type is not None:
            cur_q = {
                "number": int(m_q.group(1)),
                "stem": m_q.group(2).strip(),
                "options": [],
            }
            cur_sec_obj["questions"][cur_type].append(cur_q)
            continue

        m_opt = STD_OPT_RE.match(text)
        if m_opt and cur_q is not None:
            cur_q["options"].append({"key": m_opt.group(1), "text": m_opt.group(2).strip()})
            continue

        raise ValueError(f"{input_path.name} 第 {idx} 段无法解析 ({cur_sec_id}): {text}")

    if len(sections) != 22:
        raise ValueError(f"{input_path.name}: 小节数量应为 22，实际为 {len(sections)}")

    output: list[dict[str, Any]] = []
    for sec in sections:
        sec_id = sec["sectionId"]
        meta = SECTION_META_MAP[sec_id]
        for q_type in ("judge", "single", "multiple"):
            qs = sec["questions"][q_type]
            ans_map = sec["answers"][q_type]
            decl = sec["declared"][q_type]
            if len(qs) != decl or len(qs) != len(ans_map):
                raise ValueError(
                    f"{input_path.name} [{sec_id}] {q_type} 数量不匹配: 题={len(qs)} 答={len(ans_map)} 标={decl}"
                )
            for expected_num, q in enumerate(qs, start=1):
                if q["number"] != expected_num:
                    raise ValueError(
                        f"{input_path.name} [{sec_id}] {q_type} 题号不连续: {q['number']} != {expected_num}"
                    )
                if not q["stem"]:
                    raise ValueError(f"{input_path.name} [{sec_id}] {q_type} #{q['number']} 题干为空")
                raw_ans = ans_map[q["number"]]

                if q_type == "judge":
                    if raw_ans not in ("对", "错"):
                        raise ValueError(f"{input_path.name} [{sec_id}] 判断题答案异常: {raw_ans}")
                    options = [
                        {"key": "T", "text": "正确（对）"},
                        {"key": "F", "text": "错误（错）"},
                    ]
                    ans_keys = ["T"] if raw_ans == "对" else ["F"]
                    ans_str = raw_ans
                else:
                    options = q["options"]
                    opt_keys = [o["key"] for o in options]
                    if len(options) not in (4, 5):
                        raise ValueError(
                            f"{input_path.name} [{sec_id}] {q_type} #{q['number']} 选项数量异常: {len(options)}"
                        )
                    for o in options:
                        if not o["text"]:
                            raise ValueError(
                                f"{input_path.name} [{sec_id}] {q_type} #{q['number']} 选项 {o['key']} 为空"
                            )
                    if q_type == "single" and len(raw_ans) != 1:
                        raise ValueError(
                            f"{input_path.name} [{sec_id}] 单选 #{q['number']} 答案异常: {raw_ans}"
                        )
                    if q_type == "multiple" and len(raw_ans) < 2:
                        raise ValueError(
                            f"{input_path.name} [{sec_id}] 多选 #{q['number']} 答案异常: {raw_ans}"
                        )
                    for ch in raw_ans:
                        if ch not in opt_keys:
                            raise ValueError(
                                f"{input_path.name} [{sec_id}] {q_type} #{q['number']} 答案 {ch} 不在 {opt_keys}"
                            )
                    ans_keys = list(raw_ans)
                    ans_str = raw_ans

                type_code = "j" if q_type == "judge" else ("s" if q_type == "single" else "m")
                output.append(
                    {
                        "id": f"{bank_id}-{sec_id}-{type_code}-{q['number']:03d}",
                        "bankId": bank_id,
                        "bankName": bank_name,
                        "chapterId": meta["chapterId"],
                        "chapterTitle": meta["chapterTitle"],
                        "sectionId": sec_id,
                        "sectionTitle": meta["sectionTitle"],
                        "type": q_type,
                        "number": q["number"],
                        "stem": q["stem"],
                        "options": options,
                        "answer": ans_keys,
                        "answerStr": ans_str,
                    }
                )
    return output


def parse_1000_bank(input_path: Path) -> list[dict[str, Any]]:
    doc = Document(str(input_path))
    items: list[tuple[str, Any]] = []
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            txt = Paragraph(child, doc).text.strip()
            if txt:
                items.append(("p", txt))
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows = [[c.text.strip() for c in r.cells] for r in tbl.rows]
            items.append(("tbl", rows))

    start_idx = next((i for i, (tp, v) in enumerate(items) if tp == "p" and v == "导论"), None)
    if start_idx is None:
        raise ValueError(f"{input_path.name}: 未能找到起始章节「导论」")

    cur_ch_id: str | None = None
    cur_sec_block: dict[str, Any] | None = None
    cur_type: str | None = None
    cur_q: dict[str, Any] | None = None
    blocks: list[dict[str, Any]] = []

    for idx in range(start_idx, len(items)):
        tp, val = items[idx]
        if tp == "tbl":
            if cur_sec_block is None:
                raise ValueError(f"{input_path.name}: 答案表格出现在小节外 (item {idx})")
            for row in val[1:]:
                for c in range(0, len(row) - 1, 2):
                    k_str = row[c].strip()
                    a_str = row[c + 1].strip()
                    if k_str:
                        num = int(k_str)
                        if num in cur_sec_block["answers"]:
                            raise ValueError(
                                f"{input_path.name} {cur_sec_block['rawTitle']} 答案重复: {num}"
                            )
                        cur_sec_block["answers"][num] = a_str
            continue

        text: str = val
        if text == "导论":
            cur_ch_id = "ch0"
            continue

        m_ch = CHAPTER_RE.match(text)
        if m_ch:
            cur_ch_id = f"ch{CHINESE_NUM_MAP[m_ch.group(1)]}"
            continue

        if cur_ch_id is None:
            raise ValueError(f"{input_path.name}: 段落出现在章节前: {text}")

        m_intro_sub = SUB_INTRO_RE.match(text) if cur_ch_id == "ch0" else None
        m_sec = SECTION_RE.match(text)
        if m_intro_sub or m_sec:
            if m_sec:
                sec_id = f"{cur_ch_id}-s{CHINESE_NUM_MAP[m_sec.group(1)]}"
                sub_topic = None
            else:
                sec_id = "ch0-s1"
                sub_topic = text

            if sec_id not in SECTION_META_MAP:
                raise ValueError(f"{input_path.name}: 未知小节 {sec_id}")

            cur_sec_block = {
                "sectionId": sec_id,
                "rawTitle": text,
                "subTopic": sub_topic,
                "declared": 0,
                "questions": [],
                "answers": {},
                "notes": {},
            }
            blocks.append(cur_sec_block)
            cur_type = None
            cur_q = None
            continue

        if cur_sec_block is None:
            raise ValueError(f"{input_path.name}: 段落出现在小节前: {text}")

        m_cnt = Q1000_COUNT_RE.match(text)
        if m_cnt:
            cur_sec_block["declared"] = int(m_cnt.group(1))
            continue

        if text == "单项选择题":
            cur_type = "single"
            cur_q = None
            continue

        if text == "多项选择题":
            cur_type = "multiple"
            cur_q = None
            continue

        if text == "本节答案":
            cur_q = None
            continue

        m_note = Q1000_NOTE_RE.match(text)
        if m_note:
            cur_sec_block["notes"][int(m_note.group(1))] = m_note.group(2).strip()
            continue

        m_q = Q1000_Q_RE.match(text)
        if m_q and cur_type is not None:
            cur_q = {
                "number": int(m_q.group(1)),
                "type": cur_type,
                "stem": m_q.group(2).strip(),
                "options": [],
            }
            cur_sec_block["questions"].append(cur_q)
            continue

        if cur_q is not None and Q1000_OPT_RE.match(text):
            for part in [p.strip() for p in text.split("\t") if p.strip()]:
                m_opt = Q1000_OPT_RE.match(part)
                if not m_opt:
                    raise ValueError(f"{input_path.name}: 无法拆分的选项片段: {part}")
                cur_q["options"].append({"key": m_opt.group(1), "text": m_opt.group(2).strip()})
            continue

        raise ValueError(f"{input_path.name} 无法识别的段落 (item {idx}): {text}")

    fix_lookup = {(sec_id, q_num): (snippet, ans) for sec_id, q_num, snippet, ans in Q1000_UNMARKED_FIXES}

    sec_type_counter: dict[tuple[str, str], int] = {}
    output: list[dict[str, Any]] = []

    for blk in blocks:
        sec_id = blk["sectionId"]
        meta = SECTION_META_MAP[sec_id]
        qs = blk["questions"]
        ans_map = blk["answers"]
        if len(qs) != blk["declared"] or len(qs) != len(ans_map):
            raise ValueError(
                f"{input_path.name} [{blk['rawTitle']}] 数量不匹配: 题={len(qs)} 答={len(ans_map)} 标={blk['declared']}"
            )

        for expected_num, q in enumerate(qs, start=1):
            if q["number"] != expected_num:
                raise ValueError(
                    f"{input_path.name} [{blk['rawTitle']}] 题号不连续: {q['number']} != {expected_num}"
                )
            if not q["stem"]:
                raise ValueError(f"{input_path.name} [{blk['rawTitle']}] #{q['number']} 题干为空")
            opt_keys = [o["key"] for o in q["options"]]
            if len(opt_keys) < 2:
                raise ValueError(
                    f"{input_path.name} [{blk['rawTitle']}] #{q['number']} 选项过少: {opt_keys}"
                )
            for o in q["options"]:
                if not o["text"]:
                    raise ValueError(
                        f"{input_path.name} [{blk['rawTitle']}] #{q['number']} 选项 {o['key']} 为空"
                    )

            raw_ans = ans_map[q["number"]]
            answer_note: str | None = None
            if raw_ans == "未标注":
                fix = fix_lookup.get((sec_id, q["number"]))
                if not fix or fix[0] not in q["stem"]:
                    raise ValueError(
                        f"{input_path.name} [{sec_id}] #{q['number']} 为未标注题目且未匹配补全规则: {q['stem']}"
                    )
                raw_ans = fix[1]
                answer_note = "原题未标注答案，已按 2023 版教材补全参考答案"

            q_type = q["type"]
            if q_type == "single" and len(raw_ans) != 1:
                raise ValueError(f"{input_path.name} [{sec_id}] 单选 #{q['number']} 答案异常: {raw_ans}")
            if q_type == "multiple" and len(raw_ans) < 2:
                raise ValueError(f"{input_path.name} [{sec_id}] 多选 #{q['number']} 答案异常: {raw_ans}")
            for ch in raw_ans:
                if ch not in opt_keys:
                    raise ValueError(
                        f"{input_path.name} [{sec_id}] #{q['number']} 答案 {ch} 不在 {opt_keys}"
                    )

            seq = sec_type_counter.get((sec_id, q_type), 0) + 1
            sec_type_counter[(sec_id, q_type)] = seq
            type_code = "s" if q_type == "single" else "m"

            q_obj: dict[str, Any] = {
                "id": f"1000-{sec_id}-{type_code}-{seq:03d}",
                "bankId": "1000",
                "bankName": "1000·章节强化库",
                "chapterId": meta["chapterId"],
                "chapterTitle": meta["chapterTitle"],
                "sectionId": sec_id,
                "sectionTitle": meta["sectionTitle"],
                "type": q_type,
                "number": seq,
                "stem": q["stem"],
                "options": q["options"],
                "answer": list(raw_ans),
                "answerStr": raw_ans,
            }
            if blk["subTopic"]:
                q_obj["subTopic"] = blk["subTopic"]
            if q["number"] in blk["notes"]:
                q_obj["explanation"] = blk["notes"][q["number"]]
            if answer_note:
                q_obj["answerNote"] = answer_note
            output.append(q_obj)

    return output


def build_combined_bank(raw_dir: Path) -> dict[str, Any]:
    bank_specs = [
        ("1jikao", "1机考·核心库", "1机考.docx", "机考高频核心题库（377 单选 + 232 多选，共 609 题）"),
        ("103", "103·期末综合库", "103.docx", "含判断题与综合单/多选题（57 判断 + 222 单选 + 83 多选，共 362 题）"),
        ("1000", "1000·章节强化库", "1000.docx", "按教材章节细分练习库（841 单选 + 1 多选，共 842 题）"),
    ]

    q_1jikao = parse_standard_bank(raw_dir / "1机考.docx", "1jikao", "1机考·核心库", allow_judge=False)
    q_103 = parse_standard_bank(raw_dir / "103.docx", "103", "103·期末综合库", allow_judge=True)
    q_1000 = parse_1000_bank(raw_dir / "1000.docx")

    if len(q_1jikao) != 609:
        raise ValueError(f"1机考.docx 题数应为 609，实际 {len(q_1jikao)}")
    if len(q_103) != 362:
        raise ValueError(f"103.docx 题数应为 362，实际 {len(q_103)}")
    if len(q_1000) != 842:
        raise ValueError(f"1000.docx 题数应为 842，实际 {len(q_1000)}")

    all_questions = q_1jikao + q_103 + q_1000

    # Unique ID check
    seen_ids: set[str] = set()
    for q in all_questions:
        if q["id"] in seen_ids:
            raise ValueError(f"发现重复题目 ID: {q['id']}")
        seen_ids.add(q["id"])

    by_bank = {"1jikao": q_1jikao, "103": q_103, "1000": q_1000}
    banks_meta: list[dict[str, Any]] = []
    print("\n" + "=" * 90)
    print(f"{'题库标识':<12} {'来源文件':<14} {'判断题':<8} {'单选题':<8} {'多选题':<8} {'合计':<8} {'校验'}")
    print("-" * 90)
    for b_id, b_name, fname, desc in bank_specs:
        qs = by_bank[b_id]
        jc = sum(1 for q in qs if q["type"] == "judge")
        sc = sum(1 for q in qs if q["type"] == "single")
        mc = sum(1 for q in qs if q["type"] == "multiple")
        banks_meta.append(
            {
                "id": b_id,
                "name": b_name,
                "sourceFile": fname,
                "description": desc,
                "judgeCount": jc,
                "singleCount": sc,
                "multipleCount": mc,
                "totalCount": len(qs),
            }
        )
        print(f"{b_name:<12} {fname:<14} {jc:<8} {sc:<8} {mc:<8} {len(qs):<8} OK")
    print("-" * 90)

    # Assemble canonical chapters with aggregate counts
    chapters_out: list[dict[str, Any]] = []
    sec_counts: dict[str, dict[str, int]] = {
        sec_id: {"judge": 0, "single": 0, "multiple": 0}
        for sec_id in SECTION_META_MAP
    }
    for q in all_questions:
        sec_counts[q["sectionId"]][q["type"]] += 1

    print(f"\n{'章节':<8} {'节ID':<8} {'节标题':<34} {'判断':<6} {'单选':<6} {'多选':<6} {'合计'}")
    print("-" * 90)
    for ch in CANONICAL_CHAPTERS:
        secs_out = []
        for sec in ch["sections"]:
            cnt = sec_counts[sec["id"]]
            tot = cnt["judge"] + cnt["single"] + cnt["multiple"]
            secs_out.append(
                {
                    "id": sec["id"],
                    "chapterId": ch["id"],
                    "index": sec["index"],
                    "title": sec["title"],
                    "judgeCount": cnt["judge"],
                    "singleCount": cnt["single"],
                    "multipleCount": cnt["multiple"],
                    "totalCount": tot,
                }
            )
            short_title = sec["title"][:30] + ".." if len(sec["title"]) > 32 else sec["title"]
            print(
                f"{ch['title']:<8} {sec['id']:<8} {short_title:<34} {cnt['judge']:<6} {cnt['single']:<6} {cnt['multiple']:<6} {tot}"
            )
        chapters_out.append(
            {
                "id": ch["id"],
                "index": ch["index"],
                "title": ch["title"],
                "subtitle": ch["subtitle"],
                "sections": secs_out,
            }
        )

    tot_j = sum(1 for q in all_questions if q["type"] == "judge")
    tot_s = sum(1 for q in all_questions if q["type"] == "single")
    tot_m = sum(1 for q in all_questions if q["type"] == "multiple")
    print("-" * 90)
    print(f"三库总计: 8 章 / 22 节 | 判断 {tot_j} 题 | 单选 {tot_s} 题 | 多选 {tot_m} 题 | 合计 {len(all_questions)} 题")
    print("=" * 90 + "\n")

    if len(all_questions) != 1813:
        raise ValueError(f"总题数校验失败: 期望 1813，实际 {len(all_questions)}")

    return {
        "meta": {
            "title": "《马克思主义基本原理》全三套期末题库",
            "totalBanks": len(banks_meta),
            "totalChapters": len(chapters_out),
            "totalSections": len(SECTION_META_MAP),
            "totalQuestions": len(all_questions),
            "judgeCount": tot_j,
            "singleCount": tot_s,
            "multipleCount": tot_m,
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        },
        "banks": banks_meta,
        "chapters": chapters_out,
        "questions": all_questions,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="解析三套《马克思主义基本原理》Word 题库")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=Path("原始题库"),
        help="原始 .docx 题库目录",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("public/data/questions.json"),
        help="输出 JSON 文件路径",
    )
    parser.add_argument(
        "--mirror",
        type=Path,
        default=Path("src/data/questions.json"),
        help="前端打包内置镜像路径",
    )
    args = parser.parse_args()

    payload = build_combined_bank(args.raw_dir)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)

    for out_path in (args.output, args.mirror):
        if out_path is None:
            continue
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(serialized, encoding="utf-8")
        print(f"已写入: {out_path} ({len(serialized.encode('utf-8')) // 1024} KB)")

    return 0


if __name__ == "__main__":
    sys.exit(main())
