## Instruction Title: Update Backend Capabilities

---

## Source of Truth

`docs/Backend Capabilities.md` is **auto-generated** from live code — do **not** edit it manually.

1. **Backend capabilities**: Decorate public methods on `backend.service.DotaCoreService` using `@capability(...)` from `backend.capabilities`.
   - Use domain-grouped IDs (`<domain>.<action>`).
   - Provide full metadata (`name`, `domain`, `description`, optional `required_ui_hooks`, `runtime_note`, `probe`, `status`, `since`) on the primary method, and tag companion methods with `@capability("<domain>.<action>")`.
2. **Frontend declarations**: Register each frontend's supported capability IDs in `frontend.registry.register_ui(..., capabilities=..., ui_class=...)` (or via a `capabilities` attribute on the registered app class).
3. **Regenerate docs**:
   ```bash
   python scripts/generate_capabilities.py
   ```
4. **Verify drift & contracts**:
   ```bash
   python scripts/generate_capabilities.py --check
   pytest tests/test_capabilities.py
   ```
   `tests/test_capabilities.py` fails automatically if any public `DotaCoreService` method lacks `@capability`, a frontend declares an unknown ID or omits required `BaseUI` hooks, or `docs/Backend Capabilities.md` is out of date.
5. **JSON manifest for automation / non-Python frontends**:
   ```bash
   python scripts/generate_capabilities.py --json --check-runtime
   ```
