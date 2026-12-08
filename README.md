# AI-Driven Transparent Repair of Software Dependency Configurations

MSc thesis project (Muhammad Ibtisam Tanveer, supervised by Dr. Sheeba
Samuel, MSc Web Engineering / TUC). The tool repairs broken Python
dependency configurations — in notebooks and whole repositories — and
explains every decision it makes, rather than just applying a fix silently.

## Read the thesis

**[Thesis as PDF](thesis/thesis.pdf)** (work in progress, 9 December 2026). Drafted so far: Chapter 1 (Introduction),
Chapter 3 (State of the Art) and Chapter 6 (Evaluation). The other chapters and the abstract are still to be written.

- `code/` — implementation (transparent dependency repair); see
  [`code/README.md`](code/README.md) for the full build, phase by phase
- `docs/` — notes, meeting minutes, documentation
- `thesis/` — thesis sources

## What the tool does

Given a Python project whose environment does not work (a notebook, a script, or a whole repository), the tool runs
it, reads the error, and lets a language model act through a small set of tools: look a package up on PyPI, install
it, change the interpreter, edit the code, and re-run to check. Every action it takes is recorded together with how it
was established: whether the package or version came from the package registry or from the model's own proposal
(*grounding*), and whether a later run succeeded (*verification*). From these two recorded facts the tool derives a
*structured, provenance-based confidence* for each fix, and a **transparency report** lists what was changed, why, and
what a human should check before trusting it. The confidence is a fixed table over the two recorded facts. It is not a
calibrated probability, and it has not been tested against whether each fix is actually correct.

## How to run

Everything is in [`code/`](code/). Setup, the command-line entry points and the tests are described in
[`code/README.md`](code/README.md) (see "Setup" and the sections on the agent, the repository agent, and the
transparency report). A model endpoint is needed to repair anything; the key is read from a gitignored `.env`.
Example transparency reports are in
[`code/evaluation/examples/transparency/`](code/evaluation/examples/transparency/README.md).

## Where things are

- **Thesis:** `thesis/` (LaTeX sources in `thesis/content/`, bibliography in `thesis/references.bib`, compiled
  [PDF](thesis/thesis.pdf)). After changing the sources, rebuild the PDF with `make` in `thesis/` and commit it with them.
- **Evaluation results:** one write-up per dataset, each with its method, limits and open points:
  [`code/ENVBENCH_RESULTS.md`](code/ENVBENCH_RESULTS.md) (EnvBench, Python subset),
  [`code/HG2K_RESULTS.md`](code/HG2K_RESULTS.md) (HG2.9K gists) and the earlier pilot and notebook evaluations listed in
  [`code/PROJECT_STATUS.md`](code/PROJECT_STATUS.md). The scoring rules differ from those of the published numbers on the same
  benchmarks, so the results are not directly comparable to them; the write-ups explain why.
- **Notes and background:** `docs/`.

## Status

Research code for an MSc thesis, not a released tool. Raw result files and downloaded datasets are not in the repository.
