from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from agent_swarm.protocol import validate_member_name

_SWARM_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")


def _audit_owned_paths_safe(
    changed_files: Sequence[str],
    owned_paths: Optional[Sequence[str]],
) -> Dict[str, Any]:
    cleaned_patterns = [str(p).strip() for p in (owned_paths or []) if str(p).strip()]
    from agent_swarm.protocol import audit_owned_paths

    return audit_owned_paths(list(changed_files), cleaned_patterns)


class WorkspaceError(RuntimeError):
    """Raised when git workspace preparation or cleanup fails."""


class WorkspaceManager:
    """Manages shared, git-worktree, and local-clone isolated workspaces for swarm workers."""

    def __init__(self, repo_root: Union[str, Path]) -> None:
        self.repo_root: Path = Path(repo_root).expanduser().resolve()

    def _git_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        return env

    def _run_git(
        self,
        args: List[str],
        cwd: Optional[Path] = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        target_cwd = cwd if cwd is not None else self.repo_root
        proc = subprocess.run(
            ["git", *args],
            cwd=str(target_cwd),
            env=self._git_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        if check and proc.returncode != 0:
            stderr = (proc.stderr or proc.stdout or "").strip()
            raise WorkspaceError(
                f"git {' '.join(args)} failed in {target_cwd} (code {proc.returncode}): {stderr}"
            )
        return proc

    def _git_commit_prefix_args(self, cwd: Optional[Path] = None) -> List[str]:
        """Provides safe fallback author/committer identity and disables GPG prompts."""
        target = cwd if cwd is not None else self.repo_root
        name_res = self._run_git(["config", "--get", "user.name"], cwd=target, check=False)
        email_res = self._run_git(["config", "--get", "user.email"], cwd=target, check=False)
        prefix: List[str] = ["-c", "commit.gpgsign=false"]
        if name_res.returncode != 0 or not name_res.stdout.strip():
            prefix.extend(["-c", "user.name=Agent Swarm"])
        if email_res.returncode != 0 or not email_res.stdout.strip():
            prefix.extend(["-c", "user.email=swarm@local"])
        return prefix

    def _head_commit(self, cwd: Optional[Path] = None) -> Optional[str]:
        res = self._run_git(["rev-parse", "--verify", "HEAD"], cwd=cwd, check=False)
        if res.returncode != 0:
            return None
        return res.stdout.strip() or None

    def _current_branch(self, cwd: Optional[Path] = None) -> Optional[str]:
        res = self._run_git(["symbolic-ref", "--quiet", "--short", "HEAD"], cwd=cwd, check=False)
        if res.returncode != 0:
            return None
        return res.stdout.strip() or None

    def _resolve_start_point(self, base_ref: Optional[str]) -> str:
        if base_ref and base_ref.strip():
            ref = base_ref.strip()
            res = self._run_git(
                ["rev-parse", "--verify", f"{ref}^{{commit}}"],
                cwd=self.repo_root,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        return "HEAD"

    def _ensure_git_repo_with_commit(self) -> str:
        self.repo_root.mkdir(parents=True, exist_ok=True)
        top = self._run_git(["rev-parse", "--show-toplevel"], cwd=self.repo_root, check=False)
        if top.returncode != 0:
            self._run_git(["init"], cwd=self.repo_root, check=True)

        head = self._head_commit(self.repo_root)
        if head is None:
            prefix = self._git_commit_prefix_args(self.repo_root)
            self._run_git(
                [
                    *prefix,
                    "commit",
                    "--allow-empty",
                    "-m",
                    "chore: initialize repository for swarm worktrees",
                ],
                cwd=self.repo_root,
                check=True,
            )
            head = self._head_commit(self.repo_root)
        if head is None:
            raise WorkspaceError(f"Unable to initialize HEAD commit in {self.repo_root}")
        return head

    def _assert_within_swarm_dir(self, target: Path) -> None:
        swarm_root = (self.repo_root / ".swarm").resolve()
        resolved_target = target.resolve()
        try:
            resolved_target.relative_to(swarm_root)
        except ValueError as exc:
            raise ValueError(
                f"Refusing workspace directory operation on {resolved_target} outside {swarm_root}"
            ) from exc
        if resolved_target == swarm_root:
            raise ValueError(f"Refusing destructive operation on root swarm directory {swarm_root}")

    def _branch_and_subdir(self, worker_name: str, swarm_id: str) -> Tuple[str, str]:
        worker_name = validate_member_name(worker_name)
        clean_swarm = (swarm_id or "default").strip()
        if not clean_swarm or clean_swarm == "default":
            return f"swarm/{worker_name}", worker_name
        if not _SWARM_ID_RE.match(clean_swarm):
            raise ValueError(f"Invalid swarm_id {swarm_id!r}")
        return f"swarm/{clean_swarm}/{worker_name}", f"{clean_swarm}-{worker_name}"

    def prepare(
        self,
        worker_name: str,
        mode: str = "inherit",
        swarm_id: str = "default",
        *,
        base_ref: Optional[str] = None,
    ) -> Tuple[str, Optional[str]]:
        worker_name = validate_member_name(worker_name)
        norm_mode = (mode or "inherit").strip().lower()
        if norm_mode not in ("inherit", "worktree", "branch"):
            raise ValueError(
                f"Invalid workspace mode {mode!r}; expected 'inherit', 'worktree', or 'branch'."
            )

        if norm_mode == "inherit":
            self.repo_root.mkdir(parents=True, exist_ok=True)
            return str(self.repo_root), None

        self._ensure_git_repo_with_commit()
        start_point = self._resolve_start_point(base_ref)
        branch_name, dir_leaf = self._branch_and_subdir(worker_name, swarm_id)

        if norm_mode == "worktree":
            worktrees_root = self.repo_root / ".swarm" / "worktrees"
            worktrees_root.mkdir(parents=True, exist_ok=True)
            wt_path = (worktrees_root / dir_leaf).resolve()
            self._assert_within_swarm_dir(wt_path)

            self._run_git(["worktree", "prune"], cwd=self.repo_root, check=False)
            if wt_path.exists():
                self._run_git(
                    ["worktree", "remove", "--force", str(wt_path)],
                    cwd=self.repo_root,
                    check=False,
                )
                if wt_path.exists():
                    shutil.rmtree(wt_path, ignore_errors=True)
                self._run_git(["worktree", "prune"], cwd=self.repo_root, check=False)

            self._run_git(
                ["worktree", "add", "-B", branch_name, str(wt_path), start_point],
                cwd=self.repo_root,
                check=True,
            )
            return str(wt_path), branch_name

        # norm_mode == "branch" (local isolated clone)
        clones_root = self.repo_root / ".swarm" / "clones"
        clones_root.mkdir(parents=True, exist_ok=True)
        clone_path = (clones_root / dir_leaf).resolve()
        self._assert_within_swarm_dir(clone_path)
        if clone_path.exists():
            shutil.rmtree(clone_path, ignore_errors=True)

        self._run_git(
            ["clone", "--quiet", str(self.repo_root), str(clone_path)],
            cwd=self.repo_root,
            check=True,
        )
        checkout_args = ["checkout", "-B", branch_name]
        if start_point != "HEAD":
            checkout_args.append(start_point)
        self._run_git(
            checkout_args,
            cwd=clone_path,
            check=True,
        )
        return str(clone_path), branch_name

    @staticmethod
    def _parse_porcelain_status(
        porcelain_stdout: str,
        ignore_swarm_dir: bool = False,
    ) -> List[Dict[str, str]]:
        entries: List[Dict[str, str]] = []
        for line in (porcelain_stdout or "").splitlines():
            if len(line) < 4:
                continue
            xy = line[:2]
            raw_path = line[3:].strip()
            if " -> " in raw_path:
                raw_path = raw_path.split(" -> ", 1)[1].strip()
            if len(raw_path) >= 2 and raw_path.startswith('"') and raw_path.endswith('"'):
                raw_path = raw_path[1:-1]
            if ignore_swarm_dir and (raw_path == ".swarm" or raw_path.startswith(".swarm/")):
                continue

            if xy == "??":
                code = "??"
            elif "D" in xy:
                code = "D"
            elif "A" in xy:
                code = "A"
            elif "M" in xy:
                code = "M"
            else:
                code = xy.strip() or "?"

            entries.append({"status": code, "path": raw_path})
        return entries

    def _build_untracked_patch(
        self,
        ws_path: Path,
        status_files: List[Dict[str, str]],
    ) -> str:
        chunks: List[str] = []
        for item in status_files:
            if item.get("status") != "??":
                continue
            rel = item.get("path", "")
            if not rel or rel == ".swarm" or rel.startswith(".swarm/"):
                continue
            target = ws_path / rel
            if target.is_file():
                res = self._run_git(
                    ["diff", "--no-index", "--", "/dev/null", rel],
                    cwd=ws_path,
                    check=False,
                )
                if res.stdout:
                    chunks.append(res.stdout.rstrip("\n"))
        return "\n".join(chunks)

    def inspect_workspace(
        self,
        worker_name: str,
        mode: str = "inherit",
        workspace_path: Optional[str] = None,
        branch_name: Optional[str] = None,
        max_patch_chars: int = 40000,
        owned_paths: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        worker_name = validate_member_name(worker_name)
        norm_mode = (mode or "inherit").strip().lower()
        if workspace_path:
            ws_path = Path(workspace_path).expanduser().resolve()
        elif norm_mode == "worktree":
            ws_path = (self.repo_root / ".swarm" / "worktrees" / worker_name).resolve()
        elif norm_mode == "branch":
            ws_path = (self.repo_root / ".swarm" / "clones" / worker_name).resolve()
        else:
            ws_path = self.repo_root

        if not ws_path.exists():
            return {
                "ok": False,
                "worker": worker_name,
                "mode": norm_mode,
                "workspace_path": str(ws_path),
                "branch_name": branch_name,
                "dirty": False,
                "status_files": [],
                "commits_ahead": 0,
                "commit_log": [],
                "diff_stat": "",
                "patch": "",
                "truncated": False,
                "scope_audit": _audit_owned_paths_safe([], owned_paths),
                "error": f"Workspace path {ws_path} does not exist.",
            }

        is_inherit = norm_mode == "inherit" or ws_path == self.repo_root
        status_res = self._run_git(["status", "--porcelain"], cwd=ws_path, check=False)
        status_files = (
            self._parse_porcelain_status(status_res.stdout, ignore_swarm_dir=is_inherit)
            if status_res.returncode == 0
            else []
        )
        dirty = len(status_files) > 0

        commits_ahead = 0
        commit_log: List[str] = []
        diff_stat = ""
        patch_parts: List[str] = []

        base_head = self._head_commit(self.repo_root)

        if not is_inherit and base_head is not None:
            if (ws_path / ".git").is_dir():
                has_base = self._run_git(
                    ["cat-file", "-e", f"{base_head}^{{commit}}"],
                    cwd=ws_path,
                    check=False,
                )
                if has_base.returncode != 0:
                    self._run_git(
                        ["fetch", "--quiet", str(self.repo_root), "HEAD"],
                        cwd=ws_path,
                        check=False,
                    )

            log_res = self._run_git(
                ["log", "--oneline", f"{base_head}..HEAD"],
                cwd=ws_path,
                check=False,
            )
            if log_res.returncode == 0 and log_res.stdout:
                commit_log = [ln.strip() for ln in log_res.stdout.splitlines() if ln.strip()]
                commits_ahead = len(commit_log)

            stat_res = self._run_git(["diff", "--stat", base_head], cwd=ws_path, check=False)
            if stat_res.returncode == 0 and stat_res.stdout:
                diff_stat = stat_res.stdout.strip()

            diff_res = self._run_git(["diff", base_head], cwd=ws_path, check=False)
            if diff_res.returncode == 0 and diff_res.stdout:
                patch_parts.append(diff_res.stdout.rstrip("\n"))

            untracked_diff = self._build_untracked_patch(ws_path, status_files)
            if untracked_diff:
                patch_parts.append(untracked_diff)
        else:
            ws_head = self._head_commit(ws_path)
            if ws_head is not None:
                stat_res = self._run_git(
                    ["diff", "--stat", "HEAD", "--", ".", ":(exclude).swarm"],
                    cwd=ws_path,
                    check=False,
                )
                if stat_res.returncode == 0 and stat_res.stdout:
                    diff_stat = stat_res.stdout.strip()

                diff_res = self._run_git(
                    ["diff", "HEAD", "--", ".", ":(exclude).swarm"],
                    cwd=ws_path,
                    check=False,
                )
                if diff_res.returncode == 0 and diff_res.stdout:
                    patch_parts.append(diff_res.stdout.rstrip("\n"))

            untracked_diff = self._build_untracked_patch(ws_path, status_files)
            if untracked_diff:
                patch_parts.append(untracked_diff)

        patch = "\n".join(part for part in patch_parts if part)
        if patch and not patch.endswith("\n"):
            patch += "\n"

        truncated = False
        if max_patch_chars > 0 and len(patch) > max_patch_chars:
            patch = patch[:max_patch_chars]
            truncated = True

        changed_set: Set[str] = {
            entry["path"] for entry in status_files if entry.get("path")
        }
        if not is_inherit and base_head is not None:
            names_res = self._run_git(["diff", "--name-only", base_head], cwd=ws_path, check=False)
            if names_res.returncode == 0 and names_res.stdout:
                for ln in names_res.stdout.splitlines():
                    if ln.strip():
                        changed_set.add(ln.strip())
        else:
            ws_head = self._head_commit(ws_path)
            if ws_head is not None:
                names_res = self._run_git(
                    ["diff", "--name-only", "HEAD", "--", ".", ":(exclude).swarm"],
                    cwd=ws_path,
                    check=False,
                )
                if names_res.returncode == 0 and names_res.stdout:
                    for ln in names_res.stdout.splitlines():
                        if ln.strip():
                            changed_set.add(ln.strip())

        changed_paths = sorted(changed_set)
        scope_audit = _audit_owned_paths_safe(changed_paths, owned_paths)

        result: Dict[str, Any] = {
            "ok": True,
            "worker": worker_name,
            "mode": norm_mode,
            "workspace_path": str(ws_path),
            "branch_name": branch_name,
            "dirty": dirty,
            "status_files": status_files,
            "changed_files": changed_paths,
            "commits_ahead": commits_ahead,
            "commit_log": commit_log,
            "diff_stat": diff_stat,
            "patch": patch,
            "truncated": truncated,
            "scope_audit": scope_audit,
        }
        if norm_mode in ("worktree", "branch"):
            result["merge_check"] = self.check_merge(
                worker_name,
                branch_name,
                str(ws_path),
                mode=norm_mode,
                owned_paths=owned_paths,
            )
        return result

    def check_merge(
        self,
        worker_name: str,
        branch_name: Optional[str] = None,
        workspace_path: Optional[str] = None,
        *,
        mode: str = "worktree",
        owned_paths: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Simulates a 3-way merge in a temporary detached worktree outside repo_root without touching HEAD or working files."""
        worker_name = validate_member_name(worker_name)
        norm_mode = (mode or "worktree").strip().lower()
        if workspace_path:
            ws_path = Path(workspace_path).expanduser().resolve()
        elif norm_mode == "worktree":
            ws_path = (self.repo_root / ".swarm" / "worktrees" / worker_name).resolve()
        elif norm_mode == "branch":
            ws_path = (self.repo_root / ".swarm" / "clones" / worker_name).resolve()
        else:
            ws_path = self.repo_root

        repo_status_res = self._run_git(["status", "--porcelain"], cwd=self.repo_root, check=False)
        repo_status_files = (
            self._parse_porcelain_status(repo_status_res.stdout, ignore_swarm_dir=True)
            if repo_status_res.returncode == 0
            else []
        )
        dirty_repo = len(repo_status_files) > 0

        if norm_mode == "inherit" or (not branch_name and ws_path == self.repo_root):
            inh_changed = [entry["path"] for entry in repo_status_files]
            return {
                "ok": True,
                "worker": worker_name,
                "mode": norm_mode,
                "branch_name": branch_name,
                "can_merge": True,
                "fast_forward": True,
                "already_up_to_date": True,
                "dirty_worker": False,
                "dirty_repo": dirty_repo,
                "commits_ahead": 0,
                "commits_behind": 0,
                "conflicting_files": [],
                "changed_files": inh_changed,
                "scope_audit": _audit_owned_paths_safe(inh_changed, owned_paths),
                "summary": "Shared workspace (inherit); no branch merge required.",
            }

        eff_branch = branch_name or f"swarm/{worker_name}"
        base_head = self._head_commit(self.repo_root)
        if base_head is None:
            return {
                "ok": False,
                "worker": worker_name,
                "mode": norm_mode,
                "branch_name": eff_branch,
                "can_merge": False,
                "fast_forward": False,
                "already_up_to_date": False,
                "dirty_worker": False,
                "dirty_repo": dirty_repo,
                "commits_ahead": 0,
                "commits_behind": 0,
                "conflicting_files": [],
                "changed_files": [],
                "scope_audit": _audit_owned_paths_safe([], owned_paths),
                "summary": f"Repository {self.repo_root} has no commits yet.",
            }

        dirty_worker = False
        worker_status_files: List[Dict[str, str]] = []
        if ws_path.exists() and ws_path != self.repo_root:
            ws_stat = self._run_git(["status", "--porcelain"], cwd=ws_path, check=False)
            if ws_stat.returncode == 0:
                worker_status_files = self._parse_porcelain_status(ws_stat.stdout, ignore_swarm_dir=False)
                dirty_worker = len(worker_status_files) > 0

        temp_ref: Optional[str] = None
        try:
            if ws_path.exists() and (ws_path / ".git").is_dir():
                temp_ref = f"refs/swarm-check/{worker_name}-{os.getpid()}"
                fetch_res = self._run_git(
                    [
                        "fetch",
                        "--quiet",
                        str(ws_path),
                        f"+refs/heads/{eff_branch}:{temp_ref}",
                    ],
                    cwd=self.repo_root,
                    check=False,
                )
                target_ref = temp_ref if fetch_res.returncode == 0 else f"refs/heads/{eff_branch}"
            else:
                target_ref = f"refs/heads/{eff_branch}"

            ver_res = self._run_git(
                ["rev-parse", "--verify", f"{target_ref}^{{commit}}"],
                cwd=self.repo_root,
                check=False,
            )
            if ver_res.returncode != 0:
                return {
                    "ok": False,
                    "worker": worker_name,
                    "mode": norm_mode,
                    "branch_name": eff_branch,
                    "can_merge": False,
                    "fast_forward": False,
                    "already_up_to_date": False,
                    "dirty_worker": dirty_worker,
                    "dirty_repo": dirty_repo,
                    "commits_ahead": 0,
                    "commits_behind": 0,
                    "conflicting_files": [],
                    "changed_files": [],
                    "scope_audit": _audit_owned_paths_safe([], owned_paths),
                    "summary": f"Branch {eff_branch!r} does not exist in {self.repo_root}.",
                }
            target_sha = ver_res.stdout.strip()

            ahead_res = self._run_git(
                ["rev-list", "--count", f"HEAD..{target_sha}"],
                cwd=self.repo_root,
                check=False,
            )
            commits_ahead = (
                int(ahead_res.stdout.strip())
                if (ahead_res.returncode == 0 and ahead_res.stdout.strip().isdigit())
                else 0
            )
            behind_res = self._run_git(
                ["rev-list", "--count", f"{target_sha}..HEAD"],
                cwd=self.repo_root,
                check=False,
            )
            commits_behind = (
                int(behind_res.stdout.strip())
                if (behind_res.returncode == 0 and behind_res.stdout.strip().isdigit())
                else 0
            )

            already_up_to_date = commits_ahead == 0 and not dirty_worker
            fast_forward = commits_behind == 0 and commits_ahead > 0

            conflicting_files: List[str] = []
            changed_set = {entry["path"] for entry in worker_status_files if entry.get("path")}
            merge_ok = True

            if commits_ahead > 0:
                branch_diff = self._run_git(
                    ["diff", "--name-only", f"HEAD...{target_sha}"],
                    cwd=self.repo_root,
                    check=False,
                )
                if branch_diff.returncode == 0 and branch_diff.stdout:
                    for ln in branch_diff.stdout.splitlines():
                        if ln.strip():
                            changed_set.add(ln.strip())

                with tempfile.TemporaryDirectory(prefix="swarm_merge_check_") as tmp_base:
                    sim_wt = Path(tmp_base) / "sim"
                    try:
                        self._run_git(
                            ["worktree", "add", "--quiet", "--detach", str(sim_wt), "HEAD"],
                            cwd=self.repo_root,
                            check=True,
                        )
                        prefix = self._git_commit_prefix_args(sim_wt)
                        merge_sim = self._run_git(
                            [*prefix, "merge", "--no-commit", "--no-ff", target_sha],
                            cwd=sim_wt,
                            check=False,
                        )
                        u_res = self._run_git(
                            ["diff", "--name-only", "--diff-filter=U"],
                            cwd=sim_wt,
                            check=False,
                        )
                        conflicts = {
                            ln.strip()
                            for ln in (u_res.stdout or "").splitlines()
                            if ln.strip()
                        }
                        if merge_sim.returncode != 0 and not conflicts:
                            sim_stat = self._run_git(["status", "--porcelain"], cwd=sim_wt, check=False)
                            for s_line in (sim_stat.stdout or "").splitlines():
                                if len(s_line) >= 4 and (
                                    "U" in s_line[:2] or s_line[:2] in ("AA", "DD")
                                ):
                                    conflicts.add(s_line[3:].strip())
                        conflicting_files = sorted(conflicts)
                        merge_ok = merge_sim.returncode == 0 and len(conflicting_files) == 0

                        staged_res = self._run_git(
                            ["diff", "--cached", "--name-only"],
                            cwd=sim_wt,
                            check=False,
                        )
                        if staged_res.returncode == 0 and staged_res.stdout:
                            for ln in staged_res.stdout.splitlines():
                                if ln.strip():
                                    changed_set.add(ln.strip())
                    finally:
                        if sim_wt.exists():
                            self._run_git(["merge", "--abort"], cwd=sim_wt, check=False)
                            self._run_git(
                                ["worktree", "remove", "--force", str(sim_wt)],
                                cwd=self.repo_root,
                                check=False,
                            )
                            if sim_wt.exists():
                                shutil.rmtree(sim_wt, ignore_errors=True)
                        self._run_git(["worktree", "prune"], cwd=self.repo_root, check=False)

            can_merge = merge_ok and len(conflicting_files) == 0
            changed_files = sorted(changed_set)

            if not can_merge:
                files_desc = ", ".join(conflicting_files) if conflicting_files else "merge tree"
                summary = (
                    f"Merge conflict predicted on {eff_branch} "
                    f"({commits_ahead} ahead, {commits_behind} behind) in: {files_desc}."
                )
            elif already_up_to_date:
                summary = f"Branch {eff_branch} is already up to date with HEAD."
            elif commits_ahead == 0 and dirty_worker:
                summary = (
                    f"Branch {eff_branch} has {len(worker_status_files)} uncommitted file(s) "
                    "ready to auto-commit on merge."
                )
            elif fast_forward:
                summary = f"Fast-forward merge ready ({commits_ahead} commit(s) ahead, 0 behind)."
                if dirty_worker:
                    summary += f" ({len(worker_status_files)} uncommitted worker file(s) present.)"
            else:
                summary = (
                    f"Clean 3-way merge ready ({commits_ahead} commit(s) ahead, "
                    f"{commits_behind} behind)."
                )
                if dirty_worker:
                    summary += f" ({len(worker_status_files)} uncommitted worker file(s) present.)"

            return {
                "ok": True,
                "worker": worker_name,
                "mode": norm_mode,
                "branch_name": eff_branch,
                "can_merge": can_merge,
                "fast_forward": fast_forward,
                "already_up_to_date": already_up_to_date,
                "dirty_worker": dirty_worker,
                "dirty_repo": dirty_repo,
                "commits_ahead": commits_ahead,
                "commits_behind": commits_behind,
                "conflicting_files": conflicting_files,
                "changed_files": changed_files,
                "scope_audit": _audit_owned_paths_safe(changed_files, owned_paths),
                "summary": summary,
            }
        finally:
            if temp_ref:
                self._run_git(["update-ref", "-d", temp_ref], cwd=self.repo_root, check=False)

    def run_verification_gate(
        self,
        workspace_path: Union[str, Path],
        verify_cmd: str,
        *,
        timeout: float = 180.0,
    ) -> Dict[str, Any]:
        """Executes a pre-merge verification shell command inside workspace_path with GUI-safe PATH."""
        from agent_swarm.adapters import PACKAGE_ROOT, CommandAdapter, build_gui_safe_path

        target_cwd = Path(workspace_path).expanduser().resolve() if workspace_path else self.repo_root
        env = dict(os.environ)
        pkg_bin = PACKAGE_ROOT / "bin"
        extra_dirs = [str(pkg_bin)] if pkg_bin.exists() else []
        env["PATH"] = build_gui_safe_path(existing_path=env.get("PATH", ""), extra_dirs=extra_dirs)
        pkg_str = str(PACKAGE_ROOT)
        existing_py = env.get("PYTHONPATH", "")
        if not existing_py:
            env["PYTHONPATH"] = pkg_str
        elif pkg_str not in existing_py.split(os.pathsep):
            env["PYTHONPATH"] = f"{pkg_str}{os.pathsep}{existing_py}"

        eff_timeout = max(0.1, float(timeout))
        t0 = time.monotonic()
        timed_out = False
        stdout = ""
        stderr = ""
        rc = 1

        proc = subprocess.Popen(
            CommandAdapter.build_exec_argv(verify_cmd),
            shell=False,
            cwd=str(target_cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=(os.name != "nt"),
        )
        try:
            out_s, err_s = proc.communicate(timeout=eff_timeout)
            stdout = out_s or ""
            stderr = err_s or ""
            rc = proc.returncode if proc.returncode is not None else 0
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                if os.name != "nt":
                    os.killpg(proc.pid, 9)
                else:
                    proc.kill()
            except OSError:
                proc.kill()
            out_s, err_s = proc.communicate()
            stdout = out_s or ""
            stderr = err_s or ""
            rc = 124
        finally:
            for stream in (proc.stdout, proc.stderr, proc.stdin):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
                proc.wait()

        duration_ms = max(0, int((time.monotonic() - t0) * 1000))
        combined = "\n".join(part for part in [stdout.rstrip(), stderr.rstrip()] if part)
        return {
            "ok": rc == 0 and not timed_out,
            "command": verify_cmd,
            "returncode": rc,
            "timed_out": timed_out,
            "duration_ms": duration_ms,
            "stdout": stdout,
            "stderr": stderr,
            "output": combined[-8000:],
        }

    def _collect_worker_changed_paths(
        self,
        ws_path: Optional[Path],
        branch_name: Optional[str],
    ) -> List[str]:
        changed: Set[str] = set()
        base_head = self._head_commit(self.repo_root)

        if ws_path is not None and ws_path.exists():
            is_inh = ws_path == self.repo_root
            st_res = self._run_git(["status", "--porcelain"], cwd=ws_path, check=False)
            if st_res.returncode == 0:
                for item in self._parse_porcelain_status(st_res.stdout, ignore_swarm_dir=is_inh):
                    if item.get("path"):
                        changed.add(item["path"])
            if not is_inh and base_head is not None:
                if (ws_path / ".git").is_dir():
                    has_base = self._run_git(
                        ["cat-file", "-e", f"{base_head}^{{commit}}"],
                        cwd=ws_path,
                        check=False,
                    )
                    if has_base.returncode != 0:
                        self._run_git(
                            ["fetch", "--quiet", str(self.repo_root), "HEAD"],
                            cwd=ws_path,
                            check=False,
                        )
                diff_res = self._run_git(["diff", "--name-only", base_head], cwd=ws_path, check=False)
                if diff_res.returncode == 0 and diff_res.stdout:
                    for ln in diff_res.stdout.splitlines():
                        if ln.strip():
                            changed.add(ln.strip())
            elif is_inh and base_head is not None:
                diff_res = self._run_git(
                    ["diff", "--name-only", "HEAD", "--", ".", ":(exclude).swarm"],
                    cwd=ws_path,
                    check=False,
                )
                if diff_res.returncode == 0 and diff_res.stdout:
                    for ln in diff_res.stdout.splitlines():
                        if ln.strip():
                            changed.add(ln.strip())

        if branch_name and base_head is not None:
            b_res = self._run_git(
                ["diff", "--name-only", f"HEAD...refs/heads/{branch_name}"],
                cwd=self.repo_root,
                check=False,
            )
            if b_res.returncode == 0 and b_res.stdout:
                for ln in b_res.stdout.splitlines():
                    if ln.strip():
                        changed.add(ln.strip())

        return sorted(changed)

    def merge_workspace(
        self,
        worker_name: str,
        branch_name: Optional[str] = None,
        workspace_path: Optional[str] = None,
        *,
        owned_paths: Optional[Sequence[str]] = None,
        verify_cmd: Optional[str] = None,
        force: bool = False,
        verify_timeout: float = 180.0,
    ) -> Dict[str, Any]:
        worker_name = validate_member_name(worker_name)
        ws_path: Optional[Path] = None
        if workspace_path:
            ws_path = Path(workspace_path).expanduser().resolve()
        else:
            candidate_wt = (self.repo_root / ".swarm" / "worktrees" / worker_name).resolve()
            candidate_clone = (self.repo_root / ".swarm" / "clones" / worker_name).resolve()
            if candidate_wt.exists():
                ws_path = candidate_wt
            elif candidate_clone.exists():
                ws_path = candidate_clone

        is_inherit = branch_name is None and ws_path is not None and ws_path == self.repo_root
        eff_branch = None if is_inherit else (branch_name or f"swarm/{worker_name}")

        # Collect changed paths BEFORE any auto-commit or merge so gates block cleanly
        changed_paths = self._collect_worker_changed_paths(ws_path, eff_branch)
        scope_audit = _audit_owned_paths_safe(changed_paths, owned_paths)

        # Gate 1: Enforced File-Scope Ownership Check
        if scope_audit.get("enforced") and not scope_audit.get("ok") and not force:
            violations = scope_audit.get("violations") or []
            return {
                "ok": False,
                "commit": None,
                "blocked_by": "scope_violation",
                "scope_audit": scope_audit,
                "verification": None,
                "summary": (
                    f"Merge blocked by scope guardrail: out-of-scope edits in "
                    f"{', '.join(str(v) for v in violations)}"
                ),
            }

        # Gate 2: Automated Pre-Merge Verification Command Gate
        verification: Optional[Dict[str, Any]] = None
        clean_verify = str(verify_cmd).strip() if verify_cmd else ""
        if clean_verify and not force:
            gate_cwd = ws_path if (ws_path is not None and ws_path.exists()) else self.repo_root
            verification = self.run_verification_gate(
                gate_cwd,
                clean_verify,
                timeout=verify_timeout,
            )
            if not verification.get("ok"):
                return {
                    "ok": False,
                    "commit": None,
                    "blocked_by": "verify_failed",
                    "scope_audit": scope_audit,
                    "verification": verification,
                    "summary": (
                        f"Merge blocked by verification gate "
                        f"({clean_verify!r} exited {verification.get('returncode')})"
                    ),
                }

        if is_inherit:
            return {
                "ok": True,
                "summary": f"Worker {worker_name} uses inherit workspace; nothing to merge.",
                "commit": self._head_commit(self.repo_root),
                "scope_audit": scope_audit,
                "verification": verification,
            }
        assert eff_branch is not None
        branch_name = eff_branch

        notes: List[str] = []

        if ws_path is not None and ws_path.exists() and ws_path != self.repo_root:
            status_res = self._run_git(["status", "--porcelain"], cwd=ws_path, check=False)
            if status_res.returncode == 0 and status_res.stdout.strip():
                self._run_git(["add", "-A"], cwd=ws_path, check=True)
                prefix = self._git_commit_prefix_args(ws_path)
                commit_res = self._run_git(
                    [
                        *prefix,
                        "commit",
                        "-m",
                        f"swarm({worker_name}): auto-commit uncommitted workspace changes",
                    ],
                    cwd=ws_path,
                    check=False,
                )
                if commit_res.returncode == 0:
                    notes.append("auto-committed dirty workspace changes")

            git_marker = ws_path / ".git"
            if git_marker.is_dir():
                fetch_res = self._run_git(
                    [
                        "fetch",
                        str(ws_path),
                        f"+refs/heads/{branch_name}:refs/heads/{branch_name}",
                    ],
                    cwd=self.repo_root,
                    check=False,
                )
                if fetch_res.returncode != 0:
                    err = (fetch_res.stderr or fetch_res.stdout or "").strip()
                    return {
                        "ok": False,
                        "summary": f"Failed to fetch branch {branch_name} from clone {ws_path}: {err}",
                        "commit": None,
                        "scope_audit": scope_audit,
                        "verification": verification,
                    }

        verify_res = self._run_git(
            ["rev-parse", "--verify", f"refs/heads/{branch_name}"],
            cwd=self.repo_root,
            check=False,
        )
        if verify_res.returncode != 0:
            return {
                "ok": False,
                "summary": f"Branch {branch_name!r} does not exist in {self.repo_root}.",
                "commit": None,
                "scope_audit": scope_audit,
                "verification": verification,
            }

        prefix = self._git_commit_prefix_args(self.repo_root)
        merge_res = self._run_git(
            [
                *prefix,
                "merge",
                "--no-edit",
                "-m",
                f"Merge {branch_name} from swarm worker {worker_name}",
                branch_name,
            ],
            cwd=self.repo_root,
            check=False,
        )
        if merge_res.returncode != 0:
            err_msg = (merge_res.stderr or merge_res.stdout or "merge conflict").strip()
            self._run_git(["merge", "--abort"], cwd=self.repo_root, check=False)
            return {
                "ok": False,
                "summary": f"Merge of {branch_name} failed: {err_msg}",
                "commit": None,
                "blocked_by": "merge_conflict",
                "scope_audit": scope_audit,
                "verification": verification,
            }

        commit_sha = self._head_commit(self.repo_root)
        merge_out = (merge_res.stdout or "").strip().splitlines()
        headline = merge_out[0] if merge_out else f"Merged {branch_name}"
        if notes:
            headline = f"{headline} ({'; '.join(notes)})"
        return {
            "ok": True,
            "summary": headline,
            "commit": commit_sha,
            "scope_audit": scope_audit,
            "verification": verification,
        }

    def cleanup(
        self,
        worker_name: str,
        mode: str,
        workspace_path: str,
        branch_name: Optional[str] = None,
    ) -> None:
        worker_name = validate_member_name(worker_name)
        norm_mode = (mode or "inherit").strip().lower()
        if norm_mode == "inherit" or not workspace_path:
            return

        target = Path(workspace_path).expanduser().resolve()
        if target == self.repo_root:
            return
        self._assert_within_swarm_dir(target)

        if norm_mode == "worktree":
            if target.exists():
                self._run_git(
                    ["worktree", "remove", "--force", str(target)],
                    cwd=self.repo_root,
                    check=False,
                )
                if target.exists():
                    shutil.rmtree(target, ignore_errors=True)
            self._run_git(["worktree", "prune"], cwd=self.repo_root, check=False)
        else:
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)

        if branch_name:
            cur_branch = self._current_branch(self.repo_root)
            if cur_branch != branch_name:
                self._run_git(["branch", "-D", branch_name], cwd=self.repo_root, check=False)

    def snapshot_git_state(
        self,
        members: Optional[Sequence[Any]] = None,
    ) -> Dict[str, Any]:
        """Captures main repository HEAD and all isolated worker branch/worktree commit SHAs for checkpointing."""
        if not self.repo_root.exists():
            return {
                "is_git_repo": False,
                "head_commit": None,
                "head_branch": None,
                "repo_dirty": False,
                "worker_branches": {},
            }

        inside = self._run_git(["rev-parse", "--is-inside-work-tree"], cwd=self.repo_root, check=False)
        if inside.returncode != 0 or inside.stdout.strip() != "true":
            return {
                "is_git_repo": False,
                "head_commit": None,
                "head_branch": None,
                "repo_dirty": False,
                "worker_branches": {},
            }

        head_commit = self._head_commit(self.repo_root)
        if head_commit is None:
            return {
                "is_git_repo": False,
                "head_commit": None,
                "head_branch": None,
                "repo_dirty": False,
                "worker_branches": {},
            }

        head_branch = self._current_branch(self.repo_root)
        st_res = self._run_git(["status", "--porcelain"], cwd=self.repo_root, check=False)
        repo_status = (
            self._parse_porcelain_status(st_res.stdout, ignore_swarm_dir=True)
            if st_res.returncode == 0
            else []
        )
        repo_dirty = len(repo_status) > 0

        worker_branches: Dict[str, Dict[str, Any]] = {}
        seen_branch_names: Set[str] = set()

        for item in (members or []):
            if isinstance(item, dict):
                w_name = str(item.get("name") or "").strip()
                b_name = item.get("branch_name")
                w_mode = str(item.get("workspace_mode") or "inherit").strip().lower()
                w_path = item.get("workspace_path")
            else:
                w_name = str(getattr(item, "name", "") or "").strip()
                b_name = getattr(item, "branch_name", None)
                w_mode = str(getattr(item, "workspace_mode", "inherit") or "inherit").strip().lower()
                w_path = getattr(item, "workspace_path", None)

            if not b_name and w_mode == "inherit":
                continue

            eff_branch = str(b_name or f"swarm/{w_name}").strip()
            sha: Optional[str] = None
            if w_path:
                wp = Path(str(w_path)).expanduser().resolve()
                if wp.exists() and wp != self.repo_root:
                    sha = self._head_commit(wp)
            if sha is None and eff_branch:
                rev_res = self._run_git(
                    ["rev-parse", "--verify", f"refs/heads/{eff_branch}^{{commit}}"],
                    cwd=self.repo_root,
                    check=False,
                )
                if rev_res.returncode == 0 and rev_res.stdout.strip():
                    sha = rev_res.stdout.strip()

            if sha:
                key = w_name or eff_branch
                seen_branch_names.add(eff_branch)
                worker_branches[key] = {
                    "worker": w_name,
                    "branch_name": eff_branch,
                    "mode": w_mode,
                    "workspace_path": str(w_path) if w_path else None,
                    "commit": sha,
                }

        # Also capture any local refs/heads/swarm/* branches not yet listed in members
        refs_res = self._run_git(
            ["for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/swarm"],
            cwd=self.repo_root,
            check=False,
        )
        if refs_res.returncode == 0 and refs_res.stdout:
            for line in refs_res.stdout.splitlines():
                parts = line.strip().split()
                if len(parts) != 2:
                    continue
                b_ref, b_sha = parts[0], parts[1]
                if b_ref in seen_branch_names:
                    continue
                leaf = b_ref.split("/", 1)[1] if "/" in b_ref else b_ref
                cand_wt = (self.repo_root / ".swarm" / "worktrees" / leaf).resolve()
                seen_branch_names.add(b_ref)
                worker_branches.setdefault(
                    leaf,
                    {
                        "worker": leaf,
                        "branch_name": b_ref,
                        "mode": "worktree",
                        "workspace_path": str(cand_wt) if cand_wt.exists() else None,
                        "commit": b_sha,
                    },
                )

        return {
            "is_git_repo": True,
            "head_commit": head_commit,
            "head_branch": head_branch,
            "repo_dirty": repo_dirty,
            "worker_branches": worker_branches,
        }

    def restore_git_state(
        self,
        git_state: Optional[Dict[str, Any]],
        *,
        restore_main: bool = False,
    ) -> Dict[str, Any]:
        """Rolls back isolated worker worktrees/clones/branches (and optionally clean main repo HEAD) to a snapshot."""
        if not isinstance(git_state, dict) or not git_state.get("is_git_repo"):
            return {
                "ok": True,
                "restored_branches": [],
                "skipped": [],
                "main_restored": False,
            }

        restored_list: List[Dict[str, Any]] = []
        skipped_list: List[Dict[str, Any]] = []
        main_restored = False
        swarm_root = (self.repo_root / ".swarm").resolve()

        def _is_safe_subpath(candidate: Path) -> bool:
            try:
                resolved = candidate.resolve()
                resolved.relative_to(swarm_root)
                return resolved != swarm_root
            except ValueError:
                return False

        raw_branches = git_state.get("worker_branches") or {}
        if isinstance(raw_branches, dict):
            for key, entry in raw_branches.items():
                if not isinstance(entry, dict):
                    continue
                w_name = str(entry.get("worker") or key)
                b_name = str(entry.get("branch_name") or "").strip()
                sha = str(entry.get("commit") or "").strip()
                raw_ws = entry.get("workspace_path")

                if not sha or not _HEX_SHA_RE.match(sha):
                    skipped_list.append(
                        {"worker": w_name, "branch_name": b_name, "reason": "invalid commit SHA"}
                    )
                    continue

                ws_path = Path(str(raw_ws)).expanduser().resolve() if raw_ws else None
                if (
                    ws_path is not None
                    and ws_path.is_dir()
                    and _is_safe_subpath(ws_path)
                    and (ws_path / ".git").exists()
                ):
                    has_obj = self._run_git(
                        ["cat-file", "-e", f"{sha}^{{commit}}"],
                        cwd=ws_path,
                        check=False,
                    )
                    if has_obj.returncode != 0:
                        self._run_git(
                            ["fetch", "--quiet", str(self.repo_root), sha],
                            cwd=ws_path,
                            check=False,
                        )
                        has_obj = self._run_git(
                            ["cat-file", "-e", f"{sha}^{{commit}}"],
                            cwd=ws_path,
                            check=False,
                        )
                    if has_obj.returncode != 0:
                        skipped_list.append(
                            {
                                "worker": w_name,
                                "branch_name": b_name,
                                "reason": f"commit {sha} not found in workspace object DB",
                            }
                        )
                        continue

                    rst = self._run_git(["reset", "--hard", sha], cwd=ws_path, check=False)
                    cln = self._run_git(["clean", "-fd"], cwd=ws_path, check=False)
                    if rst.returncode == 0 and cln.returncode == 0:
                        restored_list.append(
                            {
                                "worker": w_name,
                                "branch_name": b_name,
                                "commit": sha,
                                "workspace_path": str(ws_path),
                            }
                        )
                    else:
                        err = (rst.stderr or cln.stderr or "reset/clean failed").strip()
                        skipped_list.append(
                            {"worker": w_name, "branch_name": b_name, "reason": err}
                        )
                    continue

                # Workspace directory absent: update branch ref directly in repo_root if safe
                has_repo_obj = self._run_git(
                    ["cat-file", "-e", f"{sha}^{{commit}}"],
                    cwd=self.repo_root,
                    check=False,
                )
                if has_repo_obj.returncode != 0:
                    skipped_list.append(
                        {
                            "worker": w_name,
                            "branch_name": b_name,
                            "reason": f"commit {sha} not found in repo_root",
                        }
                    )
                    continue

                if not b_name:
                    skipped_list.append(
                        {
                            "worker": w_name,
                            "branch_name": b_name,
                            "reason": "missing branch_name and workspace_path",
                        }
                    )
                    continue

                cur_branch = self._current_branch(self.repo_root)
                if cur_branch == b_name:
                    skipped_list.append(
                        {
                            "worker": w_name,
                            "branch_name": b_name,
                            "reason": "branch is currently checked out in repo_root",
                        }
                    )
                    continue

                br_res = self._run_git(["branch", "-f", b_name, sha], cwd=self.repo_root, check=False)
                if br_res.returncode == 0:
                    restored_list.append(
                        {
                            "worker": w_name,
                            "branch_name": b_name,
                            "commit": sha,
                            "workspace_path": None,
                        }
                    )
                else:
                    skipped_list.append(
                        {
                            "worker": w_name,
                            "branch_name": b_name,
                            "reason": (br_res.stderr or br_res.stdout or "branch update failed").strip(),
                        }
                    )

        if restore_main and git_state.get("head_commit"):
            main_sha = str(git_state["head_commit"]).strip()
            st_res = self._run_git(["status", "--porcelain"], cwd=self.repo_root, check=False)
            dirty_entries = (
                self._parse_porcelain_status(st_res.stdout, ignore_swarm_dir=True)
                if st_res.returncode == 0
                else []
            )
            if dirty_entries:
                skipped_list.append(
                    {
                        "worker": "main",
                        "branch_name": self._current_branch(self.repo_root),
                        "reason": "repo_root has uncommitted changes",
                    }
                )
            elif not _HEX_SHA_RE.match(main_sha):
                skipped_list.append(
                    {
                        "worker": "main",
                        "branch_name": self._current_branch(self.repo_root),
                        "reason": "invalid head_commit SHA",
                    }
                )
            else:
                has_main_obj = self._run_git(
                    ["cat-file", "-e", f"{main_sha}^{{commit}}"],
                    cwd=self.repo_root,
                    check=False,
                )
                if has_main_obj.returncode != 0:
                    skipped_list.append(
                        {
                            "worker": "main",
                            "branch_name": self._current_branch(self.repo_root),
                            "reason": f"commit {main_sha} not found in repo_root",
                        }
                    )
                else:
                    rst_main = self._run_git(
                        ["reset", "--hard", main_sha],
                        cwd=self.repo_root,
                        check=False,
                    )
                    if rst_main.returncode == 0:
                        main_restored = True
                    else:
                        skipped_list.append(
                            {
                                "worker": "main",
                                "branch_name": self._current_branch(self.repo_root),
                                "reason": (rst_main.stderr or "main reset failed").strip(),
                            }
                        )

        return {
            "ok": True,
            "restored_branches": restored_list,
            "skipped": skipped_list,
            "main_restored": main_restored,
        }
