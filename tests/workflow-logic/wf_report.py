"""The write side of this suite's encoding contract: a reporter that cannot
crash while it is naming a failure.

WHY THIS IS A MODULE OF ITS OWN
    `wf_extract.load_workflow` closed the READ side of exactly this problem --
    its own comment describes this failure mode -- and the write side was never
    closed (#1499). The helper does not live in `wf_extract` because 45 of the
    158 reporting modules do not import it, and `wf_extract` imports `yaml`:
    hosting it there would hand those 45 modules a third-party dependency they
    do not otherwise have, so a host without PyYAML would turn a reporting fix
    into an import error. This module is stdlib-only and imports nothing but
    `sys`.

WHAT WENT WRONG WITHOUT IT
    158 modules end in the same shape:

        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {e}")

    Assertion messages here routinely interpolate whole fixture dicts, and this
    suite's fixtures carry characters outside cp1252 -- U+1F6A8 (the alert
    siren) in 740's alert titles, arrows, em-dashes, box-drawing. On a Windows
    cp1252 console that `print` raises `UnicodeEncodeError` *inside the handler
    that caught the assertion*, so the module dies at the instant it tries to
    name the failure: no FAIL line is emitted, the `sys.exit(1 if failures else
    0)` beneath the loop never runs, and every later test is never attempted. A
    `grep -c FAIL` scorer therefore reads a red module as green, and the signal
    degrades as the breakage grows -- the earlier the first failure, the less of
    the roster survives.

    `run_all.py` is immune and documents why (it pins the child's
    `PYTHONIOENCODING` and reconfigures its own streams), so CI was never
    affected. The hazard is a module run DIRECTLY, which is how a reviewer or an
    agent iterates on one module, and where the per-module counts quoted in PR
    bodies come from. Ledger L318.

WHAT THIS DOES, AND WHAT IT DELIBERATELY DOES NOT
    It relaxes the error handler and nothing else. The stream's *encoding* is
    left alone: forcing UTF-8 onto a cp1252 console mojibakes the characters it
    could already render, which trades a lost line for an unreadable one. The
    `backslashreplace` handler is chosen over `replace` because its output still
    names the codepoint, so the message stays diagnosable and greppable, whereas
    `?` discards it.

    It changes no output wherever the streams already encode everything --
    notably under `run_all.py`, whose children run with
    `PYTHONIOENCODING=utf-8`, so the substituting handler can never fire there.
    Exit codes are untouched in every case: this only decides whether the
    reporter survives long enough to reach `sys.exit`.
"""

from __future__ import annotations

import sys

# The error handlers that cannot raise on encode, whatever the stream's
# encoding is. Everything else is replaced, and the list is a safe-list rather
# than a "strict"-only test on purpose: `surrogateescape` -- the default
# handler on a POSIX host, and the one a casual reading assumes is already
# lenient -- substitutes only lone surrogates, so over a cp1252 stream it
# raises on U+1F6A8 exactly as `strict` does. Testing for "strict" alone would
# leave that host reporting nothing while looking handled.
_NEVER_RAISES = frozenset(
    {"replace", "backslashreplace", "xmlcharrefreplace", "namereplace", "ignore"}
)


def harden_report_streams() -> None:
    """Relax `sys.stdout`/`sys.stderr` so a report can never raise.

    Call it as the first statement of a module's `__main__` block, before the
    reporting loop. Idempotent, and safe to call when the streams are not
    `TextIOWrapper`s (a captured `StringIO`, a detached stream, `pythonw`'s
    `None`): every failure mode leaves the streams as they were, because a
    helper whose job is to keep the reporter alive must not become the thing
    that kills it.
    """
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            # A stream whose handler already cannot raise is left exactly as it
            # is, so a caller that chose `replace` keeps it.
            if getattr(stream, "errors", "") in _NEVER_RAISES:
                continue
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            # AttributeError: no reconfigure, i.e. not a TextIOWrapper.
            # ValueError: detached or closed. OSError: an unusual stream
            # refusing reconfiguration.
            pass


def run_module_tests(tests, skip=None) -> int:
    """Run every test, report each, and return the failure count.

    Available so a new module does not have to paste the loop again; the
    encoding fix above is independent of it and does not require it.

    `skip`, when given, is called with each test function and returns a reason
    string to skip it, or None to run it.

    `SystemExit` is not an `Exception`, so `except Exception` would let one test
    end the module and leave the rest unnamed -- the truncated-roster shape
    (L194/L314). `KeyboardInterrupt` is re-raised so Ctrl-C does not cost one
    interrupt per test.
    """
    harden_report_streams()
    failures = 0
    for t in tests:
        reason = skip(t) if skip else None
        if reason:
            print(f"  SKIP {t.__name__} ({reason})")
            continue
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:2000]}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # SystemExit is not an Exception
            failures += 1
            print(f"  FAIL {t.__name__}: unexpected {type(e).__name__}: {str(e)[:2000]}")
    return failures
