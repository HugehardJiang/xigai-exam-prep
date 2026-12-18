"""Regression and integrity checks for bundled question banks and study notes."""

import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent
SRC_DATA = ROOT / "src" / "data"
PUBLIC_DATA = ROOT / "public" / "data"


class DataIntegrityTests(unittest.TestCase):
    def test_questions_json_synced_between_src_and_public(self) -> None:
        src_text = (SRC_DATA / "questions.json").read_text(encoding="utf-8")
        pub_text = (PUBLIC_DATA / "questions.json").read_text(encoding="utf-8")
        self.assertEqual(src_text, pub_text, "src/data/questions.json and public/data/questions.json diverged")

    def test_knowledge_notes_json_synced_between_src_and_public(self) -> None:
        src_text = (SRC_DATA / "knowledge_notes.json").read_text(encoding="utf-8")
        pub_text = (PUBLIC_DATA / "knowledge_notes.json").read_text(encoding="utf-8")
        self.assertEqual(
            src_text,
            pub_text,
            "src/data/knowledge_notes.json and public/data/knowledge_notes.json diverged",
        )

    def test_question_bank_counts_and_schema(self) -> None:
        data = json.loads((SRC_DATA / "questions.json").read_text(encoding="utf-8"))
        meta = data["meta"]
        questions = data["questions"]
        chapters = data["chapters"]
        banks = data["banks"]

        self.assertGreaterEqual(len(banks), 1, "At least 1 bank is required")
        self.assertGreaterEqual(len(chapters), 1, "At least 1 chapter is required")

        bank_map: dict[str, dict] = {}
        for b in banks:
            bid = b["id"]
            self.assertTrue(bid, "Bank id must be non-empty")
            self.assertNotIn(bid, bank_map, f"Duplicate bank id: {bid}")
            bank_map[bid] = b

        section_to_chapter: dict[str, str] = {}
        section_meta_map: dict[str, dict] = {}
        chapter_ids: set[str] = set()
        for ch in chapters:
            cid = ch["id"]
            self.assertNotIn(cid, chapter_ids, f"Duplicate chapter id: {cid}")
            chapter_ids.add(cid)
            self.assertGreaterEqual(len(ch["sections"]), 1, f"Chapter {cid} must have >=1 section")
            for sec in ch["sections"]:
                sid = sec["id"]
                self.assertNotIn(sid, section_meta_map, f"Duplicate section id: {sid}")
                section_to_chapter[sid] = cid
                section_meta_map[sid] = sec

        self.assertEqual(meta["totalBanks"], len(banks))
        self.assertEqual(meta["totalChapters"], len(chapters))
        self.assertEqual(meta["totalSections"], len(section_meta_map))
        self.assertEqual(meta["totalQuestions"], len(questions))

        type_counts = {"judge": 0, "single": 0, "multiple": 0}
        per_bank_counts: dict[str, dict[str, int]] = {
            bid: {"judge": 0, "single": 0, "multiple": 0, "total": 0} for bid in bank_map
        }
        per_section_counts: dict[str, dict[str, int]] = {
            sid: {"judge": 0, "single": 0, "multiple": 0, "total": 0} for sid in section_meta_map
        }
        seen_ids: set[str] = set()

        for q in questions:
            qid = q["id"]
            self.assertNotIn(qid, seen_ids, f"Duplicate question id: {qid}")
            seen_ids.add(qid)

            bid = q["bankId"]
            self.assertIn(bid, bank_map, f"Invalid bankId {bid} on {qid}")

            sid = q["sectionId"]
            self.assertIn(sid, section_meta_map, f"Invalid sectionId {sid} on {qid}")
            self.assertEqual(q["chapterId"], section_to_chapter[sid], f"Chapter mismatch on {qid}")
            self.assertTrue(q["stem"].strip(), f"Empty stem on {qid}")

            qtype = q["type"]
            self.assertIn(qtype, type_counts)
            type_counts[qtype] += 1
            per_bank_counts[bid][qtype] += 1
            per_bank_counts[bid]["total"] += 1
            per_section_counts[sid][qtype] += 1
            per_section_counts[sid]["total"] += 1

            opt_keys = {opt["key"] for opt in q["options"]}
            self.assertGreaterEqual(len(opt_keys), 2, f"Too few options on {qid}")
            ans = q["answer"]
            self.assertGreaterEqual(len(ans), 1, f"Empty answer on {qid}")
            self.assertTrue(set(ans).issubset(opt_keys), f"Answer keys {ans} not in options {opt_keys} on {qid}")
            if qtype in ("judge", "single"):
                self.assertEqual(len(ans), 1, f"{qtype} question {qid} must have exactly 1 answer key")
            else:
                self.assertGreaterEqual(len(ans), 2, f"multiple question {qid} must have >=2 answer keys")

        self.assertEqual(meta["judgeCount"], type_counts["judge"])
        self.assertEqual(meta["singleCount"], type_counts["single"])
        self.assertEqual(meta["multipleCount"], type_counts["multiple"])

        # Mock exam feasibility check: 50 single + 10 multiple
        self.assertGreaterEqual(type_counts["single"], 50, "Mock exam requires >= 50 single-choice questions")
        self.assertGreaterEqual(type_counts["multiple"], 10, "Mock exam requires >= 10 multiple-choice questions")

        for bid, bmeta in bank_map.items():
            actual = per_bank_counts[bid]
            self.assertEqual(bmeta["judgeCount"], actual["judge"], f"Bank {bid} judgeCount mismatch")
            self.assertEqual(bmeta["singleCount"], actual["single"], f"Bank {bid} singleCount mismatch")
            self.assertEqual(bmeta["multipleCount"], actual["multiple"], f"Bank {bid} multipleCount mismatch")
            self.assertEqual(bmeta["totalCount"], actual["total"], f"Bank {bid} totalCount mismatch")

        for sid, smeta in section_meta_map.items():
            actual = per_section_counts[sid]
            self.assertEqual(smeta["judgeCount"], actual["judge"], f"Section {sid} judgeCount mismatch")
            self.assertEqual(smeta["singleCount"], actual["single"], f"Section {sid} singleCount mismatch")
            self.assertEqual(smeta["multipleCount"], actual["multiple"], f"Section {sid} multipleCount mismatch")
            self.assertEqual(smeta["totalCount"], actual["total"], f"Section {sid} totalCount mismatch")

    def test_knowledge_notes_cover_all_sections(self) -> None:
        q_data = json.loads((SRC_DATA / "questions.json").read_text(encoding="utf-8"))
        n_data = json.loads((SRC_DATA / "knowledge_notes.json").read_text(encoding="utf-8"))

        section_ids = {sec["id"] for ch in q_data["chapters"] for sec in ch["sections"]}
        notes_sections = n_data["sections"]
        self.assertEqual(set(notes_sections.keys()), section_ids)

        for sec_id, sec_note in notes_sections.items():
            self.assertTrue(sec_note.get("title"), f"Missing title in {sec_id}")
            points = sec_note.get("points")
            self.assertTrue(points, f"Missing points in {sec_id}")
            seen_point_ids: set[str] = set()
            for pt in points:
                pid = pt["id"]
                self.assertNotIn(pid, seen_point_ids, f"Duplicate point id {pid}")
                seen_point_ids.add(pid)
                content = pt.get("content", "")
                self.assertEqual(
                    content.count("{{"),
                    content.count("}}"),
                    f"Unbalanced cloze braces in {pid}",
                )

    def test_questions_have_explanations_and_valid_note_point_ids(self) -> None:
        q_data = json.loads((SRC_DATA / "questions.json").read_text(encoding="utf-8"))
        n_data = json.loads((SRC_DATA / "knowledge_notes.json").read_text(encoding="utf-8"))
        valid_ids_by_sec = {
            sec_id: {pt["id"] for pt in sec_note["points"]}
            for sec_id, sec_note in n_data["sections"].items()
        }

        for q in q_data["questions"]:
            qid = q["id"]
            sid = q["sectionId"]
            expl = (q.get("explanation") or "").strip()
            self.assertGreaterEqual(len(expl), 20, f"Missing/too-short explanation on {qid}")
            npids = q.get("notePointIds") or []
            self.assertTrue(1 <= len(npids) <= 2, f"Invalid notePointIds count on {qid}: {npids}")
            for pid in npids:
                self.assertIn(pid, valid_ids_by_sec[sid], f"Invalid notePointId {pid} on {qid} ({sid})")

    def test_jingxuan_curated_bank_coverage(self) -> None:
        q_data = json.loads((SRC_DATA / "questions.json").read_text(encoding="utf-8"))
        n_data = json.loads((SRC_DATA / "knowledge_notes.json").read_text(encoding="utf-8"))

        banks = {b["id"]: b for b in q_data["banks"]}
        self.assertIn("jingxuan", banks, "Missing curated bank 'jingxuan'")

        jingxuan_qs = [q for q in q_data["questions"] if q["bankId"] == "jingxuan"]
        self.assertGreater(len(jingxuan_qs), 0)
        self.assertLessEqual(len(jingxuan_qs), 650, f"jingxuan exceeds 650 items: {len(jingxuan_qs)}")

        single_cnt = sum(1 for q in jingxuan_qs if q["type"] == "single")
        multi_cnt = sum(1 for q in jingxuan_qs if q["type"] == "multiple")
        self.assertGreaterEqual(single_cnt, 50, "jingxuan must have >= 50 single-choice questions")
        self.assertGreaterEqual(multi_cnt, 10, "jingxuan must have >= 10 multiple-choice questions")

        all_chapter_ids = {ch["id"] for ch in q_data["chapters"]}
        covered_chapters = {q["chapterId"] for q in jingxuan_qs}
        self.assertEqual(covered_chapters, all_chapter_ids, "jingxuan must cover 100% of chapters")

        all_section_ids = {sec["id"] for ch in q_data["chapters"] for sec in ch["sections"]}
        covered_sections = {q["sectionId"] for q in jingxuan_qs}
        self.assertEqual(covered_sections, all_section_ids, "jingxuan must cover 100% of sections")

        all_point_ids = {
            pt["id"]
            for sec_note in n_data["sections"].values()
            for pt in sec_note["points"]
        }
        covered_points = {pid for q in jingxuan_qs for pid in (q.get("notePointIds") or [])}
        self.assertEqual(covered_points, all_point_ids, "jingxuan must cover 100% of knowledge points")

    def test_no_watermarks_in_questions_and_notes(self) -> None:
        forbidden = (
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
        for filename in ("questions.json", "knowledge_notes.json"):
            text = (SRC_DATA / filename).read_text(encoding="utf-8").lower()
            for marker in forbidden:
                self.assertNotIn(
                    marker.lower(),
                    text,
                    f"Forbidden watermark/ad substring {marker!r} found in {filename}",
                )


if __name__ == "__main__":
    unittest.main()
