import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "bin/link-instructions"


class LinkInstructions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()  # macOS temp folders are behind a link
        self.gitconfig = self.home / ".gitconfig"

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, home=None):
        base = home or self.home
        return {
            **os.environ,
            "HOME": str(base),
            "GIT_CONFIG_GLOBAL": str(base / ".gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
        }

    def run_script(self, *args, script=SCRIPT, home=None):
        return subprocess.run(
            [sys.executable, str(script), *args, "--allow-worktree"],
            capture_output=True,
            text=True,
            env=self.env(home=home),
        )

    def line_for(self, stdout, label):
        line = next((l for l in stdout.splitlines() if l.startswith(f"{label} ")), None)
        self.assertIsNotNone(line, f"missing line for {label!r} in:\n{stdout}")
        return line

    def skill_places(self, skill_name, home=None):
        base = home or self.home
        return [
            (f"skill {skill_name}", base / ".agents/skills" / skill_name),
            (f"claude skill {skill_name}", base / ".claude/skills" / skill_name),
            (f"agy skill {skill_name}", base / ".gemini/config/skills" / skill_name),
        ]

    def test_links_installed_harnesses_and_skips_missing_ones(self):
        (self.home / ".claude").mkdir()
        (self.home / ".codex").mkdir()
        out = self.run_script()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual((self.home / ".claude/CLAUDE.md").resolve(), REPO / "instructions/AGENTS.md")
        self.assertEqual((self.home / ".codex/AGENTS.md").resolve(), REPO / "instructions/AGENTS.md")
        self.assertEqual((self.home / ".agents/roles.json").resolve(), REPO / "roles.json")
        self.assertFalse((self.home / ".config/opencode").exists())
        self.assertIn("opencode", out.stdout)
        self.assertIn("not installed", out.stdout)

    def test_repairs_a_stale_link_to_an_old_file(self):
        (self.home / ".claude").mkdir()
        old = self.home / "old-rules/home/AGENTS.md"
        old.parent.mkdir(parents=True)
        old.write_text("old rules")
        (self.home / ".claude/CLAUDE.md").symlink_to(old)
        out = self.run_script()
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertEqual((self.home / ".claude/CLAUDE.md").resolve(), REPO / "instructions/AGENTS.md")
        self.assertIn("repaired", out.stdout)

    def test_refuses_to_overwrite_a_real_file_and_fails(self):
        (self.home / ".codex").mkdir()
        real = self.home / ".codex/AGENTS.md"
        real.write_text("hand-written rules")
        out = self.run_script()
        self.assertEqual(out.returncode, 1)
        self.assertFalse(real.is_symlink())
        self.assertEqual(real.read_text(), "hand-written rules")
        self.assertIn("refused", out.stdout)

    def test_rerun_changes_nothing(self):
        (self.home / ".pi/agent").mkdir(parents=True)
        self.run_script()
        out = self.run_script()
        self.assertEqual(out.returncode, 0)
        self.assertNotIn("linked", out.stdout)
        self.assertIn("ok", out.stdout)

    def repo_skills(self):
        skills = sorted(p for p in (REPO / "skills").iterdir() if (p / "SKILL.md").is_file())
        self.assertGreaterEqual(len(skills), 2)
        return skills

    def test_links_every_repo_skill_from_clone_into_all_three_places(self):
        (self.home / ".claude").mkdir()
        (self.home / ".gemini").mkdir()
        skills = self.repo_skills()
        out = self.run_script()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        for repo_skill in skills:
            expected_text = (repo_skill / "SKILL.md").read_text()
            for label, target in self.skill_places(repo_skill.name):
                self.assertTrue(target.is_symlink(), f"{label} ({target}) was not linked")
                self.assertEqual(target.readlink(), repo_skill)
                self.assertEqual((target / "SKILL.md").read_text(), expected_text)
                line = self.line_for(out.stdout, label)
                self.assertTrue(line.endswith(": linked"), line)

    def test_missing_claude_or_gemini_skips_only_that_harness_skill_links(self):
        skills = self.repo_skills()
        cases = [
            ("only gemini", [".gemini"], ".claude", "claude skill", "agy skill"),
            ("only claude", [".claude"], ".gemini", "agy skill", "claude skill"),
            ("neither", [], None, None, None),
        ]
        for case_name, present, absent_dir, skipped_prefix, linked_prefix in cases:
            with self.subTest(case=case_name), tempfile.TemporaryDirectory() as tmpdir:
                home = Path(tmpdir)
                for d in present:
                    (home / d).mkdir()
                out = self.run_script(home=home)
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                if absent_dir is not None:
                    self.assertFalse((home / absent_dir).exists())
                else:
                    self.assertFalse((home / ".claude").exists())
                    self.assertFalse((home / ".gemini").exists())
                for repo_skill in skills:
                    agents_link = home / ".agents/skills" / repo_skill.name
                    self.assertTrue(agents_link.is_symlink(), f"skill {repo_skill.name} was not linked")
                    self.assertEqual(agents_link.resolve(), repo_skill.resolve())
                    if skipped_prefix is not None:
                        skipped_line = self.line_for(out.stdout, f"{skipped_prefix} {repo_skill.name}")
                        self.assertIn("not installed, skipped", skipped_line)
                    else:
                        for prefix in ("claude skill", "agy skill"):
                            skipped_line = self.line_for(out.stdout, f"{prefix} {repo_skill.name}")
                            self.assertIn("not installed, skipped", skipped_line)
                    if linked_prefix is not None:
                        linked_line = self.line_for(out.stdout, f"{linked_prefix} {repo_skill.name}")
                        self.assertTrue(linked_line.endswith(": linked"), linked_line)

    def test_repairs_stale_skill_links_in_all_three_places(self):
        (self.home / ".claude").mkdir()
        (self.home / ".gemini").mkdir()
        skill = self.repo_skills()[0]
        old = self.home / "old-skill"
        old.mkdir()
        for _, target in self.skill_places(skill.name):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(old)
        out = self.run_script()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        for label, target in self.skill_places(skill.name):
            self.assertTrue(target.is_symlink())
            self.assertEqual(target.resolve(), skill.resolve())
            line = self.line_for(out.stdout, label)
            self.assertIn(f"repaired (was -> {old})", line)

    def test_repairs_a_skill_link_that_points_at_itself(self):
        skill = self.repo_skills()[0]
        target = self.home / ".agents/skills" / skill.name
        target.parent.mkdir(parents=True)
        target.symlink_to(skill.name)
        out = self.run_script()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(target.readlink(), skill)

    def test_repairs_dangling_skill_links_in_all_three_places(self):
        (self.home / ".claude").mkdir()
        (self.home / ".gemini").mkdir()
        skill = self.repo_skills()[0]
        missing = self.home / "does-not-exist/skill"
        for _, target in self.skill_places(skill.name):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(missing)
        out = self.run_script()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        for label, target in self.skill_places(skill.name):
            self.assertTrue(target.is_symlink())
            self.assertEqual(target.resolve(), skill.resolve())
            line = self.line_for(out.stdout, label)
            self.assertIn(f"repaired (was -> {missing})", line)

    def test_existing_relative_link_resolving_to_clone_is_ok_and_not_rewritten(self):
        (self.home / ".claude").mkdir()
        (self.home / ".gemini").mkdir()
        skill = self.repo_skills()[0]
        agents_link = self.home / ".agents/skills" / skill.name
        claude_link = self.home / ".claude/skills" / skill.name
        agy_link = self.home / ".gemini/config/skills" / skill.name
        agents_link.parent.mkdir(parents=True)
        claude_link.parent.mkdir(parents=True)
        agy_link.parent.mkdir(parents=True)
        agents_rel = Path(os.path.relpath(skill, agents_link.parent))
        claude_rel = Path("../../.agents/skills") / skill.name
        agy_rel = Path("../../../.agents/skills") / skill.name
        agents_link.symlink_to(agents_rel)
        claude_link.symlink_to(claude_rel)
        agy_link.symlink_to(agy_rel)
        for _, target in self.skill_places(skill.name):
            self.assertEqual(target.resolve(), skill.resolve())
        before = {target: target.readlink() for _, target in self.skill_places(skill.name)}
        out = self.run_script()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        for label, target in self.skill_places(skill.name):
            line = self.line_for(out.stdout, label)
            self.assertTrue(line.endswith(": ok"), line)
            self.assertEqual(target.readlink(), before[target])
            self.assertEqual(target.resolve(), skill.resolve())

    def test_rerun_with_all_skill_links_changes_nothing(self):
        (self.home / ".claude").mkdir()
        (self.home / ".gemini").mkdir()
        skills = self.repo_skills()
        out1 = self.run_script()
        self.assertEqual(out1.returncode, 0, out1.stdout + out1.stderr)
        all_links = [
            self.home / ".claude/CLAUDE.md",
            self.home / ".gemini/AGENTS.md",
            self.home / ".agents/roles.json",
        ]
        for repo_skill in skills:
            for _, target in self.skill_places(repo_skill.name):
                all_links.append(target)
        for link_path in all_links:
            self.assertTrue(link_path.is_symlink(), f"{link_path} was not created on first run")
        before = {p: p.readlink() for p in all_links}
        out2 = self.run_script()
        self.assertEqual(out2.returncode, 0, out2.stdout + out2.stderr)
        self.assertNotIn("linked", out2.stdout)
        self.assertNotIn("repaired", out2.stdout)
        for repo_skill in skills:
            for label, _ in self.skill_places(repo_skill.name):
                line = self.line_for(out2.stdout, label)
                self.assertTrue(line.endswith(": ok"), line)
        after = {p: p.readlink() for p in all_links}
        self.assertEqual(after, before)

    def test_refuses_to_replace_a_real_directory_where_a_skill_link_goes(self):
        skills = self.repo_skills()
        blocked_skill = skills[0]
        expected_msg = (
            'refused: a real folder is there; if it is an old copy, '
            f'remove it with "npx skills remove {blocked_skill.name} -g" and re-run'
        )
        for place_idx in range(3):
            with tempfile.TemporaryDirectory() as tmpdir:
                home = Path(tmpdir)
                (home / ".claude").mkdir()
                (home / ".gemini").mkdir()
                places = self.skill_places(blocked_skill.name, home=home)
                blocked_label, real = places[place_idx]
                with self.subTest(place=blocked_label):
                    real.mkdir(parents=True)
                    (real / "SKILL.md").write_text("hand-made")
                    (real / "extra.txt").write_text("keep me")
                    out = self.run_script(home=home)
                    self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
                    self.assertFalse(real.is_symlink())
                    self.assertEqual((real / "SKILL.md").read_text(), "hand-made")
                    self.assertEqual((real / "extra.txt").read_text(), "keep me")
                    self.assertEqual(sorted(p.name for p in real.iterdir()), ["SKILL.md", "extra.txt"])
                    line = self.line_for(out.stdout, blocked_label)
                    self.assertTrue(line.endswith(f": {expected_msg}"), line)
                    for repo_skill in skills:
                        for label, target in self.skill_places(repo_skill.name, home=home):
                            if target == real:
                                continue
                            self.assertTrue(target.is_symlink(), f"{label} ({target}) was not linked")
                            self.assertEqual(target.resolve(), repo_skill.resolve())
                    self.assertEqual((home / ".claude/CLAUDE.md").resolve(), REPO / "instructions/AGENTS.md")
                    self.assertEqual((home / ".gemini/AGENTS.md").resolve(), REPO / "instructions/AGENTS.md")
                    self.assertEqual((home / ".agents/roles.json").resolve(), REPO / "roles.json")

    def test_script_does_not_mention_npx_skills_add(self):
        self.assertNotIn("npx skills add", SCRIPT.read_text())

    def test_missing_source_in_clone_prints_skipped_not_in_this_clone(self):
        repo = self.make_clone("clone")
        (self.home / ".claude").mkdir()
        out = self.run_copy(repo)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        line = self.line_for(out.stdout, "roles")
        self.assertIn("skipped: not in this clone", line)
        self.assertNotIn("npx skills add", out.stdout)
        self.assertFalse((self.home / ".agents/roles.json").exists())
        self.assertFalse((self.home / ".agents/roles.json").is_symlink())
        self.assertEqual((self.home / ".claude/CLAUDE.md").resolve(), (repo / "instructions/AGENTS.md").resolve())

    def hooks_path_config(self):
        out = subprocess.run(
            ["git", "config", "--file", str(self.gitconfig), "--get", "core.hooksPath"],
            capture_output=True,
            text=True,
            env=self.env(),
        )
        return out.stdout.strip() if out.returncode == 0 else None

    def test_sets_global_hooks_path_and_is_idempotent(self):
        out1 = self.run_script()
        self.assertEqual(out1.returncode, 0, out1.stdout + out1.stderr)
        self.assertEqual(self.hooks_path_config(), str(REPO / "hooks"))
        line1 = next((l for l in out1.stdout.splitlines() if l.startswith("git hooks ")), None)
        self.assertIsNotNone(line1, out1.stdout)
        self.assertIn("set", line1)

        out2 = self.run_script()
        self.assertEqual(out2.returncode, 0, out2.stdout + out2.stderr)
        self.assertEqual(self.hooks_path_config(), str(REPO / "hooks"))
        line2 = next((l for l in out2.stdout.splitlines() if l.startswith("git hooks ")), None)
        self.assertIsNotNone(line2, out2.stdout)
        self.assertTrue(line2.endswith("ok"), line2)

    def test_skips_global_hooks_path_when_pointed_elsewhere(self):
        subprocess.run(
            ["git", "config", "--file", str(self.gitconfig), "core.hooksPath", "/elsewhere/hooks"],
            check=True,
            env=self.env(),
        )
        out = self.run_script()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.hooks_path_config(), "/elsewhere/hooks")
        line = next((l for l in out.stdout.splitlines() if l.startswith("git hooks ")), None)
        self.assertIsNotNone(line, out.stdout)
        self.assertIn("skipped", line)
        self.assertIn("/elsewhere/hooks", line)

    def make_clone(self, name, *init_args):
        repo = self.home / name
        repo.mkdir()
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "init", "-q", *init_args, str(repo)], check=True, env=self.env())
        (repo / "bin").mkdir()
        (repo / "bin/link-instructions").write_text(SCRIPT.read_text())
        (repo / "instructions").mkdir()
        (repo / "instructions/AGENTS.md").write_text("rules\n")
        subprocess.run([*git, "-C", str(repo), "add", "."], check=True, env=self.env())
        subprocess.run([*git, "-C", str(repo), "commit", "-qm", "init"], check=True, env=self.env())
        return repo

    def run_copy(self, repo):
        return subprocess.run([sys.executable, str(repo / "bin/link-instructions")], capture_output=True, text=True, env=self.env())

    def test_refuses_to_link_from_a_linked_git_worktree(self):
        repo = self.make_clone("clone")
        wt = self.home / "wt"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(wt)], check=True, env=self.env())
        (self.home / ".claude").mkdir()
        out = self.run_copy(wt)
        self.assertEqual(out.returncode, 2)
        self.assertIn("worktree", out.stderr)
        self.assertEqual(list((self.home / ".claude").iterdir()), [])

    def test_links_from_a_clone_whose_git_dir_lives_elsewhere(self):
        repo = self.make_clone("clone", "--separate-git-dir", str(self.home / "gitdir"))
        (self.home / ".claude").mkdir()
        out = self.run_copy(repo)
        self.assertNotEqual(out.returncode, 2, out.stderr)
        self.assertTrue((self.home / ".claude/CLAUDE.md").is_symlink())

    def test_links_home_thread_skill_from_clone_into_all_three_places(self):
        source = REPO / "skills/home-thread"
        self.assertTrue((source / "SKILL.md").is_file(), f"missing {(source / 'SKILL.md').relative_to(REPO)}")
        repo = self.make_clone("clone")
        shutil.copytree(source, repo / "skills/home-thread")
        (self.home / ".claude").mkdir()
        (self.home / ".gemini").mkdir()
        out = self.run_copy(repo)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        expected_text = (source / "SKILL.md").read_text()
        for label, target in self.skill_places("home-thread"):
            self.assertTrue(target.is_symlink(), f"{label} ({target}) was not linked")
            self.assertEqual(target.resolve(), (repo / "skills/home-thread").resolve())
            self.assertEqual((target / "SKILL.md").read_text(), expected_text)
            line = self.line_for(out.stdout, label)
            self.assertTrue(line.endswith(": linked"), line)

if __name__ == "__main__":
    unittest.main()
