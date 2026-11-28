# Supply-Chain Security & CI Scanning

This document describes what security checks run in this repository, when they execute, and why specific scanners are included or intentionally omitted.

## Lifecycle: When Each Check Runs

1. **Release Cooldown (Day 0–3):** `.github/dependabot.yml` enforces `cooldown.default-days: 3` for GitHub Actions and Docker updates.
2. **Pull Request (`on: pull_request` → `main`):** Security workflows run on the PR head commit whenever `.github/workflows/**` changes.
3. **Merge to `main` (`on: push` → `main`):** Security workflows run again on `main` (updating GitHub **Security → Code scanning**), and the container build workflow signs published image digests keyless via Cosign.

## Active Scanners

| Scanner | Workflow / Source | Trigger | Scope | Fails CI on Findings? | Code Scanning (SARIF) |
| --- | --- | --- | --- | --- | --- |
| **zizmor** | `.github/workflows/workflow-security.yml` | PR, `push` to `main`, daily `03:17 UTC`, manual on `.github/workflows/**` | `.github/workflows/**` (SHA pinning, template injection, permissions) | Yes | Yes (public repo) |
| **osv-scanner** | `.github/workflows/workflow-security.yml` | PR, `push` to `main`, daily `03:17 UTC`, manual on `.github/workflows/**` | `.github/workflows/*.yml` against OSV.dev + OpenSSF Malicious Packages (`MAL-*`) | Yes (`fail-on-vuln: true`) | Yes (public repo) |
| **Socket Security** | GitHub App | Every PR, `push` to `main`, daily `03:17 UTC`, manual | Supply-chain risk signals | PR status check | Socket Dashboard |
| **GitGuardian** | GitHub App | Every PR, `push` to `main`, daily `03:17 UTC`, manual | Secret leak detection | PR status check | GitGuardian Dashboard |

## Why `guarddog` and `trivy fs` Are Not Used Here

- **No `guarddog`:** `guarddog` performs heuristic malware analysis on PyPI/npm lockfiles (`requirements.txt`, `package-lock.json`). This container image repository has no Python or npm lockfiles.
- **No `trivy fs` (`--vuln-type library`):** Without application lockfiles there are no library packages for `trivy fs` to scan; GitHub Actions workflows are covered by `zizmor` + `osv-scanner`.

## Scheduled Scans

All workflow and dependency security scans also run daily at `03:17 UTC` (`schedule: cron: "17 3 * * *"`) and on manual `workflow_dispatch` so newly disclosed CVEs or malicious packages (`MAL-*`) are caught even without new commits.
