# Contributing

Contributions, bug reports, and feature suggestions are welcome!

1. Fork the repository and create a feature branch.
2. Install development dependencies: `pip install -e ".[dev]"`
3. Ensure privacy check, lint, and tests pass before opening a pull request:
   - `python scripts/check_sensitive.py`
   - `ruff check src app tests scripts`
   - `pytest -q`
4. Keep sample data strictly fictional (no real company, customer, supplier, or personal names).
5. Step-by-step user guides are kept outside the repository: do not commit `docs/user-guide.md` or a guide PDF (they are listed in `.gitignore`).
