"""End-to-end tests for scripts/commit.sh and scripts/install.sh.

Each test builds a throwaway copy of the project with its own git repo.
"GitHub" is a local bare repo, reached through a fake `ssh` on PATH that
records the options it was given. A fake `crontab` stores the table in a file.
"""
import fcntl
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent

FAKE_SSH = """#!/bin/sh
printf '%s\\n' "agent=${SSH_AUTH_SOCK:-none}" "$@" >> "$FAKE_SSH_LOG"
if [ -n "$FAKE_SSH_FAIL" ]; then echo "fake ssh: connection refused" >&2; exit 255; fi
for last; do :; done
cd "$FAKE_REMOTE_ROOT" || exit 1
exec sh -c "git ${last#git-}"
"""

FAKE_CRONTAB = """#!/bin/sh
case "$1" in
    -l) if [ -f "$FAKE_CRONTAB" ]; then cat "$FAKE_CRONTAB"; else echo "no crontab for you" >&2; exit 1; fi ;;
    -) cat > "$FAKE_CRONTAB" ;;
    *) exit 2 ;;
esac
"""


class ScriptTestCase(unittest.TestCase):
    """Sets up: a project copy at self.work, a bare 'GitHub' repo, fake ssh and crontab."""

    work_name = "work"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = self.tmp / "bin"
        self.remotes = self.tmp / "remotes"
        self.work = self.tmp / self.work_name
        self.crontab_file = self.tmp / "crontab.txt"
        self.ssh_log = self.tmp / "ssh.log"
        for folder in (self.bin, self.remotes, self.work / "scripts"):
            folder.mkdir(parents=True)
        self.write_exe(self.bin / "ssh", FAKE_SSH)
        self.write_exe(self.bin / "crontab", FAKE_CRONTAB)

        shutil.copy(PROJECT / "notebot.py", self.work)
        shutil.copy(PROJECT / ".gitignore", self.work)
        for script in ("commit.sh", "install.sh"):
            shutil.copy(PROJECT / "scripts" / script, self.work / "scripts")

        gitconfig = self.tmp / "gitconfig"
        gitconfig.write_text("[user]\n\tname = Test\n\temail = test@example.com\n[init]\n\tdefaultBranch = main\n")
        self.env = {
            "PATH": f"{self.bin}:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.tmp),
            "GIT_CONFIG_GLOBAL": str(gitconfig),
            "GIT_CONFIG_NOSYSTEM": "1",
            "FAKE_SSH_LOG": str(self.ssh_log),
            "FAKE_REMOTE_ROOT": str(self.remotes),
            "FAKE_CRONTAB": str(self.crontab_file),
            "NOTES_RETRY_DELAY": "0",
            "NOTES_PUSH_RETRIES": "2",
            "LANG": "C.UTF-8",
        }
        self.bare = self.make_bare("remote.git")
        self.git("init", "-q")
        self.git("remote", "add", "origin", "git@github.com:remote.git")

    # -- helpers ---------------------------------------------------------------
    @staticmethod
    def write_exe(path, text):
        path.write_text(text)
        path.chmod(0o755)

    def make_bare(self, name):
        bare = self.remotes / name
        bare.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True, env=self.env)
        return bare

    def git(self, *args, cwd=None):
        result = subprocess.run(["git", *args], cwd=cwd or self.work, env=self.env,
                                capture_output=True, text=True, check=True)
        return result.stdout.strip()

    def run_script(self, name, *args, extra_env=None, cwd=None):
        env = {**self.env, **(extra_env or {})}
        return subprocess.run([str(self.work / "scripts" / name), *args], cwd=cwd or self.tmp,
                              env=env, capture_output=True, text=True, timeout=60)

    def remote_commits(self):
        result = subprocess.run(["git", "--git-dir", str(self.bare), "log", "--format=%s", "main"],
                                env=self.env, capture_output=True, text=True)
        return result.stdout.strip().splitlines()

    def remote_file(self, path="NOTES.md"):
        return self.git("--git-dir", str(self.bare), "show", f"main:{path}")

    def ssh_args(self):
        return self.ssh_log.read_text().splitlines() if self.ssh_log.exists() else []

    def crontab_lines(self):
        return self.crontab_file.read_text().splitlines() if self.crontab_file.exists() else []


