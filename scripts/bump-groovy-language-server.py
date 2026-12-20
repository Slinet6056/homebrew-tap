#!/usr/bin/env python3
"""Bump Formula/groovy-language-server.rb to the latest upstream master commit."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

UPSTREAM_REPO = "GroovyLanguageServer/groovy-language-server"
UPSTREAM_BRANCH = "master"
FORMULA_NAME = "groovy-language-server"
FORMULA_REL_PATH = Path("Formula/groovy-language-server.rb")

URL_RE = re.compile(
    r'^(\s*url\s+"https://github\.com/GroovyLanguageServer/groovy-language-server/archive/)([0-9a-f]{40})(\.tar\.gz")$',
    re.MULTILINE,
)
VERSION_RE = re.compile(r'^(\s*version\s+")([^"]+)(")$', re.MULTILINE)
SHA256_RE = re.compile(r'^(\s*sha256\s+")([0-9a-f]{64})(")$', re.MULTILINE)


def run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        text=True,
        capture_output=capture,
        check=False,
    )
    if result.returncode != 0:
        if capture:
            if result.stdout:
                sys.stderr.write(result.stdout)
            if result.stderr:
                sys.stderr.write(result.stderr)
        raise SystemExit(f"Command failed ({result.returncode}): {' '.join(cmd)}")
    return result


def parse_formula(content: str) -> tuple[str, str, str]:
    url_match = URL_RE.search(content)
    version_match = VERSION_RE.search(content)
    sha_match = SHA256_RE.search(content)
    if not (url_match and version_match and sha_match):
        raise SystemExit(f"Could not parse url/version/sha256 in {FORMULA_REL_PATH}")
    return url_match.group(2), version_match.group(2), sha_match.group(2)


def fetch_latest_commit() -> tuple[str, str, str]:
    result = run(
        [
            "gh",
            "api",
            f"repos/{UPSTREAM_REPO}/commits/{UPSTREAM_BRANCH}",
        ]
    )
    data = json.loads(result.stdout)
    sha = data["sha"]
    raw_date = data["commit"]["committer"]["date"]
    subject = data["commit"]["message"].splitlines()[0].strip()

    parsed_dt = dt.datetime.fromisoformat(raw_date.replace("Z", "+00:00")).astimezone(
        dt.timezone.utc
    )
    version = parsed_dt.strftime("%Y.%m.%d.%H%M%S")
    return sha, version, subject


def download_and_hash(sha: str) -> str:
    archive_url = f"https://github.com/{UPSTREAM_REPO}/archive/{sha}.tar.gz"
    with tempfile.NamedTemporaryFile(suffix=".tar.gz") as tmp:
        req = urllib.request.Request(
            archive_url,
            headers={"User-Agent": "homebrew-tap-autobump"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            hasher = hashlib.sha256()
            while chunk := resp.read(1024 * 64):
                tmp.write(chunk)
                hasher.update(chunk)
        tmp.flush()

        with tarfile.open(tmp.name, "r:gz") as tar:
            if not tar.getnames():
                raise SystemExit(f"Downloaded archive is empty: {archive_url}")

        return hasher.hexdigest()


def update_formula_content(
    content: str,
    *,
    new_sha: str,
    new_version: str,
    new_sha256: str,
) -> str:
    updated, url_count = URL_RE.subn(rf"\g<1>{new_sha}\g<3>", content, count=1)
    updated, ver_count = VERSION_RE.subn(rf"\g<1>{new_version}\g<3>", updated, count=1)
    updated, sha_count = SHA256_RE.subn(rf"\g<1>{new_sha256}\g<3>", updated, count=1)
    if url_count != 1 or ver_count != 1 or sha_count != 1:
        raise SystemExit(
            f"Failed to update formula fields (url={url_count}, version={ver_count}, sha256={sha_count})"
        )
    return updated


def open_pr_exists(repo: str, branch: str) -> str | None:
    result = run(
        [
            "gh",
            "pr",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--head",
            branch,
            "--json",
            "url",
        ]
    )
    prs = json.loads(result.stdout)
    return prs[0]["url"] if prs else None


def git_push_with_token(tap_dir: Path, branch: str, token: str) -> None:
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".sh") as askpass:
        askpass.write(
            "#!/bin/sh\n"
            'case "$1" in\n'
            '  *Username*) printf "%s\\n" "x-access-token" ;;\n'
            '  *) printf "%s\\n" "$HOMEBREW_TAP_TOKEN" ;;\n'
            "esac\n"
        )
        askpass_path = Path(askpass.name)

    try:
        askpass_path.chmod(0o700)
        env = os.environ.copy()
        env["HOMEBREW_TAP_TOKEN"] = token
        env["GIT_ASKPASS"] = str(askpass_path)
        env["GIT_TERMINAL_PROMPT"] = "0"
        run(
            [
                "git",
                "-C",
                str(tap_dir),
                "-c",
                "credential.helper=",
                "push",
                "--force",
                "origin",
                branch,
            ],
            env=env,
        )
    finally:
        askpass_path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tap-dir",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Path to the Homebrew tap repository",
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", ""),
        help="Target GitHub repository (owner/name)",
    )
    parser.add_argument(
        "--base-branch",
        default="master",
        help="Base branch in the tap repository",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Check for updates without modifying git state or opening a PR",
    )
    args = parser.parse_args()

    tap_dir = args.tap_dir.resolve()
    formula_path = tap_dir / FORMULA_REL_PATH
    content = formula_path.read_text(encoding="utf-8")
    current_sha, current_version, current_sha256 = parse_formula(content)

    latest_sha, latest_version, commit_subject = fetch_latest_commit()
    print(f"Current: {current_version} ({current_sha[:12]})")
    print(f"Latest:  {latest_version} ({latest_sha[:12]}) - {commit_subject}")

    if latest_sha == current_sha:
        print(f"{FORMULA_NAME} is already up to date.")
        return 0

    if latest_version <= current_version:
        raise SystemExit(
            f"Refusing non-increasing version: {current_version} -> {latest_version}"
        )

    branch = f"bump-{FORMULA_NAME}-{latest_version}"
    if args.repo and not args.dry_run:
        existing_pr = open_pr_exists(args.repo, branch)
        if existing_pr:
            print(f"Open pull request already exists: {existing_pr}")
            return 0

    new_sha256 = download_and_hash(latest_sha)
    print(f"SHA256:  {current_sha256[:12]}... -> {new_sha256[:12]}...")

    if args.dry_run:
        print(f"[dry-run] Would bump {FORMULA_NAME} to {latest_version} on branch {branch}")
        return 0

    if not args.repo:
        raise SystemExit("--repo or GITHUB_REPOSITORY is required when not using --dry-run")

    token = os.environ.get("HOMEBREW_TAP_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        raise SystemExit("HOMEBREW_TAP_TOKEN or GH_TOKEN must be set")

    run(["git", "-C", str(tap_dir), "fetch", "origin", args.base_branch])
    run(
        [
            "git",
            "-C",
            str(tap_dir),
            "checkout",
            "-B",
            branch,
            f"origin/{args.base_branch}",
        ]
    )

    try:
        base_content = formula_path.read_text(encoding="utf-8")
        base_sha, _, _ = parse_formula(base_content)
        if base_sha == latest_sha:
            print(f"{FORMULA_NAME} is already up to date on origin/{args.base_branch}.")
            return 0

        updated_content = update_formula_content(
            base_content,
            new_sha=latest_sha,
            new_version=latest_version,
            new_sha256=new_sha256,
        )
        formula_path.write_text(updated_content, encoding="utf-8")

        run(["brew", "style", str(formula_path)])

        commit_title = f"{FORMULA_NAME} {latest_version}"
        run(["git", "-C", str(tap_dir), "add", str(FORMULA_REL_PATH)])
        run(
            [
                "git",
                "-C",
                str(tap_dir),
                "-c",
                "user.name=github-actions[bot]",
                "-c",
                "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                "commit",
                "-m",
                commit_title,
            ]
        )

        git_push_with_token(tap_dir, branch, token)

        pr_body = (
            f"Automated bump for `{FORMULA_NAME}` to upstream commit "
            f"[`{latest_sha[:12]}`](https://github.com/{UPSTREAM_REPO}/commit/{latest_sha}).\n\n"
            f"- Upstream commit: `{commit_subject}`\n"
            f"- Version: `{current_version}` -> `{latest_version}`\n"
        )
        pr_result = run(
            [
                "gh",
                "pr",
                "create",
                "--repo",
                args.repo,
                "--base",
                args.base_branch,
                "--head",
                branch,
                "--title",
                commit_title,
                "--body",
                pr_body,
            ]
        )
        pr_url = pr_result.stdout.strip().splitlines()[-1].strip()
        print(pr_url)
        run(["gh", "pr", "merge", pr_url, "--auto", "--squash"])
    finally:
        subprocess.run(
            ["git", "-C", str(tap_dir), "checkout", args.base_branch],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
