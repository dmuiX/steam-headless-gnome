#!/usr/bin/env python3
"""Check upstream releases for Sunshine and GNOME Shell 48 extensions and update Dockerfile ARGs."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

DOCKERFILE = Path("Dockerfile")
GNOME_SHELL_VERSION = "48"
DEFAULT_COOLDOWN_DAYS = 3
GNOME_EXTENSIONS = [
    ("extension-list@tu.berry", "EXT_EXTENSION_LIST_TAG", "EXT_EXTENSION_LIST_SHA256"),
    (
        "wack-lockscreen-clock@rinzler69-wastaken.github.com",
        "EXT_WACK_LOCKSCREEN_TAG",
        "EXT_WACK_LOCKSCREEN_SHA256",
    ),
    (
        "system-monitor-next@paradoxxx.zero.gmail.com",
        "EXT_SYSTEM_MONITOR_TAG",
        "EXT_SYSTEM_MONITOR_SHA256",
    ),
]


@dataclass(frozen=True)
class PinUpdate:
    component: str
    old_ref: str
    new_ref: str
    published_at: datetime
    sha256: str
    arg_updates: tuple[tuple[str, str], ...]


def _headers(is_github: bool = False) -> dict[str, str]:
    headers = {"User-Agent": "steam-headless-gnome-pin-updater/1.0"}
    if is_github:
        headers["Accept"] = "application/vnd.github+json"
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_json(url: str, is_github: bool = False) -> dict:
    req = urllib.request.Request(url, headers=_headers(is_github=is_github))
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_sha256_and_last_modified(url: str) -> tuple[str, datetime | None]:
    req = urllib.request.Request(url, headers=_headers(is_github=False))
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=120) as resp:
        last_mod_raw = resp.headers.get("Last-Modified")
        while chunk := resp.read(65536):
            h.update(chunk)
    last_mod = parse_http_date(last_mod_raw) if last_mod_raw else None
    return h.hexdigest(), last_mod


def parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_http_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def passes_cooldown(
    component: str,
    published_at: datetime | None,
    now: datetime,
    cooldown: timedelta,
) -> bool:
    if published_at is None:
        print(
            f"{component}: skipping update (missing/unparseable upstream timestamp; "
            f"cannot verify {cooldown.days}-day cooldown)."
        )
        return False
    age = now - published_at
    if age < cooldown:
        remaining = cooldown - age
        hours_left = max(1, int(remaining.total_seconds() // 3600))
        print(
            f"{component}: published {published_at.strftime('%Y-%m-%d %H:%M UTC')} "
            f"is within {cooldown.days}-day cooldown (~{hours_left}h remaining); skipping."
        )
        return False
    return True


def get_arg(text: str, name: str) -> str:
    m = re.search(rf"^ARG {re.escape(name)}=(\S+)\s*$", text, re.M)
    if not m:
        raise ValueError(f"ARG {name} not found in {DOCKERFILE}")
    return m.group(1)


def set_arg(text: str, name: str, value: str) -> str:
    updated, count = re.subn(
        rf"^(ARG {re.escape(name)}=)\S+\s*$",
        lambda m: f"{m.group(1)}{value}",
        text,
        count=1,
        flags=re.M,
    )
    if count != 1:
        raise ValueError(f"Failed to update ARG {name} in {DOCKERFILE}")
    return updated


def check_sunshine(text: str, now: datetime, cooldown: timedelta) -> list[PinUpdate]:
    current_ver = get_arg(text, "SUNSHINE_VERSION")
    release = fetch_json(
        "https://api.github.com/repos/SunshineStream/Sunshine/releases/latest",
        is_github=True,
    )
    tag = str(release.get("tag_name", "")).lstrip("v")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", tag) or tag == current_ver:
        print(f"Sunshine up to date or invalid tag ({current_ver})")
        return []

    published_at = parse_iso_utc(release.get("published_at"))
    if not passes_cooldown(f"Sunshine {tag}", published_at, now, cooldown):
        return []

    expected_name = f"sunshine_{tag}-1+debiantrixie_amd64.deb"
    asset = next(
        (a for a in release.get("assets", []) if a.get("name") == expected_name),
        None,
    )
    if not asset:
        print(f"Sunshine {tag} has no asset named {expected_name}; skipping.")
        return []

    digest = asset.get("digest") or ""
    if digest.startswith("sha256:") and len(digest) == 71:
        sha = digest.split(":", 1)[1]
    else:
        sha, _ = fetch_sha256_and_last_modified(asset["browser_download_url"])

    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError(f"Invalid Sunshine SHA-256 digest: {sha!r}")

    print(f"Sunshine update: {current_ver} -> {tag} ({sha[:12]}...)")
    assert published_at is not None
    return [
        PinUpdate(
            component="Sunshine",
            old_ref=current_ver,
            new_ref=tag,
            published_at=published_at,
            sha256=sha,
            arg_updates=(("SUNSHINE_VERSION", tag), ("SUNSHINE_SHA256", sha)),
        )
    ]


def fetch_gnome_extension_created(uuid: str, ext_version: object) -> datetime | None:
    if not isinstance(ext_version, int):
        return None
    url = (
        f"https://extensions.gnome.org/api/v1/extensions/"
        f"{urllib.parse.quote(uuid, safe='@.-_')}/versions/{ext_version}/"
    )
    try:
        version_info = fetch_json(url)
    except (urllib.error.URLError, json.JSONDecodeError):
        return None
    return parse_iso_utc(version_info.get("created"))


def check_gnome_extensions(
    text: str, now: datetime, cooldown: timedelta
) -> list[PinUpdate]:
    updates: list[PinUpdate] = []
    for uuid, tag_arg, sha_arg in GNOME_EXTENSIONS:
        current_tag = get_arg(text, tag_arg)
        q = urllib.parse.urlencode({"uuid": uuid, "shell_version": GNOME_SHELL_VERSION})
        info = fetch_json(f"https://extensions.gnome.org/extension-info/?{q}")
        new_tag = str(info.get("version_tag", ""))
        if not new_tag.isdigit() or new_tag == current_tag:
            print(f"Extension {uuid} up to date (tag {current_tag})")
            continue

        ext_version = info.get("version")
        if ext_version is None:
            shell_map = info.get("shell_version_map") or {}
            ext_version = (shell_map.get(GNOME_SHELL_VERSION) or {}).get("version")

        published_at = fetch_gnome_extension_created(uuid, ext_version)
        url = (
            f"https://extensions.gnome.org/download-extension/"
            f"{uuid}.shell-extension.zip?version_tag={new_tag}"
        )

        # If the API returned a created timestamp, enforce cooldown before downloading.
        if published_at is not None and not passes_cooldown(
            f"Extension {uuid} (tag {new_tag})", published_at, now, cooldown
        ):
            continue

        sha, last_modified = fetch_sha256_and_last_modified(url)
        if published_at is None:
            published_at = last_modified
            if not passes_cooldown(
                f"Extension {uuid} (tag {new_tag})", published_at, now, cooldown
            ):
                continue

        print(f"Extension {uuid} update: {current_tag} -> {new_tag} ({sha[:12]}...)")
        assert published_at is not None
        updates.append(
            PinUpdate(
                component=f"GNOME Extension `{uuid}`",
                old_ref=f"tag {current_tag}",
                new_ref=f"tag {new_tag}",
                published_at=published_at,
                sha256=sha,
                arg_updates=((tag_arg, new_tag), (sha_arg, sha)),
            )
        )
    return updates


def check_wack_shell(text: str, now: datetime, cooldown: timedelta) -> list[PinUpdate]:
    current_commit = get_arg(text, "WACK_SHELL_COMMIT")
    commit = fetch_json(
        "https://api.github.com/repos/rinzler69-wastaken/wack-shell/commits/HEAD",
        is_github=True,
    )
    new_commit = str(commit.get("sha", ""))
    if not re.fullmatch(r"[0-9a-f]{40}", new_commit) or new_commit == current_commit:
        print(f"wack-shell up to date ({current_commit[:12]})")
        return []

    commit_meta = commit.get("commit") or {}
    committer_dt = parse_iso_utc((commit_meta.get("committer") or {}).get("date"))
    author_dt = parse_iso_utc((commit_meta.get("author") or {}).get("date"))
    timestamps = [dt for dt in (committer_dt, author_dt) if dt is not None]
    published_at = max(timestamps) if timestamps else None
    if not passes_cooldown(f"wack-shell {new_commit[:12]}", published_at, now, cooldown):
        return []

    url = f"https://codeload.github.com/rinzler69-wastaken/wack-shell/tar.gz/{new_commit}"
    sha, _ = fetch_sha256_and_last_modified(url)
    print(f"wack-shell update: {current_commit[:12]} -> {new_commit[:12]} ({sha[:12]}...)")
    assert published_at is not None
    return [
        PinUpdate(
            component="wack-shell",
            old_ref=current_commit[:12],
            new_ref=new_commit[:12],
            published_at=published_at,
            sha256=sha,
            arg_updates=(("WACK_SHELL_COMMIT", new_commit), ("WACK_SHELL_SHA256", sha)),
        )
    ]


def format_summary(updates: list[PinUpdate], cooldown_days: int) -> str:
    lines = [
        "Automated Dockerfile pin update (passed "
        f"{cooldown_days}-day upstream release cooldown).",
        "",
        "| Component | Change | Upstream Published (UTC) | SHA-256 |",
        "| --- | --- | --- | --- |",
    ]
    for item in updates:
        lines.append(
            f"| {item.component} | `{item.old_ref}` → `{item.new_ref}` | "
            f"{item.published_at.strftime('%Y-%m-%d %H:%M')} | `{item.sha256}` |"
        )
    lines.extend(
        [
            "",
            "Review the upstream changes before merging; merging to `main` triggers "
            "the image build, Trivy scan, Cosign signing, and OCI attestations.",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Update pinned Dockerfile ARGs")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Check for updates without modifying Dockerfile",
    )
    parser.add_argument(
        "--cooldown-days",
        type=int,
        default=DEFAULT_COOLDOWN_DAYS,
        help=f"Minimum upstream release age in days (default: {DEFAULT_COOLDOWN_DAYS})",
    )
    parser.add_argument(
        "--summary-file",
        type=Path,
        default=None,
        help="Optional path to write a Markdown summary of applied updates",
    )
    args = parser.parse_args()
    if args.cooldown_days < 0:
        parser.error("--cooldown-days must be >= 0")

    now = datetime.now(timezone.utc)
    cooldown = timedelta(days=args.cooldown_days)

    text = DOCKERFILE.read_text(encoding="utf-8")
    updates: list[PinUpdate] = []
    updates.extend(check_sunshine(text, now, cooldown))
    updates.extend(check_gnome_extensions(text, now, cooldown))
    updates.extend(check_wack_shell(text, now, cooldown))

    if not updates:
        print("All Dockerfile pins are up to date (or within cooldown).")
        return 0

    if args.dry_run:
        print(f"DRY RUN: {len(updates)} component(s) eligible for update.")
        return 0

    updated = text
    for item in updates:
        for name, value in item.arg_updates:
            updated = set_arg(updated, name, value)
    DOCKERFILE.write_text(updated, encoding="utf-8")
    if args.summary_file is not None:
        args.summary_file.write_text(
            format_summary(updates, args.cooldown_days), encoding="utf-8"
        )
    print(f"Updated {len(updates)} component(s) in {DOCKERFILE}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
