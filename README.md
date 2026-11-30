# Issue Triage Copilot

Maintainers need to know what an issue is, which version it affects, and whether anyone has started work. This tool suggests those labels, flags unreliable answers for review, and presents the results in a read-only dashboard. It uses Python 3.10+, SQLite, and vanilla JavaScript with no runtime dependencies.

![Offline dashboard with 24 synthetic issues. Issue 101 retains two labels flagged for review.](docs/dashboard.png)

*Offline mock demo. The queue shows the last valid labels for issue #101 alongside a review flag.*

**Live Gemini benchmark:** The pipeline matched **70 of 72** reference labels across 24 synthetic issues, including four stage labels assigned by rule. It made **44 calls** on the first pass, **zero** on the unchanged rerun, and **two** after one issue changed. [Benchmark run](https://github.com/chouwwa/issue-triage-copilot/actions/runs/46389307958)

## Quick start

From a clean checkout with Python 3.10 or newer, run the offline demo. It creates a new database using the synthetic fixture and needs no API key.

~~~sh
python -m scripts.demo_cycles --db demo.db
python -m triage_copilot --db demo.db serve
~~~

Open <http://127.0.0.1:8000>. Search for `blank canvas`, filter **Type** to **Bug**, and check **Needs review only**. Save the view, reset the filters, and select your saved view to return to issue **#101**.

## Interview walkthrough

1. **First pass.** Each of the 24 issues has two label groups. Four closed issues get their stage from a state rule, leaving 44 mock calls.
2. **Unchanged rerun.** All 48 groups have validated results with matching fingerprints. The worker skips every group.
3. **One edited issue.** Changing the body of #101 invalidates both of its groups. Two calls update the issue while the other 46 groups stay cached.
4. **Invalid response and recovery.** After another edit, the demo injects an out-of-set answer. Expand #101 to see the retained `bug` and `2.4.1` labels marked for review. In another terminal, run `python -m triage_copilot --db demo.db label --provider mock --rpm 100`. The worker retries one flagged group and skips 47. Select **Refresh data** to see the review flag clear.

| Mock cycle | Classifier calls | Skipped groups | Rule bypasses | Fallback calls |
| --- | ---: | ---: | ---: | ---: |
| First pass | 44 | 0 | 4 | 0 |
| Unchanged rerun | 0 | 48 | 0 | 0 |
| One issue edited | 2 | 46 | 0 | 0 |
| Invalid response injected | 2 | 46 | 0 | 1 |

[Recorded demo telemetry](docs/demo-metrics.json) includes the full run, estimated tokens, and measured local mock latency. Mock token counts are length-based estimates. The injected failure gives an aggregate fallback rate of **1/48 (2.08%)**.

## Offline evaluation (mock classifier)

~~~sh
python -m triage_copilot eval --provider mock
python -W error::ResourceWarning -m unittest discover -s tests -t . -v
node --check triage_copilot/web/app.js
~~~

The expected labels for the synthetic fixture were recorded before the mock classifier was written. The results describe this small fixture.

| Label | Correct / total | Flagged |
| --- | ---: | ---: |
| Issue type | 23 / 24 | 0 |
| Affected version | 24 / 24 | 0 |
| Triage stage | 24 / 24 | 0 |
| **Total** | **71 / 72** | **0** |

Triage stage includes four closed-issue bypasses. On issue **#124**, the classifier returned `question` for a blank-export report because its bug rules missed the wording. The answer passed enum validation, illustrating how an allowed label can still be incorrect. The miss is preserved in the benchmark.

## Pipeline

1. Ingest a fixture or read issues from a GitHub repository. Ingestion skips pull requests.
2. Fingerprint the label group, provider, model, and issue fields. Skip groups with matching, validated results.
3. Apply closed-state bypasses. Run pending groups within the request budget. One call can label several fields in a group.
4. Validate exact enum values or version syntax. Flag missing or invalid fields and retain any prior valid value. Retry flagged groups during a later cycle.
5. Append attempt telemetry and serve the queue through SQLite read-only connections.

The rate budget is per process and tracks a rolling 60-second window. TPM admission uses an estimate and updates with provider-reported usage when available. Use one labeling worker per database for a shared quota. SQLite transactions serialize cache checks and writes while WAL keeps dashboard reads available. The issue body is escaped inside the prompt, and model responses are limited to label data.

## CLI and provider adapters

~~~sh
python -m triage_copilot ingest --fixture data/sample_issues.json
python -m triage_copilot label --provider mock --rpm 100
python -m triage_copilot telemetry
python -m triage_copilot serve
~~~

To read public GitHub issues, use `ingest --github OWNER/REPO --limit 50`. Set `GITHUB_TOKEN` for authenticated reads. Local databases and environment files are ignored by Git.

Set `GEMINI_API_KEY` to enable Gemini, or `OPENAI_API_KEY` and optionally `OPENAI_BASE_URL` for an OpenAI-compatible API. Any issue text you label with a remote provider is sent to that provider. Use the fictional fixture for portfolio runs. Select a model and generation options supported by your API account in [the label config](config/labels.json).

### Live Gemini benchmark

In the GitHub repository, open **Settings → Secrets and variables → Actions** and add a repository secret named `GEMINI_API_KEY`. In **Actions**, select **Live labeling metrics**, choose the default branch, and select **Run workflow**. This workflow runs only when triggered manually and passes the secret only to the benchmark step. It uses the repository's 24 fictional issues.

The benchmark requests Gemini 3.5 Flash-Lite with minimal thinking and a 600-token output limit per response. It runs an initial pass, a no-change pass, and a pass after one edit. A provider error can leave the benchmark incomplete. Check the job summary and download the JSON report for measured accuracy, call counts, token usage, latency, and fallback rate.

On **2026-11-30 UTC**, the workflow completed all three cycles on main at [`a8f36bc`](https://github.com/chouwwa/issue-triage-copilot/commit/a8f36bc3ed6fdba8d78892421becfd7adc4cca86), requesting `gemini-3.5-flash-lite`. [GitHub Actions run and job summary](https://github.com/chouwwa/issue-triage-copilot/actions/runs/46389307958)

| First-pass field | Correct / total | Label source |
| --- | ---: | --- |
| Issue type | 24 / 24 | Gemini |
| Affected version | 24 / 24 | Gemini |
| Triage stage | 22 / 24 | 20 Gemini predictions and 4 closed-issue rule bypasses |
| **Total** | **70 / 72** | **66 / 68 model predictions and 4 / 4 rule labels** |

| Live cycle | Gemini calls | Cached groups skipped | Rule bypasses |
| --- | ---: | ---: | ---: |
| First pass | 44 | 0 | 4 |
| Unchanged rerun | 0 | 48 | 0 |
| One open issue edited | 2 | 46 | 0 |

Across all 46 calls, Gemini reported **10,898 prompt tokens** and **2,144 output tokens**. Attempt latency was **828.90 ms at p95**. The fallback rate was **0/46 (0%)**. Both stage errors passed validation, so neither triggered fallback. Accuracy here measures agreement with this fixture’s reference labels.

API references are available for [GitHub Issues](https://docs.github.com/en/rest/issues/issues#list-repository-issues), [Gemini GenerateContent](https://ai.google.dev/api/generate-content), and [OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create).

MIT © 2026 Waylon Chan
