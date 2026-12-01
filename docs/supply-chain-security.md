# Supply-Chain Security & CI Scanning

This document describes what security checks run in this repository, when they execute, and why specific scanners are included or intentionally omitted.

## Lifecycle: When Each Check Runs

1. **Release Cooldown (Day 0–3):**
   - `.github/dependabot.yml` enforces `cooldown.default-days: 3` for GitHub Actions and Docker base image updates.
   - `.github/workflows/update-pins.yml` (`.github/update-pins.py`) enforces a fail-closed 3-day upstream release cooldown for Sunshine, GNOME Shell extensions, and `wack-shell`, and proposes updates via pull request instead of pushing directly to `main`.
2. **Pull Request (`on: pull_request` → `main`):** Security workflows (`zizmor`, `osv-scanner`) and lint checks (`shellcheck`, `actionlint`) run on every PR.
3. **Merge to `main` (`on: push` → `main`) & Daily Rebuild (`04:23 UTC`):** Security workflows gate the build, Trivy blocks publishing on fixable `HIGH`/`CRITICAL` vulnerabilities, and published image digests are signed keyless via Cosign and attested with SLSA build provenance and a CycloneDX SBOM in GHCR via `actions/attest`.

## Active Scanners & Attestations

| Control | Workflow / Source | Trigger | Scope | Fails CI on Findings? | Code Scanning / Registry |
| --- | --- | --- | --- | --- | --- |
| **zizmor** | `.github/workflows/workflow-security.yml` | PR, `push` to `main`, daily `03:17 UTC` & `04:23 UTC`, manual | `.github/workflows/**` (SHA pinning, template injection, permissions) | Yes | SARIF (Code scanning) |
| **osv-scanner** | `.github/workflows/workflow-security.yml` | PR, `push` to `main`, daily `03:17 UTC` & `04:23 UTC`, manual | `.github/workflows/*.yml` against OSV.dev + OpenSSF Malicious Packages (`MAL-*`) | Yes (`fail-on-vuln: true`) | SARIF (Code scanning) |
| **Trivy** | `.github/workflows/build.yml`, `.github/workflows/scan-published.yml` | `push` to `main`, daily `03:43 UTC` & `04:23 UTC`, manual | Fixable `HIGH`/`CRITICAL` OS & library CVEs in built and published images | Yes (`exit-code: '1'`) | Build gate & summary |
| **Cosign & `actions/attest`** | `.github/workflows/build.yml` | `push` to `main`, daily `04:23 UTC`, manual | Keyless image digest signature + SLSA build provenance + CycloneDX SBOM attestation | Yes | GHCR OCI referrers & GitHub Attestations |
| **Socket Security** | GitHub App | Every PR & `push` to `main` | Supply-chain risk signals | PR status check | Socket Dashboard |
| **GitGuardian** | GitHub App | Every PR & `push` to `main` | Secret leak detection | PR status check | GitGuardian Dashboard |

## Why `guarddog` and `trivy fs` Are Not Used Here

- **No `guarddog`:** `guarddog` performs heuristic malware analysis on PyPI/npm lockfiles (`requirements.txt`, `package-lock.json`). This container image repository has no Python or npm lockfiles.
- **No `trivy fs` (`--vuln-type library`):** Without application lockfiles there are no library packages for `trivy fs` to scan; GitHub Actions workflows are covered by `zizmor` + `osv-scanner`, and built container images are scanned by Trivy.

## Scheduled Scans & Rebuilds

- **03:17 UTC (daily):** `workflow-security.yml` (`zizmor` + `osv-scanner`) and `update-pins.yml` (opens/updates a PR for upstream pins older than 3 days).
- **03:43 UTC (daily):** `scan-published.yml` re-scans the currently published `:latest` image against the latest Trivy advisory database.
- **04:23 UTC (daily):** `build.yml` checks Debian package indexes and rebuilds/re-publishes only if indexes changed since the last successful scheduled build.
