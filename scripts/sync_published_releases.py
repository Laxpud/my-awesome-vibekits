#!/usr/bin/env python3
"""集中扫描各独立插件仓库的正式 GitHub Release，回填市场快照并按需创建聚合同步 PR。"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any
import urllib.error
import urllib.request

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.check_codex_install import SmokeTestError, clone_remote, git_output
from scripts.plugin_catalog import (
    CATALOG_PATH,
    CLAUDE_MARKETPLACE_PATH,
    CODEX_MARKETPLACE_PATH,
    DSH_INDEX_PATH,
    CatalogError,
    PluginSpec,
    SEMVER_PATTERN,
    load_catalog,
)
from scripts.sync_plugin_metadata import MetadataError, sync_external_metadata


DEFAULT_SYNC_BRANCH = "automation/sync-external-releases"
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
MANAGED_PATHS = (
    CATALOG_PATH,
    CODEX_MARKETPLACE_PATH,
    CLAUDE_MARKETPLACE_PATH,
    DSH_INDEX_PATH,
)


class ReleaseSyncError(RuntimeError):
    """表示上游正式发布状态、本地检查或自动提 PR 链路中的阻塞错误。"""


@dataclass(frozen=True)
class UpstreamReleaseCandidate:
    """记录单个已对齐远端分支与正式 GitHub Release 的可同步插件快照。"""

    plugin: PluginSpec
    old_version: str
    new_version: str
    commit: str
    release_url: str | None
    publish_timestamp: int | None
    needs_dsh_release: bool
    has_version_bump: bool


def _run(
    command: list[str],
    *,
    cwd: Path,
    capture: bool = False,
) -> str:
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            check=True,
            text=True,
            stdout=subprocess.PIPE if capture else None,
        )
    except FileNotFoundError as error:
        raise ReleaseSyncError(f"required command not found: {command[0]}") from error
    except subprocess.CalledProcessError as error:
        raise ReleaseSyncError(
            f"command failed (exit {error.returncode}): {' '.join(command)}"
        ) from error
    return completed.stdout.strip() if capture else ""


def _remote_head_commit(repo_url: str, ref: str, cwd: Path) -> str:
    output = _run(
        ["git", "ls-remote", repo_url, f"refs/heads/{ref}"],
        cwd=cwd,
        capture=True,
    )
    if not output:
        raise ReleaseSyncError(f"{repo_url}: missing remote branch refs/heads/{ref}")
    sha = output.splitlines()[0].split()[0]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ReleaseSyncError(f"{repo_url}: invalid SHA for refs/heads/{ref}: {sha!r}")
    return sha


def _remote_tag_commit(repo_url: str, tag: str, cwd: Path) -> str | None:
    """解析远端轻量或附注 tag 指向的提交 SHA；不存在时返回 None。"""
    output = _run(
        ["git", "ls-remote", "--tags", repo_url, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"],
        cwd=cwd,
        capture=True,
    )
    if not output:
        return None
    direct: str | None = None
    peeled: str | None = None
    for line in output.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        sha, ref_name = parts
        if ref_name == f"refs/tags/{tag}^{{}}":
            peeled = sha
        elif ref_name == f"refs/tags/{tag}":
            direct = sha
    resolved = peeled or direct
    if resolved is not None and not re.fullmatch(r"[0-9a-f]{40}", resolved):
        raise ReleaseSyncError(f"{repo_url}: invalid tag SHA for {tag}: {resolved!r}")
    return resolved


def _fetch_github_release(repo_slug: str, tag: str) -> dict[str, Any] | None:
    """通过 GitHub REST API 查询正式 Release 元数据；404 返回 None。"""
    url = f"https://api.github.com/repos/{repo_slug}/releases/tags/{tag}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "vibekits-release-sync",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise ReleaseSyncError(
            f"{repo_slug}: GitHub API returned HTTP {error.code} for tag {tag}"
        ) from error
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise ReleaseSyncError(
            f"{repo_slug}: failed to query GitHub release {tag}: {error}"
        ) from error
    if not isinstance(payload, dict):
        raise ReleaseSyncError(f"{repo_slug}: unexpected GitHub release payload for {tag}")
    return payload


def _read_remote_version(plugin_root: Path, plugin_id: str) -> str:
    manifest_path = plugin_root / ".codex-plugin/plugin.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReleaseSyncError(f"{plugin_id}: cannot read .codex-plugin/plugin.json: {error}") from error
    version = manifest.get("version") if isinstance(manifest, dict) else None
    if not isinstance(version, str) or not SEMVER_PATTERN.fullmatch(version):
        raise ReleaseSyncError(f"{plugin_id}: invalid SemVer in .codex-plugin/plugin.json: {version!r}")
    return version


def discover_candidates(
    root: Path,
    selected: tuple[PluginSpec, ...],
    *,
    strict_selection: bool,
) -> tuple[list[UpstreamReleaseCandidate], list[str]]:
    """检查各插件远端分支与正式 Release 绑定关系，返回可同步候选与跳过原因。"""
    candidates: list[UpstreamReleaseCandidate] = []
    skipped: list[str] = []

    with tempfile.TemporaryDirectory(prefix="vibekits-release-scan-") as directory:
        for plugin in selected:
            repo_slug = plugin.github["repo"]
            ref = plugin.github.get("ref") or "main"
            repo_url = plugin.codex_source["url"]
            plugin_root = Path(directory) / plugin.id
            try:
                clone_remote(repo_url, ref, plugin_root)
                commit = git_output(plugin_root, "rev-parse", "HEAD")
            except SmokeTestError as error:
                raise ReleaseSyncError(f"{plugin.id}: {error}") from error
            if not re.fullmatch(r"[0-9a-f]{40}", commit):
                raise ReleaseSyncError(f"{plugin.id}: remote clone did not yield a full SHA")

            remote_version = _read_remote_version(plugin_root, plugin.id)
            recorded_dsh_versions = (
                {item["version"] for item in plugin.dsh["versions"]}
                if plugin.dsh is not None
                else set()
            )
            needs_dsh_release = plugin.dsh is not None and remote_version not in recorded_dsh_versions
            has_version_bump = remote_version != plugin.version

            if not has_version_bump and not needs_dsh_release:
                candidates.append(
                    UpstreamReleaseCandidate(
                        plugin=plugin,
                        old_version=plugin.version,
                        new_version=remote_version,
                        commit=commit,
                        release_url=None,
                        publish_timestamp=None,
                        needs_dsh_release=False,
                        has_version_bump=False,
                    )
                )
                continue

            tag = f"v{remote_version}"
            tag_commit = _remote_tag_commit(repo_url, tag, root)
            if tag_commit is None:
                reason = f"{plugin.id}@{remote_version}: remote tag {tag} not found on {repo_slug}"
                if strict_selection:
                    raise ReleaseSyncError(reason)
                skipped.append(reason)
                continue
            if tag_commit != commit:
                reason = (
                    f"{plugin.id}@{remote_version}: {repo_slug}@{ref} ({commit[:7]}) "
                    f"differs from tag {tag} ({tag_commit[:7]})"
                )
                if strict_selection:
                    raise ReleaseSyncError(reason)
                skipped.append(reason)
                continue

            release = _fetch_github_release(repo_slug, tag)
            if release is None:
                reason = f"{plugin.id}@{remote_version}: published GitHub Release {tag} not found"
                if strict_selection:
                    raise ReleaseSyncError(reason)
                skipped.append(reason)
                continue
            if release.get("draft") or release.get("prerelease") or not release.get("published_at"):
                reason = f"{plugin.id}@{remote_version}: GitHub Release {tag} is draft or prerelease"
                if strict_selection:
                    raise ReleaseSyncError(reason)
                skipped.append(reason)
                continue
            expected_url = f"https://github.com/{repo_slug}/releases/tag/{tag}"
            if release.get("tag_name") != tag or release.get("html_url") != expected_url:
                raise ReleaseSyncError(f"{plugin.id}@{remote_version}: unexpected GitHub Release URL or tag")
            timestamp = int(
                datetime.fromisoformat(str(release["published_at"]).replace("Z", "+00:00")).timestamp()
            )
            candidates.append(
                UpstreamReleaseCandidate(
                    plugin=plugin,
                    old_version=plugin.version,
                    new_version=remote_version,
                    commit=commit,
                    release_url=expected_url,
                    publish_timestamp=timestamp,
                    needs_dsh_release=needs_dsh_release,
                    has_version_bump=has_version_bump,
                )
            )
    return candidates, skipped


def _verify_pinned_heads(root: Path, candidates: list[UpstreamReleaseCandidate]) -> None:
    """在拉取写入前后复核远端分支未发生并发推进，确保市场快照与发布 tag 严格一致。"""
    for item in candidates:
        if not item.has_version_bump and not item.needs_dsh_release:
            continue
        ref = item.plugin.github.get("ref") or "main"
        current = _remote_head_commit(item.plugin.codex_source["url"], ref, root)
        if current != item.commit:
            raise ReleaseSyncError(
                f"{item.plugin.id}: {item.plugin.github['repo']}@{ref} moved from "
                f"{item.commit[:7]} to {current[:7]} during sync; aborting"
            )


def run_delivery_checks(
    root: Path,
    ready_plugins: list[PluginSpec],
    *,
    has_skipped_siblings: bool,
) -> None:
    """执行维护指南规定的离线检查与外部包契约检查。"""
    python = sys.executable
    _run([python, "scripts/sync_plugin_metadata.py"], cwd=root)
    _run([python, "scripts/check_codex_install.py", "--all"], cwd=root)
    if has_skipped_siblings:
        check_cmd = [python, "scripts/check_codex_install.py", "--check-external"]
        for plugin in ready_plugins:
            check_cmd.extend(["--plugin", plugin.id])
        _run(check_cmd, cwd=root)
    else:
        _run([python, "scripts/check_codex_install.py", "--all", "--check-external"], cwd=root)
    _run([python, "scripts/check_markdown_links.py"], cwd=root)
    _run([python, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"], cwd=root)
    _run(["git", "diff", "--check"], cwd=root)


def _changed_managed_files(root: Path) -> list[str]:
    output = _run(
        ["git", "status", "--porcelain", "--", *(path.as_posix() for path in MANAGED_PATHS)],
        cwd=root,
        capture=True,
    )
    return [line[3:] for line in output.splitlines() if line.strip()]


def _format_pr_content(
    bumped: list[UpstreamReleaseCandidate],
    skipped: list[str],
    changed_files: list[str],
) -> tuple[str, str]:
    labels = [f"{item.plugin.id}@{item.new_version}" for item in bumped]
    if labels:
        title = f"chore(catalog): sync {', '.join(labels)}"
    else:
        title = "chore(catalog): refresh external plugin metadata"

    lines = [
        "Automated marketplace metadata sync from published GitHub Releases.",
        "",
        "### Updated Plugins",
        "",
    ]
    if bumped:
        for item in bumped:
            release_part = f" ([Release v{item.new_version}]({item.release_url}))" if item.release_url else ""
            lines.append(
                f"- `{item.plugin.id}`: `{item.old_version}` -> `{item.new_version}` "
                f"(`{item.commit[:7]}`){release_part}"
            )
    else:
        lines.append("- Display or metadata refresh without version bump.")

    lines.extend(["", "### Changed Files", ""])
    for path in changed_files:
        lines.append(f"- `{path}`")

    if skipped:
        lines.extend(["", "### Skipped Upstream Candidates", ""])
        for reason in skipped:
            lines.append(f"- {reason}")

    lines.extend([
        "",
        "Review `plugin-catalog.json`, the generated marketplace files, and whether bilingual `README` "
        "entries need alignment before merging.",
    ])
    return title, "\n".join(lines)


def _write_step_summary(
    bumped: list[UpstreamReleaseCandidate],
    skipped: list[str],
    changed_files: list[str],
    pr_url: str | None = None,
) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    lines = ["## Vibekits External Release Sync", ""]
    if pr_url:
        lines.extend([f"- **Pull Request**: {pr_url}", ""])
    if changed_files:
        lines.append(f"- **Changed files ({len(changed_files)})**: " + ", ".join(f"`{p}`" for p in changed_files))
    else:
        lines.append("- **Status**: Marketplace is already up to date.")
    if bumped:
        lines.extend(["", "### Synced Releases", ""])
        for item in bumped:
            lines.append(f"- `{item.plugin.id}`: `{item.old_version}` -> `{item.new_version}` (`{item.commit[:7]}`)")
    if skipped:
        lines.extend(["", "### Skipped (Awaiting Published Release or Tag Alignment)", ""])
        for reason in skipped:
            lines.append(f"- {reason}")
    lines.append("")
    Path(summary_path).open("a", encoding="utf-8").write("\n".join(lines))


def _open_or_update_pr(
    root: Path,
    branch: str,
    title: str,
    body: str,
    candidates: list[UpstreamReleaseCandidate],
) -> str:
    managed = [path.as_posix() for path in MANAGED_PATHS]
    remote_sha = _run(["git", "ls-remote", "--heads", "origin", f"refs/heads/{branch}"], cwd=root, capture=True)
    remote_branch_exists = bool(remote_sha)
    expected_remote_sha = remote_sha.splitlines()[0].split()[0] if remote_branch_exists else ""
    if remote_branch_exists:
        _run(["git", "fetch", "origin", f"refs/heads/{branch}:refs/remotes/origin/{branch}"], cwd=root)
        author_emails = _run(
            ["git", "log", "--format=%ae", f"HEAD..refs/remotes/origin/{branch}"],
            cwd=root,
            capture=True,
        )
        non_bot = [email for email in author_emails.splitlines() if email and email != BOT_EMAIL]
        if non_bot:
            raise ReleaseSyncError(
                f"remote branch {branch!r} contains manual commits ({non_bot[0]}); "
                "merge or close the existing PR before running automated overwrite"
            )

    _run(["git", "checkout", "-B", branch], cwd=root)
    _run(["git", "add", "--", *managed], cwd=root)

    if remote_branch_exists:
        diff_vs_remote = subprocess.run(
            ["git", "diff", "--staged", "--quiet", f"refs/remotes/origin/{branch}", "--", *managed],
            cwd=root,
        )
        if diff_vs_remote.returncode == 0:
            existing_prs = json.loads(
                _run(
                    ["gh", "pr", "list", "--head", branch, "--base", "main", "--state", "open", "--json", "number,url"],
                    cwd=root,
                    capture=True,
                )
            )
            if existing_prs:
                url = str(existing_prs[0]["url"])
                print(f"PR ALREADY UP TO DATE: {url}")
                return url

    _run(["git", "config", "user.name", BOT_NAME], cwd=root)
    _run(["git", "config", "user.email", BOT_EMAIL], cwd=root)
    _run(["git", "commit", "-m", title], cwd=root)
    _verify_pinned_heads(root, candidates)

    push_cmd = ["git", "push"]
    if remote_branch_exists:
        push_cmd.append(f"--force-with-lease=refs/heads/{branch}:{expected_remote_sha}")
    push_cmd.extend(["origin", f"HEAD:refs/heads/{branch}"])
    _run(push_cmd, cwd=root)

    existing_prs = json.loads(
        _run(
            ["gh", "pr", "list", "--head", branch, "--base", "main", "--state", "open", "--json", "number,url"],
            cwd=root,
            capture=True,
        )
    )
    if existing_prs:
        number = str(existing_prs[0]["number"])
        url = str(existing_prs[0]["url"])
        _run(["gh", "pr", "edit", number, "--title", title, "--body", body], cwd=root)
        print(f"UPDATED PR: {url}")
        return url

    url = _run(
        ["gh", "pr", "create", "--base", "main", "--head", branch, "--title", title, "--body", body],
        cwd=root,
        capture=True,
    )
    print(f"CREATED PR: {url}")
    return url


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Discover published upstream GitHub Releases and synchronize Vibekits metadata."
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--plugin",
        action="append",
        dest="plugins",
        metavar="ID",
        help="select one plugin; repeat for multiple plugins",
    )
    selection.add_argument("--all", action="store_true", help="scan every catalog plugin")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--write", action="store_true", help="write synchronized catalog and marketplaces")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="run repository delivery checks after writing",
    )
    parser.add_argument(
        "--open-pr",
        action="store_true",
        help="write, verify, push an automation branch, and open or update a PR against main",
    )
    parser.add_argument("--branch", default=DEFAULT_SYNC_BRANCH, help="PR branch name for --open-pr")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = args.root.resolve()
    write = args.write or args.open_pr
    verify = args.verify or args.open_pr
    try:
        if args.open_pr and _run(["git", "status", "--porcelain"], cwd=root, capture=True):
            raise ReleaseSyncError("working tree must be clean before --open-pr")

        catalog = load_catalog(root)
        selected = catalog.select(args.plugins)
        candidates, skipped = discover_candidates(
            root,
            selected,
            strict_selection=bool(args.plugins),
        )
        for reason in skipped:
            print(f"SKIP: {reason}")

        if not candidates:
            print("NO READY CANDIDATES: no upstream plugins have a synchronized published GitHub Release")
            _write_step_summary([], skipped, [])
            return 0

        releases_payload = [
            {
                "plugin": item.plugin.id,
                "version": item.new_version,
                "commit": item.commit,
                "publishTimestamp": item.publish_timestamp,
                "publishEvidence": item.release_url,
            }
            for item in candidates
            if item.needs_dsh_release
        ]
        ready_plugins = tuple(item.plugin for item in candidates)

        with tempfile.TemporaryDirectory(prefix="vibekits-release-info-") as temp:
            info_path: Path | None = None
            if releases_payload:
                info_path = Path(temp) / "release-info.json"
                info_path.write_text(
                    json.dumps({"releases": releases_payload}, indent=2) + "\n",
                    encoding="utf-8",
                )
            _verify_pinned_heads(root, candidates)
            ready = sync_external_metadata(root, ready_plugins, write=write, release_info=info_path)
            if not ready:
                raise ReleaseSyncError("external metadata preview reported unresolved pending items")
            _verify_pinned_heads(root, candidates)

        if not write:
            return 0

        if verify:
            run_delivery_checks(
                root,
                list(ready_plugins),
                has_skipped_siblings=bool(skipped),
            )

        changed_files = _changed_managed_files(root)
        bumped = [item for item in candidates if item.has_version_bump]
        if not args.open_pr:
            _write_step_summary(bumped, skipped, changed_files)
            return 0

        if not changed_files:
            print("NO CHANGES: marketplace already matches all published external releases")
            _write_step_summary([], skipped, [])
            return 0

        title, body = _format_pr_content(bumped, skipped, changed_files)
        pr_url = _open_or_update_pr(root, args.branch, title, body, candidates)
        _write_step_summary(bumped, skipped, changed_files, pr_url=pr_url)
        return 0
    except (CatalogError, MetadataError, ReleaseSyncError, OSError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
