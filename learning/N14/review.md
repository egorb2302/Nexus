# N14 verification and upgrade

Baseline `2f9bde2`. Local single-owner scope. The N14 surface is the HTTP API and a disposable command-line demo. The [owner exercise](index.md) remains available for a separate experiment.

## Existing installation

Use the default personal Compose project and the original N13 database at schema 0009. Stop the worker, scheduler and any other writers. Leave the database running. Before starting N14 Compose services, run `python scripts/upgrade_knowledge.py` from the repository root. This procedure is for small local databases. The archive is held in memory.

The helper checks the active volume and schema and refuses an existing destination. It stops the API, uses pg_dump in custom format, starts only the new database and restores in one transaction. It compares workflow content, schema and counts of sources and runs. After verification, use the normal editor startup in [README](../../README.md#open-the-visual-editor). The API applies migration 0010. Fresh installations start directly.

If a fresh destination was created by mistake, stop the new services without removing volumes. Keep both volumes. Run the original N13 Compose configuration from revision `2f9bde2` under project name `nexus-personal` to reopen `nexus-personal_data` on PostgreSQL 18 Alpine. Verify the original workflow list. Save separate logical backups before reconciling any writes made on the new installation. Restore the original archive into a separate empty pgvector database for recovery. Never mount the Alpine database directory directly into the Debian image. Avoid `down -v` on the personal project. Rolling back to the original volume does not carry over later edits.

## Local result

The running N13 installation was upgraded from 0009. The original and restored workflow content checksums matched for one workflow, with no sources or runs. Both named volumes remain. After API restart, schema 0010, vector extension 1.0.0, editor HTTP 200, healthy database and ready API were verified. The personal collection list is empty. The old-volume rollback procedure was documented but not executed.

## Synthetic evaluation

The disposable exercise used 12 notes, six queries and per-query relevance sets. Each score is the fraction of relevant document keys retrieved in the top five. The final row gives equal weight to each query.

| Query | Lexical | Hybrid |
| --- | ---: | ---: |
| kubernetes | 0.50 | 1.00 |
| postgres | 0.50 | 1.00 |
| qa | 0.50 | 1.00 |
| monitoring | 0.50 | 1.00 |
| calendar | 1.00 | 1.00 |
| spending | 1.00 | 1.00 |
| Macro Recall@5 | 0.667 | 1.000 |

Four queries explicitly exercise built-in aliases. These results establish fixture behavior only. The hybrid method uses exact cosine distance over scoped pgvector rows, a lexical score and a concept overlap check. This small corpus does not measure learned semantic generalization or large-scale ranking performance.

The vacancy fixture contained two copies of one opening. The monitor produced one local draft, matched Python and identified PostgreSQL as missing. It sent nothing. Citation URLs were resolved and deletion and revocation were exercised on disposable volumes.

## Verification

- Ruff, mypy on 81 files, 151 Python unit tests, 108 PostgreSQL integration cases, 17 web unit tests and 11 Playwright cases passed. The browser round trip restored and published a workflow.
- Integration coverage includes foreign workspace denial, same-key documents across two collections, current grants, stale revisions, duplicate commands, replacement, physical chunk deletion, preservation of untouched citations, revocation and career matching.
- The standalone demo built and ran on a disposable stack. The final regression used the current sources and migrations mounted read-only on the installed API image. A separate local image rebuild was blocked by the machine's concurrent build guard. Both API and queue Compose configurations validated.
- Independent review confirmed the migration preflight, document-level revision behavior and structured skill matching. No private inputs, external sends, paid services, remote push or production release. The owner pilot, N13 human transfer and N10 release findings remain open.
