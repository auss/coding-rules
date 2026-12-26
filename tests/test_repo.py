import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
EM_DASH = "—"
EM_DASH_RULE = (f'- In text you write, use a plain dash "-" instead of the em dash "{EM_DASH}". '
                'Do not change existing em dashes in lines you would not otherwise touch.')
EM_DASH_SUFFIXES = (".md", ".json", ".py", ".yaml", ".yml", "")
RULE_FILE = "instructions/AGENTS.md"
BRIEF = REPO / "skills/multi-llm-default/references/brief.md"
GATE_COMMAND = "uv run --no-project --python 3.9 --with-requirements requirements-dev.txt python bin/gate"


def tracked_and_new_files():
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                         cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [REPO / p for p in out.splitlines() if (REPO / p).is_file()]


def em_dash_checked(path):
    path = Path(path)
    return path.suffix in EM_DASH_SUFFIXES and path.name != "test_repo.py"


def em_dash_lines(relpath, text):
    """Line numbers holding an em dash, except the rule's own line in the rule's own file."""
    return [n for n, line in enumerate(text.splitlines(), 1)
            if EM_DASH in line and not (relpath == RULE_FILE and line == EM_DASH_RULE)]


def requirement_pins(text):
    pins = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)", line)
        if not m:
            raise AssertionError(f"requirements-dev.txt line is not an exact == pin: {raw}")
        pins.append((m.group(1), m.group(2)))
    return pins


def pin_mismatches(pins, installed_version=importlib.metadata.version):
    errors = []
    for name, expected in pins:
        try:
            actual = installed_version(name)
        except importlib.metadata.PackageNotFoundError:
            errors.append(f"{name}=={expected} is not installed; run the gate with: {GATE_COMMAND}")
            continue
        if actual != expected:
            errors.append(f"{name} is {actual}, expected {expected}; run the gate with: {GATE_COMMAND}")
    return errors


def frontmatter(path):
    text = path.read_text()
    if not text.startswith("---\n"):
        return {}
    block = text[4:text.index("\n---", 4)]
    pairs = (line.split(":", 1) for line in block.splitlines() if ":" in line and not line[0].isspace())
    return {key.strip(): value.strip() for key, value in pairs}


