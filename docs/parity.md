# Search parity

Use a disposable or fictional data root. The harness runs the normal daily
entry point twice, once for legacy search and once for review search. By
default it uses the root's profile for both and toggles review mode on the
copies. Pass `--legacy-profile` and `--review-profile` to use separate profiles.

```powershell
python tools/parity/parity.py record --data-root work/demo --at 2026-06-02T10:30:00 --fixtures work/parity/fixtures.json --trace work/parity/before.json
python tools/parity/parity.py replay --data-root work/demo --at 2026-06-02T10:30:00 --fixtures work/parity/fixtures.json --trace work/parity/after.json
python tools/parity/parity.py compare work/parity/before.json work/parity/after.json
```

Create the output directory first. Use the same input data and timestamp
across revisions. `record` calls public sources and the configured planner or
judge. `replay` serves saved answers offline, with an error for any unmatched
request or prompt. If an intentional change introduces a new request or AI
prompt, record the revised case separately and compare the two traces.
The comparison returns exit code 1 for a difference.

The copies start without the daily-run ledger, run snapshots, planner cache
or usage budget. Custom before/copy commands are disabled inside the harness.
Credentials, browser profiles, and environment files should stay outside
fixtures. The copy excludes the engine's credential files, and authenticated
HTTP requests are rejected. Browser fallback, when used, is recorded as a
rendered-page response. Its subresources do not appear in the HTTP trace.

Traces contain ordered engine HTTP requests including raw Workday POST
bodies, AI prompts, job results with decisions, and tracker row changes.
Fixture responses and traces can contain data from the profile or tracker.
Keep them local unless the input is fictional and the output has been reviewed.
