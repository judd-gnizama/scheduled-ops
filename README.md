# scheduled-ops

A small scheduled GitHub Actions job. `ops.yml` runs every 10 minutes; `hunter.py` makes one attempt per run and prints only a generic status line. On success it sets `done=true` and the workflow disables itself. Re-enable it from the Actions tab (or `gh workflow enable ops.yml`) to run again.

## Files

- `.github/workflows/ops.yml` - scheduled job (+ manual `workflow_dispatch` with a `target` choice)
- `hunter.py` - one-attempt script; all identifiers and the SSH public key come from repository secrets, nothing sensitive is printed
- `tests/test_hunter.py` - unit tests that need no SDK (`python -m unittest discover -s tests`)

## Configuration (repository secrets)

`OCI_USER`, `OCI_FINGERPRINT`, `OCI_TENANCY`, `OCI_REGION`, `OCI_KEY` (PEM private key),
`OCI_VCN`, `OCI_SUBNET_NAME`, `OCI_AD`, `OCI_SSH_PUBLIC_KEY`, `HUNTER_TARGET`
(`micro`, `a1-12` or `a1-6`), optional `NOTIFY_WEBHOOK` (Discord-style JSON webhook
that receives the IP/OCID on success).

## Notes

- One attempt per run; out-of-capacity and rate-limit results exit 0 and are retried by the next scheduled run. Auth/parameter errors exit 1 (failed run notification).
- Always Free guards: A1 running + requested <= 4 OCPU / 24 GB; at most 2 `E2.1.Micro` instances; an existing active target is reported as already running (success).
- Scheduled workflows only run on the default branch, and GitHub may start them late or skip a run under load.
