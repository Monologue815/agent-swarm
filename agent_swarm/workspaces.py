from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union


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

    def _branch_and_subdir(self, worker_name: str, swarm_id: str) -> Tuple[str, str]:
        clean_swarm = (swarm_id or "default").strip()
        if not clean_swarm or clean_swarm == "default":
            return f"swarm/{worker_name}", worker_name
        return f"swarm/{clean_swarm}/{worker_name}", f"{clean_swarm}-{worker_name}"

    def prepare(
        self,
        worker_name: str,
        mode: str = "inherit",
        swarm_id: str = "default",
        *,
        base_ref: Optional[str] = None,
    ) -> Tuple[str, Optional[str]]:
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
    ) -> Dict[str, Any]:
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

        return {
            "ok": True,
            "worker": worker_name,
            "mode": norm_mode,
            "workspace_path": str(ws_path),
            "branch_name": branch_name,
            "dirty": dirty,
            "status_files": status_files,
            "commits_ahead": commits_ahead,
            "commit_log": commit_log,
            "diff_stat": diff_stat,
            "patch": patch,
            "truncated": truncated,
        }

    def merge_workspace(
        self,
        worker_name: str,
        branch_name: Optional[str] = None,
        workspace_path: Optional[str] = None,
    ) -> Dict[str, Any]:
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

        if branch_name is None:
            if ws_path is not None and ws_path == self.repo_root:
                return {
                    "ok": True,
                    "summary": f"Worker {worker_name} uses inherit workspace; nothing to merge.",
                    "commit": self._head_commit(self.repo_root),
                }
            branch_name = f"swarm/{worker_name}"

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
        }

    def cleanup(
        self,
        worker_name: str,
        mode: str,
        workspace_path: str,
        branch_name: Optional[str] = None,
    ) -> None:
        norm_mode = (mode or "inherit").strip().lower()
        if norm_mode == "inherit" or not workspace_path:
            return

        target = Path(workspace_path).expanduser().resolve()
        if target == self.repo_root:
            return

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
