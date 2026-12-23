## Instruction Title: Update CLI Arguments Documentation

---

## Source of Truth

`docs/CLI Arguments.md` is **auto-generated** from live code — do **not** edit it manually.

1. **CLI argument definitions**: Define, update, or remove CLI flags, aliases, help text, argument groups, and usage examples inside `dotacore.build_parser()` in `dotacore.py`.
2. **Regenerate docs** whenever any CLI argument, alias, default, validation behavior, or example changes:
   ```bash
   python scripts/generate_cli_docs.py
   ```
3. **Verify drift & spec integrity**:
   ```bash
   python scripts/generate_cli_docs.py --check
   pytest tests/test_cli_docs.py
   ```
   `tests/test_cli_docs.py` fails automatically if `docs/CLI Arguments.md` is missing or out of sync with `dotacore.build_parser()`.
4. **JSON manifest for automation / tooling**:
   ```bash
   python scripts/generate_cli_docs.py --json
   ```