class CommitScriptTests(ScriptTestCase):
    def test_first_run_writes_commits_and_pushes(self):
        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(len(self.remote_commits()), 1)
        self.assertTrue(self.remote_commits()[0].startswith("notes: "))
        self.assertIn("# Daily Notes", self.remote_file())
        self.assertIn("pushed to origin/main", result.stdout)

    def test_five_runs_make_five_commits_under_one_heading(self):
        for _ in range(5):
            result = self.run_script("commit.sh")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.remote_commits()), 5)
        notes = self.remote_file()
        self.assertEqual(notes.count("\n## "), 1)
        self.assertEqual(sum(line.startswith("- **") for line in notes.splitlines()), 5)

    def test_git_is_told_never_to_prompt(self):
        self.run_script("commit.sh")
        self.assertIn("BatchMode=yes", self.ssh_args())
        self.assertNotIn("-i", self.ssh_args())

    def test_ssh_key_from_config_is_used_even_with_spaces_in_path(self):
        key = self.tmp / "my keys" / "id bot"
        (self.work / ".notebot.env").write_text(f"NOTES_SSH_KEY={shlex.quote(str(key))}\n")
        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        args = self.ssh_args()
        self.assertEqual(args[args.index("-i") + 1], str(key))
        self.assertIn("IdentitiesOnly=yes", args)

    def test_https_remote_is_refused_before_anything_is_written(self):
        self.git("remote", "set-url", "origin", "https://github.com/me/notes.git")
        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 1)
        self.assertIn("has to be an SSH URL", result.stderr)
        self.assertFalse((self.work / "NOTES.md").exists())

    def test_plain_path_remote_is_refused(self):
        self.git("remote", "set-url", "origin", str(self.bare))
        self.assertEqual(self.run_script("commit.sh").returncode, 1)
        self.assertEqual(self.remote_commits(), [])

    def test_missing_remote_is_refused(self):
        self.git("remote", "remove", "origin")
        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no 'origin' remote", result.stderr)

    def test_offline_run_keeps_commit_and_next_run_pushes_both(self):
        offline = self.run_script("commit.sh", extra_env={"FAKE_SSH_FAIL": "1"})
        self.assertEqual(offline.returncode, 1)
        self.assertIn("push failed", offline.stderr)
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1")
        self.assertEqual(self.remote_commits(), [])

        online = self.run_script("commit.sh")
        self.assertEqual(online.returncode, 0, online.stderr)
        self.assertEqual(len(self.remote_commits()), 2)

    def test_changes_made_on_github_are_pulled_in_first(self):
        self.run_script("commit.sh")
        other = self.tmp / "other"
        self.git("clone", "-q", str(self.bare), str(other), cwd=self.tmp)
        (other / "README.md").write_text("edited on github\n")
        self.git("add", "README.md", cwd=other)
        self.git("commit", "-qm", "readme", cwd=other)
        self.git("push", "-q", "origin", "main", cwd=other)

        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.remote_commits()), 3)
        self.assertEqual((self.work / "README.md").read_text(), "edited on github\n")

    def test_brand_new_clone_starts_from_existing_history(self):
        self.run_script("commit.sh")
        shutil.rmtree(self.work / ".git")
        (self.work / "NOTES.md").unlink()
        self.git("init", "-q")
        self.git("remote", "add", "origin", "git@github.com:remote.git")

        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.remote_commits()), 2)
        self.assertEqual(self.remote_file().count("# Daily Notes"), 1)

    def test_other_work_in_progress_is_left_alone(self):
        self.run_script("commit.sh")
        (self.work / "draft.txt").write_text("half done\n")
        (self.work / "staged.txt").write_text("staged but not mine to commit\n")
        self.git("add", "staged.txt")

        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "NOTES.md")
        self.assertTrue((self.work / "draft.txt").exists())
        self.assertIn("A  staged.txt", self.git("status", "--porcelain"))

    def test_second_run_while_first_is_busy_is_skipped(self):
        lock_path = self.work / ".git" / "notebot.lock"
        with open(lock_path, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 0)
        self.assertIn("skipping", result.stdout)
        self.assertFalse((self.work / "NOTES.md").exists())

    def test_detached_head_is_refused(self):
        self.run_script("commit.sh")
        self.git("checkout", "-q", "--detach")
        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 1)
        self.assertIn("detached", result.stderr)

    def test_broken_notes_file_stops_the_run(self):
        (self.work / "NOTES.md").mkdir()
        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 1)
        self.assertIn("note generator failed", result.stderr)
        self.assertEqual(self.remote_commits(), [])

    def test_notes_file_name_can_be_changed(self):
        (self.work / ".notebot.env").write_text("NOTES_FILE=journal.md\n")
        result = self.run_script("commit.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("# Daily Notes", self.remote_file("journal.md"))

    def test_runs_from_any_working_directory(self):
        result = self.run_script("commit.sh", cwd="/")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unknown_option_is_refused(self):
        result = self.run_script("commit.sh", "--yolo")
        self.assertEqual(result.returncode, 1)
        self.assertIn("unknown option", result.stderr)

    def test_check_passes_and_writes_nothing(self):
        result = self.run_script("commit.sh", "--check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.work / "NOTES.md").exists())

    def test_check_fails_when_ssh_fails(self):
        result = self.run_script("commit.sh", "--check", extra_env={"FAKE_SSH_FAIL": "1"})
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot reach", result.stderr)


class InstallScriptTests(ScriptTestCase):
    def install(self, *args, **kwargs):
        return self.run_script("install.sh", *args, **kwargs)

    def our_lines(self):
        return [line for line in self.crontab_lines() if line.endswith(f"# notebot:{self.work}")]

    def test_installs_one_job_five_times_a_day(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.our_lines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("0 9,12,15,18,21 * * * "))
        self.assertIn(str(self.work / "scripts" / "commit.sh"), lines[0])
        self.assertTrue((self.work / "logs").is_dir())

    def test_installing_twice_keeps_one_job(self):
        self.install()
        self.install("--hours", "1,2,3,4,5", "--minute", "30")
        lines = self.our_lines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("30 1,2,3,4,5 * * * "))

    def test_other_cron_jobs_survive_install_and_uninstall(self):
        neighbours = ["MAILTO=me", "*/5 * * * * echo hi", f"0 1 * * * x # notebot:{self.work}2"]
        self.crontab_file.write_text("\n".join(neighbours) + "\n")
        self.install()
        self.assertEqual(self.crontab_lines()[:3], neighbours)
        self.assertEqual(len(self.our_lines()), 1)

        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.crontab_lines(), neighbours)

    def test_uninstall_without_any_crontab_is_fine(self):
        result = self.install("--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.our_lines(), [])

    def test_installed_job_really_works_in_a_cron_like_shell(self):
        self.install()
        command = self.our_lines()[0].split(" * * * ", 1)[1]
        cron_env = {**self.env, "PATH": f"{self.bin}:/usr/bin:/bin", "SHELL": "/bin/sh"}
        subprocess.run(["/bin/sh", "-c", command], env=cron_env, cwd=str(self.tmp), check=True, timeout=60)
        self.assertEqual(len(self.remote_commits()), 1)
        self.assertIn("pushed to origin/main", (self.work / "logs" / "notebot.log").read_text())

    def test_works_when_scripts_lost_their_exec_bit(self):
        # Happens when the repo was committed from a filesystem git can't track modes on.
        for script in ("install.sh", "commit.sh"):
            (self.work / "scripts" / script).chmod(0o644)
        result = subprocess.run(["bash", str(self.work / "scripts" / "install.sh")], cwd=self.tmp,
                                env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        command = self.our_lines()[0].split(" * * * ", 1)[1]
        subprocess.run(["/bin/sh", "-c", command], env=self.env, cwd=str(self.tmp), check=True, timeout=60)
        self.assertEqual(len(self.remote_commits()), 1)

    def test_https_github_remote_is_switched_to_ssh(self):
        self.make_bare("someone/notes.git")
        for url in ("https://github.com/someone/notes.git", "https://user:token@github.com/someone/notes"):
            self.git("remote", "set-url", "origin", url)
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.git("remote", "get-url", "origin"), "git@github.com:someone/notes.git")

    def test_non_github_https_remote_is_refused(self):
        self.git("remote", "set-url", "origin", "https://gitlab.com/someone/notes.git")
        result = self.install()
        self.assertEqual(result.returncode, 1)
        self.assertIn("clone the repo over SSH", result.stderr)
        self.assertEqual(self.crontab_lines(), [])

    def test_bad_schedules_are_refused_and_crontab_untouched(self):
        bad = [("--hours", "25"), ("--hours", "9,9"), ("--hours", "nine"), ("--hours", ""),
               ("--hours", "9,,12"), ("--hours", "-1"), ("--hours", "9 12"), ("--hours", "09,9"),
               ("--minute", "60"), ("--minute", "x"), ("--minute", "")]
        for flag, value in bad:
            with self.subTest(flag=flag, value=value):
                result = self.install(flag, value)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertEqual(self.crontab_lines(), [])

    def test_flag_without_value_is_refused(self):
        result = self.install("--hours")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.crontab_lines(), [])

    def test_missing_key_file_is_refused(self):
        result = self.install("--key", str(self.tmp / "nope"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("does not exist", result.stderr)

    def test_key_is_saved_privately_and_used_by_cron(self):
        key = self.tmp / "my keys" / "id_bot"
        key.parent.mkdir()
        key.write_text("not a real key")
        result = self.install("--key", str(key), cwd=self.tmp / "my keys")
        self.assertEqual(result.returncode, 0, result.stderr)
        config = self.work / ".notebot.env"
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
        sourced = subprocess.run(["bash", "-c", 'source "$1" && printf %s "$NOTES_SSH_KEY"', "_", str(config)],
                                 capture_output=True, text=True, check=True)
        self.assertEqual(sourced.stdout, str(key))
        args = self.ssh_args()
        self.assertEqual(args[args.index("-i") + 1], str(key))

    def test_relative_key_path_is_made_absolute(self):
        (self.tmp / "id_rel").write_text("x")
        self.install("--key", "id_rel", cwd=self.tmp)
        self.assertIn(str(self.tmp / "id_rel"), (self.work / ".notebot.env").read_text())

    def test_failing_ssh_blocks_install(self):
        result = self.install(extra_env={"FAKE_SSH_FAIL": "1"})
        self.assertEqual(result.returncode, 1)
        self.assertIn("the push check failed", result.stderr)
        self.assertEqual(self.crontab_lines(), [])

    def test_ssh_check_runs_without_the_agent_like_cron_does(self):
        result = self.install(extra_env={"SSH_AUTH_SOCK": "/tmp/agent.sock"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("agent=none", self.ssh_args())
        self.assertNotIn("agent=/tmp/agent.sock", self.ssh_args())

    def test_skip_ssh_check_installs_even_when_offline(self):
        result = self.install("--skip-ssh-check", extra_env={"FAKE_SSH_FAIL": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.our_lines()), 1)

    def test_unknown_option_shows_usage(self):
        result = self.install("--please")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Usage:", result.stderr)

    def test_help(self):
        result = self.install("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("--uninstall", result.stdout)

    @unittest.skipIf(shutil.which("crontab"), "this machine has a real crontab on PATH")
    def test_missing_crontab_points_to_cronie(self):
        (self.bin / "crontab").unlink()
        result = self.install()
        self.assertEqual(result.returncode, 1)
        self.assertIn("cronie", result.stderr)


class PercentPathTests(ScriptTestCase):
    work_name = "100%notes"

    def test_repo_path_with_percent_is_refused(self):
        result = self.run_script("install.sh")
        self.assertEqual(result.returncode, 1)
        self.assertIn("'%'", result.stderr)
        self.assertEqual(self.crontab_lines(), [])


if __name__ == "__main__":
    unittest.main()
