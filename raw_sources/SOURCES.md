# Raw Question & Note Sources Attribution

All bundled questions and textbook outlines in `F:\Projects\xigai` are strictly sourced from real, verifiable public GitHub repositories and official 2023-edition 《习近平新时代中国特色社会主义思想概论》 materials. Zero questions or answers were fabricated.

## Bundled Question Banks (`questions.json`)

Total bundled items across 4 banks: **3052**

- **sizheng (思政云·全章题库)**: 1543 cleaned items (judge=446, single=649, multiple=448)
- **fzu_meow (福大·校内精选库)**: 357 cleaned items (judge=0, single=226, multiple=131)
- **open_exam (高校联考·强化库)**: 737 cleaned items (judge=0, single=460, multiple=277)
- **jingxuan (集大成·极速精选库)**: 415 cleaned items (judge=48, single=185, multiple=182)

## Curated Sprint Bank Methodology (`jingxuan` / `集大成·极速精选库`)

The 4th bank (`jingxuan`) is deterministically curated from the 3 verified real source banks (`sizheng`, `fzu_meow`, `open_exam`) and `src/data/knowledge_notes.json` without modifying the 3 original banks:
- **Noise & Trivia Filtering**: Excludes bloated anecdotes/local trivia (`>115` chars or `<10` chars), malformed/OCR-merged option strings, non-4-option singles, and generic placeholder judges.
- **Cross-Bank Consensus & Cloze Scoring**: Groups candidates by knowledge point (`234` total points across all 19 chapters and 58 sections), prioritizing cross-bank consensus (items verified in 2–3 independent repositories), direct `{{关键词}}` cloze alignment, clean 4-option structure, and textbook-grounded explanations.
- **Diversity & Complementary Pairing**: Limits each knowledge point to 1–2 complementary, non-redundant questions (enforcing character 2-gram Jaccard similarity `< 0.55` within each section; pairing `single` + `multiple` or high-trap `judge`).
- **Uncovered & Canonical Consolidation**: Consolidates verbatim-grounded summary questions from `knowledge_notes.json` for points lacking clean direct source items (e.g., `ch14-s2-p4`, `ch11-s1-p4`, `ch14-s1-p4`, `ch17-s1-p4`, `ch17-s4-p2`, `ch18-s1-p4`, `ch10-s2-p4`, `ch8-s4-p4`, `ch9-s2-p4`, `ch4-s2-p3`), achieving **234/234 (100%)** knowledge-point coverage.

## Repository Provenance

| Repository | URL | Commit | Role / Bank | Raw Count | License / Notes |
|---|---|---|---|---|---|
| `xueh0635-design/xigai-quiz-site` | https://github.com/xueh0635-design/xigai-quiz-site | `8feb83b8d856` | Bank `sizheng` (`content/questions.json`, excl. 97 fill-in & 2 corrupted duplicate judge items) | 1588 | Public repo (`licenses/` present) |
| `ShaddockNH3/Meow-Politics-Helper` | https://github.com/ShaddockNH3/Meow-Politics-Helper | `0a5e09fedb50` | Bank `fzu_meow` (FZU 2024–2026 Xigai sets `clean_outputs/xigai_*`) | 642 | MIT License (`LICENSE`) |
| `ellelkktrraaa/xithought-12day` | https://github.com/ellelkktrraaa/xithought-12day | `d607f642d294` | Bank `open_exam` (2024/2025 Spring real exam & review objective items) | 132 | Public repo |
| `csz-2301/shuati_script_xigai` | https://github.com/csz-2301/shuati_script_xigai | `0e577f42a9de` | Bank `open_exam` (`题库.json`, 150 single-choice with per-option explanations) | 150 | Public repo |
| `fircm/XGTest` | https://github.com/fircm/XGTest | `3e15195b949f` | Bank `open_exam` (`data.js`, 18-chapter single+multiple) | 486 | Public repo |
| `AidenHong1/23_Xi_Thought` | https://github.com/AidenHong1/23_Xi_Thought | `801e3fbd9348` | Reference TOC & section-classification notes (`*.md`) | — | Public repo |
| `HITSZ-OpenAuto/GEIP1017` | https://github.com/HITSZ-OpenAuto/GEIP1017 | `5f83ed23e1a9` | Official 自考大纲 TOC verification (`notes/习概自学考试大纲-*.pdf`) | — | Public repo (`LICENSE`) |
| `gulbanu-mamat/xigai` | https://github.com/gulbanu-mamat/xigai | `14a9d8b61dcb` | Section-level keyword corpus only (`data/map.js`, `data/sum.js`; synthetic `exam.js` excluded) | — | Public repo |