class Repo(unittest.TestCase):
    def test_no_em_dashes_outside_the_rule_that_bans_them(self):
        for path in tracked_and_new_files():
            if not em_dash_checked(path):
                continue
            relpath = str(path.relative_to(REPO))
            for n in em_dash_lines(relpath, path.read_text(errors="ignore")):
                self.fail(f"{relpath}:{n} contains an em dash")

    def test_the_em_dash_check_covers_yaml_files(self):
        self.assertTrue(em_dash_checked(Path(".github/workflows/test.yml")))
        self.assertTrue(em_dash_checked(Path("config.yaml")))
        self.assertFalse(em_dash_checked(Path("tests/test_repo.py")))
        self.assertEqual(em_dash_lines("config.yaml", f"note: a {EM_DASH} b\n"), [1])
        self.assertEqual(em_dash_lines(".github/workflows/test.yml", f"# a {EM_DASH} b\n"), [1])

    def test_the_em_dash_check_allows_only_the_rule_line(self):
        self.assertIn(EM_DASH_RULE, (REPO / RULE_FILE).read_text().splitlines())
        self.assertEqual(em_dash_lines(RULE_FILE, f"# x\n{EM_DASH_RULE}\n"), [])
        self.assertEqual(em_dash_lines(RULE_FILE, f"{EM_DASH_RULE}\nfoo {EM_DASH} bar\n"), [2])
        self.assertEqual(em_dash_lines(RULE_FILE, f"  {EM_DASH_RULE}\n"), [1])
        self.assertEqual(em_dash_lines("README.md", f"{EM_DASH_RULE}\n"), [1])
        self.assertEqual(em_dash_lines(RULE_FILE, f'- Never use the em dash "{EM_DASH}".\n'), [1])

    def test_the_worker_brief_scopes_the_em_dash_rule_to_added_lines(self):
        template = BRIEF.read_text().split("```text\n", 1)[1].split("```", 1)[0]
        self.assertEqual(template.splitlines()[0], "Brief template: v3")
        must = template.split("Must:\n", 1)[1].split("\n\n", 1)[0]
        never = template.split("Never:\n", 1)[1].split("\n\n", 1)[0]
        self.assertIn("em dash", must)
        self.assertIn("Leave existing lines unchanged", must)
        self.assertNotIn("em dash", never)

    def test_relative_markdown_links_resolve(self):
        for path in tracked_and_new_files():
            if path.suffix != ".md":
                continue
            for target in re.findall(r"\]\(([^)#\s]+)", path.read_text()):
                if "://" in target or target.startswith("mailto:"):
                    continue
                self.assertTrue((path.parent / target).exists(), f"{path.relative_to(REPO)} links to missing {target}")

    def test_role_table_is_consistent(self):
        table = json.loads((REPO / "roles.json").read_text())
        for model, cap in table["limits"]["effortCaps"].items():
            self.assertIn(cap, EFFORTS, model)
        for role, candidates in table["roles"].items():
            self.assertTrue(candidates, role)
            for c in candidates:
                self.assertIn(c["family"], table["routes"], f"{role}: {c['model']} has no route")
                self.assertNotIn(c["family"], table["limits"]["excludeFamilies"], f"{role}: {c['model']} is excluded")
                self.assertIn("quota", c, f"{role}: {c['model']} names no quota provider")
                if "effort" in c:
                    self.assertIn(c["effort"], EFFORTS, f"{role}: {c['model']}")

    def test_role_table_excludes_sonnet_from_hard_and_sonnet_or_luna_from_reviewer(self):
        table = json.loads((REPO / "roles.json").read_text())
        for role, banned in {"implementer-hard": ["sonnet"], "reviewer": ["sonnet", "luna"]}.items():
            for c in table["roles"][role]:
                for name in banned:
                    self.assertNotIn(name, c["model"].lower(), f"{role}: the owner ruled out {name} (ADR 0019)")

    def test_every_skill_is_named_after_its_directory(self):
        skills = sorted((REPO / "skills").glob("*/SKILL.md"))
        self.assertTrue(skills)
        for path in skills:
            self.assertEqual(frontmatter(path).get("name"), path.parent.name, path.relative_to(REPO))

    def test_friction_skill_is_owner_invoked_only(self):
        path = REPO / "skills/report-coding-rules-friction/SKILL.md"
        self.assertEqual(frontmatter(path).get("disable-model-invocation"), "true")

    def test_home_thread_skill_is_owner_invoked_only(self):
        path = REPO / "skills/home-thread/SKILL.md"
        self.assertTrue(path.is_file(), f"missing {path.relative_to(REPO)}")
        self.assertEqual(frontmatter(path).get("disable-model-invocation"), "true")

    def test_home_thread_skill_launch_json_starts_work_safely(self):
        path = REPO / "skills/home-thread/SKILL.md"
        self.assertTrue(path.is_file(), f"missing {path.relative_to(REPO)}")
        blocks = re.findall(r"(?ms)^```json[ \t]*\n(.*?)^```[ \t]*$", path.read_text())
        self.assertEqual(len(blocks), 1, "expected exactly one ```json block")
        payload = json.loads(blocks[0])
        self.assertIsInstance(payload, dict)
        self.assertEqual(
            set(payload),
            {"projectId", "title", "message", "workspaceStrategy", "notifyOnCompletion"},
        )
        self.assertNotIn("modelSelection", payload)
        strategy = payload["workspaceStrategy"]
        self.assertIsInstance(strategy, dict)
        self.assertEqual(strategy.get("type"), "worktree")
        self.assertIs(strategy.get("startFromOrigin"), True)
        base_ref = strategy.get("baseRef")
        self.assertIsInstance(base_ref, str)
        self.assertTrue(base_ref.startswith("origin/"), base_ref)
        self.assertIs(payload["notifyOnCompletion"], True)

    def test_friction_skill_files_only_into_this_repo(self):
        text = (REPO / "skills/report-coding-rules-friction/SKILL.md").read_text()
        commands = [l for l in text.splitlines() if re.search(r"\bgh (issue|label|search|pr|repo)\b", l)]
        self.assertTrue(commands)
        for line in commands:
            self.assertIn("--repo auss/coding-rules", line)
        self.assertNotIn("gh api", text)

    def test_plan_workers_staffs_full_plans_from_the_real_role_table(self):
        script = REPO / "skills/multi-llm-default/scripts/plan-workers"
        table = json.loads((REPO / "roles.json").read_text())
        # A home without machine.json, so that this machine's own family list cannot change the plan.
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        for implementer in ("implementer-hard", "implementer-routine"):
            roles = [implementer, "test-writer", "scout", "reviewer"]
            out = subprocess.run([sys.executable, str(script), "--roles", str(REPO / "roles.json"), "--quota", "none",
                                  "--project", str(REPO), "--format", "json", *roles], capture_output=True, text=True,
                                 env={**os.environ, "HOME": home.name})
            self.assertEqual(out.returncode, 0, out.stderr)
            plan = json.loads(out.stdout)
            self.assertEqual([w["role"] for w in plan["workers"]], roles, plan["notes"])
            # Two reviewer families and writers from both: the review is a same-family fallback (ADR 0007).
            self.assertEqual([n for n in plan["notes"] if not n.startswith("reviewer: same-family fallback")], [])
            authors = {w["model"] for w in plan["workers"] if w["role"] != "reviewer"}
            self.assertNotIn(plan["workers"][-1]["model"], authors)
            self.check_efforts(table, plan)

    def check_efforts(self, table, plan):
        for w in plan["workers"]:
            self.assertEqual(w["effort"], next(c.get("effort") for c in table["roles"][w["role"]] if c["model"] == w["model"]),
                             f"{w['role']}: table effort exceeds a cap")

    def test_adr_numbers_are_unique(self):
        by_num = {}
        for path in sorted((REPO / "docs/adr").iterdir()):
            if m := re.match(r"^(\d{4})-.*\.md$", path.name):
                by_num.setdefault(m.group(1), []).append(path.name)
        for num, names in by_num.items():
            self.assertEqual(len(names), 1, f"duplicate ADR {num}: {', '.join(names)}")

    def test_pinned_gate_dependencies_are_installed(self):
        req = REPO / "requirements-dev.txt"
        self.assertTrue(req.is_file(), f"missing {req.relative_to(REPO)}")
        pins = requirement_pins(req.read_text())
        self.assertTrue(pins, "requirements-dev.txt has no pins")
        names = {name.lower() for name, _ in pins}
        self.assertIn("pyyaml", names)
        self.assertIn("jsonschema", names)
        mismatches = pin_mismatches(pins)
        self.assertEqual(mismatches, [], "\n".join(mismatches))

    def test_pin_check_reports_missing_and_mismatched_packages(self):
        def lookup(name):
            if name == "PyYAML":
                raise importlib.metadata.PackageNotFoundError(name)
            return "4.0.0"

        errors = pin_mismatches([("PyYAML", "6.0.3"), ("jsonschema", "4.25.1")], lookup)
        self.assertEqual(len(errors), 2)
        self.assertIn("PyYAML", errors[0])
        self.assertIn(GATE_COMMAND, errors[0])
        self.assertIn("jsonschema", errors[1])
        self.assertIn(GATE_COMMAND, errors[1])
        self.assertEqual(pin_mismatches([("jsonschema", "4.0.0")], lookup), [])
        self.assertRaises(AssertionError, requirement_pins, "PyYAML>=6.0\n")

    def test_gate_command_is_pinned_everywhere_it_is_named(self):
        for relpath in ("AGENTS.md", "README.md", ".github/workflows/test.yml"):
            text = (REPO / relpath).read_text()
            self.assertIn(GATE_COMMAND, text, relpath)
            for n, line in enumerate(text.splitlines(), 1):
                self.assertNotIn("unittest discover", line, f"{relpath}:{n} has a non-gate unittest discover command")
                if "bin/gate" in line:
                    self.assertIn(GATE_COMMAND, line, f"{relpath}:{n} has a non-gate bin/gate command")
                    self.assertEqual(line.count("bin/gate"), line.count(GATE_COMMAND),
                                     f"{relpath}:{n} has an extra bin/gate command")
        for relpath in ("bin/gate", "bin/build-factory"):
            self.assertIn(f'GATE = "{GATE_COMMAND}"\n', (REPO / relpath).read_text(), relpath)

    def test_ci_workflow_pins_setup_uv_by_commit_sha(self):
        text = (REPO / ".github/workflows/test.yml").read_text()
        self.assertRegex(text, r"uses:\s*astral-sh/setup-uv@[0-9a-f]{40}\b")
        self.assertNotIn("actions/setup-python", text)


if __name__ == "__main__":
    unittest.main()
