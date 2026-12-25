# Code Review and Bug Fixing with TDD

## Workflow Summary

When fixing bugs in existing code, follow this order:

1. **Create separate test file** — never mix tests with source
2. **Run tests on original code** — establish baseline (capture failures)
3. **Fix bugs** — make targeted changes to source
4. **Re-run all tests** — verify fixes work
5. **Add edge case tests** — empty state, boundaries, mutations
6. **Verify with actual execution** — NEVER assume tests pass

## Key Rules

### Always Run Tests

- **Before fixing**: Run tests to see what fails
- **After fixing**: Run tests to verify they pass
- **Never claim success without running**: `terminal("python -m unittest test_file -v")`

### Edge Cases to Test

| Category | Examples | Test Pattern |
|----------|----------|-------------|
| Empty state | Empty list, null values, division by zero | `test_get_statistics_empty()` |
| Whitespace | `"   "`, `"\t"`, `"\n"` | `test_add_task_whitespace_title()` |
| Boundaries | Priority 1-5, min/max values | `test_priority_boundary()` |
| Mutations | Modifying returned dicts/lists | `test_add_task_mutable_return()` |
| Idempotency | Delete then add, ID uniqueness | `test_id_uniqueness_after_delete()` |
| Error handling | Invalid IDs, non-existent tasks | `test_delete_nonexistent_task()` |

### Test Organization

```
hermes_debug_test/
├── task_manager.py           # Source code (DO NOT TEST THIS FILE)
├── test_task_manager.py      # Original tests (baseline)
├── test_task_manager_fixed.py # Tests after fix (comparison)
└── test_task_manager_final.py # Final comprehensive tests
```

**Why separate files?**
- Tests should be in dedicated `test_*.py` files
- Source file should NOT be named `test_*.py`
- Multiple test files allow comparison and iteration

## Common Pitfalls

### "I'll run the tests later"

**WRONG.** The test MUST be run immediately after fixing to know if it works.

**Pitfall:** Untested fixes are unverified guesses. You don't know if your fix:
- Actually fixes the bug
- Introduces regressions elsewhere
- Is the right solution

**Rule:** Fix → Run Test → See Result → Proceed

### "The tests look right, I'll run them after committing"

**WRONG.** Committing untested code is the definition of technical debt.

**Pitfall:** You'll spend 3x more time debugging in production than testing before.

### "I manually tested the edge cases, don't need tests"

**WRONG.** Manual testing is ad-hoc and forgettable.

**Pitfall:** Manual testing:
- No record of what was tested
- Easy to forget cases under pressure  
- "It worked when I tried it" ≠ comprehensive
- Can't be automated or re-run

**Rule:** Automated tests are systematic. They run the same way every time.

### "Testing implementation details"

**WRONG.** Test behavior, not implementation.

**Example (BAD):**
```python
def test_add_task_returns_task_with_id(self):
    task = manager.add_task("Test")
    self.assertIn("id", task)  # Testing implementation detail
```

**Example (GOOD):**
```python
def test_add_task_returns_unique_id(self):
    task1 = manager.add_task("Test 1")
    task2 = manager.add_task("Test 2")
    self.assertNotEqual(task1["id"], task2["id"])  # Testing behavior
```

## Verification Checklist

Before marking code review complete:

- [ ] Created separate test file (`test_*.py`)
- [ ] Ran tests on original code (captured baseline failures)
- [ ] Fixed all identified bugs
- [ ] Re-ran ALL tests (not just fixed tests)
- [ ] Added edge case tests (empty, boundaries, mutations)
- [ ] Verified with actual `terminal()` execution
- [ ] All tests pass (output shows `OK`)

**If you can't check all boxes:** You didn't complete the review. Fix it.

## Example Session Results

| Stage | Tests | Failures | Errors |
|-------|-------|----------|--------|
| Original code | 12 | 2 | 2 |
| After fixes | 13 | 0 | 0 |

**Original failures:**
- `test_add_task_whitespace_title` — ValueError not raised
- `test_get_pending_tasks` — Wrong sort order
- `test_complete_task` — Wrong expectation
- `test_get_statistics_empty` — ZeroDivisionError

**All tests passing after fixes:**
- Added edge case test for unique IDs after delete
- Fixed all 4 bugs
- Updated test expectations to match correct behavior

**Rule:** Don't just fix code. Fix code AND tests. Tests prove the fix.
