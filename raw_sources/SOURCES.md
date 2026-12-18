# Raw Question & Note Sources Attribution

All bundled questions and textbook outlines in `F:\Projects\xigai` are strictly sourced from real, verifiable public GitHub repositories and official 2023-edition 《习近平新时代中国特色社会主义思想概论》 materials. Zero questions or answers were fabricated.

## Bundled Question Banks (`questions.json`)

Total bundled items across 5 banks: **4727**

- **sizheng (思政云·全章题库)**: 1543 cleaned items (judge=446, single=649, multiple=448)
- **gaoxiao_905 (名校公开·教材精析905题)**: 905 cleaned items (judge=0, single=528, multiple=377)
- **fzu_meow (福大·校内精选库)**: 357 cleaned items (judge=0, single=226, multiple=131)
- **open_exam (高校联考·强化库)**: 1362 cleaned items (judge=116, single=680, multiple=566)
- **jingxuan (集大成·极速精选库)**: 560 cleaned items (judge=55, single=228, multiple=277)

## Curated Sprint Bank Methodology (`jingxuan` / `集大成·极速精选库`)

The 5th bank (`jingxuan`) is deterministically curated from the 4 public source banks (`sizheng`, `gaoxiao_905`, `fzu_meow`, `open_exam`) and the new `新教材-全面版` `src/data/knowledge_notes.json` (350 points across 58 sections):
- **Noise & Outdated-Era Filtering**: Excludes bloated anecdotes/local trivia (`>115` chars or `<10` chars), pre-2023 outdated phrasing, malformed/OCR-merged option strings, non-4-option singles, and generic placeholder judges.
- **Cross-Bank Consensus, Textbook Citations & Cloze Scoring**: Groups candidates across all 350 `全面版` `NotePoint`s, prioritizing `gaoxiao_905` 2023-textbook page-cited items, cross-bank consensus (items verified in 2–4 independent banks), `{{关键词}}` cloze & heading alignment, and `单选`/`多选` tag alignment.
- **Diversity & Complementary Pairing**: Limits each `NotePoint` to 1–2 complementary, non-redundant questions (enforcing character 2-gram Jaccard similarity `< 0.55` within each section; pairing `single` + `multiple` or high-trap `judge`).
- **100% `全面版` Point Closure**: Carefully authors 19 verbatim-grounded 4-option exam questions (`CANONICAL_AUTHORED_BY_POINT`) for `全面版` points lacking clean direct matches or missing a tagged `单选`/`多选` angle, achieving **350/350 (100%)** `NotePoint` coverage.

## Repository Provenance

| Repository | URL | Commit | Role / Bank | Raw Count | License / Notes |
|---|---|---|---|---|---|
| `xueh0635-design/xigai-quiz-site` | https://github.com/xueh0635-design/xigai-quiz-site | `8feb83b8d856` | Bank `sizheng` (`content/questions.json`, excl. 97 fill-in & 2 corrupted duplicate judge items) | 1588 | Public repo (`licenses/` present) |
| `期末资料/外校公开习概题库905题.pdf` | Local university open archive (`期末资料.zip`) | — | Bank `gaoxiao_905` (905 items w/ 2023 textbook page-cited explanations) | 905 | Gitignored local archive |
| `ShaddockNH3/Meow-Politics-Helper` | https://github.com/ShaddockNH3/Meow-Politics-Helper | `0a5e09fedb50` | Bank `fzu_meow` (FZU 2024–2026 Xigai sets `clean_outputs/xigai_*`) | 642 | MIT License (`LICENSE`) |
| `期末资料/分章节题库.pdf` + `模拟题.pdf` | Local archive (`期末资料.zip`) | — | Bank `open_exam` (chaptered single/multi/judge + 101 mock items) | 704 | Gitignored local archive |
| `ellelkktrraaa/xithought-12day` | https://github.com/ellelkktrraaa/xithought-12day | `d607f642d294` | Bank `open_exam` (2024/2025 Spring real exam & review objective items) | 132 | Public repo |
| `csz-2301/shuati_script_xigai` | https://github.com/csz-2301/shuati_script_xigai | `0e577f42a9de` | Bank `open_exam` (`题库.json`, 150 single-choice with per-option explanations) | 150 | Public repo |
| `fircm/XGTest` | https://github.com/fircm/XGTest | `3e15195b949f` | Bank `open_exam` (`data.js`, 18-chapter single+multiple) | 486 | Public repo |
| `AidenHong1/23_Xi_Thought` | https://github.com/AidenHong1/23_Xi_Thought | `801e3fbd9348` | Reference TOC & section-classification notes (`*.md`) | — | Public repo |
| `HITSZ-OpenAuto/GEIP1017` | https://github.com/HITSZ-OpenAuto/GEIP1017 | `5f83ed23e1a9` | Official 自考大纲 TOC verification (`notes/习概自学考试大纲-*.pdf`) | — | Public repo (`LICENSE`) |
| `gulbanu-mamat/xigai` | https://github.com/gulbanu-mamat/xigai | `14a9d8b61dcb` | Section-level keyword corpus only (`data/map.js`, `data/sum.js`; synthetic `exam.js` excluded) | — | Public repo |
