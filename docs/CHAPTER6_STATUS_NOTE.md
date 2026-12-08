# Chapter 6 (Evaluation): status note (2026-12-09)

First draft in `thesis/content/ch06_evaluation.tex`, for review. About 12 pages (21-32); the thesis
compiles with tectonic without errors.

## What it covers
6.1 setup; 6.2 datasets and metrics; 6.3 notebook pilot (RQ2 scope, RQ1 repair, lever experiment); 6.4 HG2.9K with the
comparison table; 6.5 EnvBench (results, relation to the paper, variance, replay); 6.6 transparency (RQ3, `qibocal`
excerpt, what the labels do not say); 6.7 cost, including the transparency-overhead paragraph; 6.8 second model
(placeholder); 6.9 threats; 6.10 summary.

## Open TODOs in the chapter
1. No citation for the model (Qwen3.6-35B-A3B): no bibliography entry yet.
2. ReadPyE's own HG2.9K figure: still not accessible.
3. PLLM's 1,583 as the ten-run aggregate: inferred from the paper.
4. PLLM's threats-to-validity section: not read in full, not cited.
5. **6.8 SAIA comparison: not run.** The page shows one line saying so.

## Please check: points that go beyond or differ from the brief
- **The pilot sample was drawn only from failures labelled dependency-related** (18 A, 4 C, 4 D; no E). The chapter says
  so. "Two thirds are not package problems" is about these 25, and falls to about half if shell commands count as
  dependency failures. Worth discussing with the supervisor, because RQ2 rests on it.
- **`HG2K_RESULTS.md` section 7 has an inconsistency:** it counts the syntax errors as walls met "once the imports are
  resolved", but its section 5 says imports are never reached then. The chapter uses only the 70 other runtime errors.
  The results file itself is unchanged.
- **Transparency cost** is stated as "negligible by design", explicitly not as a measurement.
- **Model build:** the chapter says it cannot be established.

## Chapter 1 now disagrees with Chapter 6 (not edited)
- Section 1.5 lists "a comparison against the tools of the literature on a common benchmark" and "environments for
  arbitrary repositories at scale" as out of scope, and calls the evaluation a pilot with one seed. Chapter 6 reports
  HG2.9K and EnvBench.
- Contribution 5 mentions only the pilot.
- The research-question table maps RQ3 to Chapters 4 and 5 only; Chapter 6 also answers it.

## Depends on chapters not yet written
Chapter 6 refers to the cause taxonomy "of Chapter 2" and to grounding and verification "introduced in Chapter 4".

## How the numbers were checked
Each section names its source files in a comment. A script confirmed that the numbers in the chapter occur in those
sources; that shows presence, not that each is used in the right place, so spot-check the tables.
