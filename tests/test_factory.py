import contextlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin/build-factory"
WORKER = "workers/example/worker.md"
FOREMAN = "workers/orchestrator/worker.md"
FACTORY = "factory.yaml"
SKILL_OUTPUT = "skills/example-skill/SKILL.md"
REVIEW_OUTPUT = "skills/example-skill/references/review.md"
BUILD = "uv run --no-project --python 3.9 --with-requirements requirements-dev.txt python bin/build-factory"
GENERATED = "By bin/build-factory from factory/. Never edit this file by hand: edit factory/ and run bin/build-factory."
BLUEPRINT = ("blueprint",)
PLAN = (*BLUEPRINT, "stages", "plan")
FINISH = (*BLUEPRINT, "stages", "finish")
RULES = (*PLAN, "x-coding-rules", "rules")
TIER_RULE = {"tier": "tiny", "when": "A café typo."}
LIMITS = {
    "maxWorkers": 2, "quotaFloor": 10, "excludeFamilies": ["grok"],
    "effortCaps": {"model": "medium", "vendor/model": "low"},
}
QUOTA_SOURCES = {
    "quota-axi": ["quota-a", "quota-b"],
    "t3": ["t3-c"],
}
PROVIDERS = {
    "quota-a": {
        "signIn": "a login",
        "limits": [
            {"names": ["limit_a", "limit-a"], "models": ["vendor"], "hours": 5},
        ],
    },
    "quota-b": {
        "signIn": "b login",
    },
    "quota-c": {
        "t3": "t3-c",
        "limits": [
            {"names": ["other"], "exceptModels": ["vendor"]},
            {"names": ["unused"], "models": []},
        ],
    },
}


def load_build_factory():
    loader = importlib.machinery.SourceFileLoader("build_factory", str(SCRIPT))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


BUILD_FACTORY = load_build_factory()


def write_yaml(path, data):
    body = path.read_text(encoding="utf-8").split("---\n", 2)[2] if path.suffix == ".md" and path.exists() else ""
    content = yaml.safe_dump(data, sort_keys=False)
    if path.suffix == ".md":
        content = f"---\n{content}---\n{body}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def make_factory(root):
    write_yaml(root / FACTORY, {
        "schemaVersion": "0.2.0", "name": "example", "workerDefaults": {},
        "codeForges": ["github"], "repositories": [{"owner": "example", "name": "project"}],
        "blueprint": {
            "worker": "orchestrator", "start": {"to": "plan"},
            "x-coding-rules": {"skill": {"name": "example-skill", "description": "Work in stages."}},
            "stages": {
                "plan": {
                    "worker": "orchestrator", "description": "Prepare the work.",
                    "prompt": {"file": "stages/plan.md"}, "outputs": "A plan.",
                    "gates": {"approval": {"when": "Approval is needed.", "prompt": "Ask.",
                                           "outputs": "Approved or rejected."}},
                    "to": [
                        {"stage": "plan", "when": "The plan needs changes."},
                        {"stage": "finish", "when": "The plan was approved."},
                        {"stage": "finish", "when": "The plan needs no approval."},
                    ],
                    "x-coding-rules": {"rules": {"tier": [TIER_RULE], "review": [], "tests": []}},
                },
                "finish": {"worker": "example", "prompt": "Finish the work.", "to": "end"},
            },
        },
        "x-coding-rules": {
            "limits": LIMITS,
            "quotaSources": QUOTA_SOURCES,
            "providers": PROVIDERS,
            "harnesses": {
                "a": {"family": "alpha", "quota": "quota-a"},
                "b": {"family": "beta", "quota": "quota-b"},
            },
        },
    })
    write_yaml(root / WORKER, {
        "workerRole": "implement", "harness": {
            "type": "a", "model": "vendor/model", "reasoningLevel": "low",
        },
        "x-coding-rules": {"alternatives": [
            {"type": "b", "model": "alternative", "x-coding-rules": {
                "family": "gamma", "quota": "quota-c",
                "route": "a", "testsFirst": True,
            }},
            {"type": "b", "model": "fallback", "x-coding-rules": {"testsFirst": False}},
        ]},
    })
    write_yaml(root / FOREMAN, {
        "workerRole": "foreman", "harness": {
            "type": "a", "model": "vendor/model", "reasoningLevel": "max",
        },
        "x-coding-rules": {"startedBy": "owner"},
    })
    foreman = root / FOREMAN
    foreman.write_bytes(foreman.read_bytes() + b"\r\nFollow the [workflow](../../factory.yaml) and [start](#stages).\r\n")
    (root / "stages").mkdir()
    (root / "stages/plan.md").write_bytes(
        b"Make a [plan](../factory.yaml#steps) using an [example](https://example.com).\r\n"
        b"\r\n```markdown\r\n[example](missing.md)\r\n```\r\n"
        b"\r\nWrite `[a](missing.md)`, see [`plan`](../factory.yaml).\r\n"
        b"\r\n- An item:\r\n\r\n    ```markdown\r\n    [example](missing.md)\r\n    ```\r\n"
    )


def change(root, file, keys, value):
    path = root / file
    source = path.read_text(encoding="utf-8")
    data = yaml.safe_load(source.split("---")[1] if path.suffix == ".md" else source)
    target = data
    for key in keys[:-1]:
        target = target[key]
    if value is DELETE:
        del target[keys[-1]]
    else:
        target[keys[-1]] = value
    write_yaml(path, data)


def replace(root, file, content):
    (root / file).write_bytes(content)


def add_review_stage(root, prompt=None, body=b"Review the change.\n", stage_file="stages/review.md"):
    if prompt is None:
        prompt = {"file": stage_file}
    change(root, FACTORY, (*FINISH, "to"), "review")
    change(root, FACTORY, (*BLUEPRINT, "stages", "review"), {
        "worker": "example", "prompt": prompt, "to": "end",
    })
    if stage_file is not None and body is not None:
        path = root / stage_file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)


DELETE = object()
EXT = "x-coding-rules"


class FactoryTests(unittest.TestCase):
    maxDiff = None

    def run_factory(self, *args):
        """build-factory's main() in this process: starting Python for each case took most of this file's CPU time."""
        argv = [str(SCRIPT), *map(str, args)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(stderr):
            code = BUILD_FACTORY.main()
        return subprocess.CompletedProcess(argv, code, stdout.getvalue(), stderr.getvalue())

    def run_command(self, *args):
        """The same as a real command."""
        return subprocess.run(
            [sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True,
            cwd=ROOT,
        )

    def test_real_factory(self):
        result = self.run_command("--check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "roles.json: ok", "skills/multi-llm-default/SKILL.md: ok",
            "skills/multi-llm-default/references/review.md: ok",
        ])

    def test_valid_factory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            worker = root / WORKER
            worker.write_bytes(worker.read_bytes().replace(b"\n", b"\r\n"))
            (root / ".DS_Store").touch()
            output = root.parent / "roles.json"
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f"roles.json: written\n{SKILL_OUTPUT}: written\n")
            content = output.read_text(encoding="utf-8")
            self.assertEqual(output.stat().st_mode & 0o777, 0o644)
            mtime = output.stat().st_mtime_ns
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f"roles.json: ok\n{SKILL_OUTPUT}: ok\n")
            self.assertEqual(output.stat().st_mtime_ns, mtime)
        table = json.loads(content)
        self.assertEqual(
            list(table),
            ["generated", "limits", "quotaSources", "providers", "routes", "tierRules", "reviewRules", "testRules", "roles"],
        )
        self.assertEqual(table, {
            "generated": GENERATED,
            "limits": LIMITS, "quotaSources": QUOTA_SOURCES, "providers": PROVIDERS,
            "routes": {"alpha": "a", "beta": "b", "gamma": "a"},
            "tierRules": [TIER_RULE], "reviewRules": [], "testRules": [],
            "roles": {"example": [
                {"model": "vendor/model", "effort": "low", "family": "alpha", "quota": "quota-a"},
                {"model": "alternative", "family": "gamma", "quota": "quota-c", "testsFirst": True},
                {"model": "fallback", "family": "beta", "quota": "quota-b"},
            ]},
        })
        self.assertIn('    {"tier": "tiny", "when": "A café typo."}', content.splitlines())
        self.assertIn(
            '      {"model": "vendor/model", "effort": "low", "family": "alpha", "quota": "quota-a"},',
            content.splitlines(),
        )

    def test_generated_skill(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = root.parent / SKILL_OUTPUT
            self.assertEqual(output.read_bytes(), f"""---
name: example-skill
description: Work in stages.
---

<!-- {GENERATED} -->

Follow the [workflow](../../factory/factory.yaml) and [start](#stages).

## Stages

Start with `plan`.

## Stage: plan

Prepare the work.

Run by: you

Make a [plan](../../factory/factory.yaml#steps) using an [example](https://example.com).

```markdown
[example](missing.md)
```

Write `[a](missing.md)`, see [`plan`](../../factory/factory.yaml).

- An item:

    ```markdown
    [example](missing.md)
    ```

Result: A plan.

**Gate `approval`** opens when: Approval is needed.
- Do: Ask.
- Answers: Approved or rejected.

Next:
- `plan`: The plan needs changes.
- `finish`: The plan was approved.
- `finish`: The plan needs no approval.

## Stage: finish

Run by: a worker, role example

Put this in the brief:
> Finish the work.

Next: `end` (finished)
""".encode())
            output.write_bytes(b"edited")
            result = self.run_factory("--factory", root, "--check")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(SKILL_OUTPUT, result.stderr)
            self.assertEqual(output.read_bytes(), b"edited")

    def test_conditional_start(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            change(root, FACTORY, (*FINISH, "to"), "deliver")
            change(root, FACTORY, (*BLUEPRINT, "stages", "deliver"), {
                "worker": "orchestrator", "prompt": "Deliver.", "to": "end",
            })
            change(root, FACTORY, (*BLUEPRINT, "start", "to"), [
                {"stage": "plan", "when": "Planning is needed."},
                {"stage": "finish", "when": "Ready to finish."},
            ])
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            skill = (root.parent / SKILL_OUTPUT).read_text(encoding="utf-8")
            self.assertIn("Start with:\n- `plan`: Planning is needed.\n- `finish`: Ready to finish.", skill)
            self.assertIn("Next: `deliver`\n", skill)

    def test_invalid_skill_sources(self):
        cases = [
            (FOREMAN, b" \n", "blank"),
            (FOREMAN, b"[missing](missing-foreman.md)\n", "missing-foreman.md"),
            ("stages/plan.md", b"[missing](missing-stage.md)\n", "missing-stage.md"),
        ]
        for file, body, word in cases:
            with self.subTest(file=file, body=body), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                if file == FOREMAN:
                    header = (root / file).read_bytes().split(b"---\n", 2)
                    body = b"---\n".join([*header[:2], b"\n" + body])
                replace(root, file, body)
                output = root.parent / "roles.json"
                output.write_bytes(b"keep")
                self.assert_invalid(root, file, word)
                self.assertEqual(output.read_bytes(), b"keep")

    def test_check_changed_or_missing_output(self):
        for exists in (True, False):
            with self.subTest(exists=exists), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                output = root.parent / "roles.json"
                if exists:
                    output.write_bytes(b"edited")
                    mtime = output.stat().st_mtime_ns
                result = self.run_factory("--factory", root, "--check")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("@@", result.stderr)
                self.assertIn('+  "generated":', result.stderr)
                self.assertIn(BUILD, result.stderr.splitlines()[-1])
                if exists:
                    self.assertIn("-edited\n", result.stderr)
                    self.assertEqual(output.read_bytes(), b"edited")
                    self.assertEqual(output.stat().st_mtime_ns, mtime)
                else:
                    self.assertFalse(output.exists())

    def test_review_stage_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            add_review_stage(root, body=b"Brief template: v2\r\n\r\nReview {{workspace}}.\r\n")
            (root / "stages/.DS_Store").touch()
            review_output = root.parent / REVIEW_OUTPUT
            self.assertFalse(review_output.parent.exists())
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f"roles.json: written\n{SKILL_OUTPUT}: written\n{REVIEW_OUTPUT}: written\n")
            skill = (root.parent / SKILL_OUTPUT).read_text(encoding="utf-8")
            self.assertIn("`review-change` writes the brief, from [references/review.md](references/review.md).", skill)
            self.assertNotIn("Review {{workspace}}.", skill)
            content = review_output.read_text(encoding="utf-8")
            self.assertNotIn("\r", content)
            self.assertEqual(review_output.stat().st_mode & 0o777, 0o644)
            first, _, body = content.partition("\n")
            self.assertTrue(first.startswith("<!-- ") and first.endswith(" -->"), first)
            self.assertIn("bin/build-factory", first)
            self.assertIn("factory/stages/review.md", first)
            self.assertIn("Never edit", first)
            self.assertEqual(body, "Brief template: v2\n\nReview {{workspace}}.\n")
            mtime = review_output.stat().st_mtime_ns
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f"roles.json: ok\n{SKILL_OUTPUT}: ok\n{REVIEW_OUTPUT}: ok\n")
            self.assertEqual(review_output.stat().st_mtime_ns, mtime)

    def test_shared_stage_file_and_source_name_in_comment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            add_review_stage(root, body=b"Shared review prompt.\n", stage_file="stages/audit.md")
            change(root, FACTORY, (*FINISH, "prompt"), {"file": "stages/audit.md"})
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            first, _, body = (root.parent / REVIEW_OUTPUT).read_text(encoding="utf-8").partition("\n")
            self.assertIn("factory/stages/audit.md", first)
            self.assertEqual(body, "Shared review prompt.\n")

    def test_check_review_output_stale_or_missing(self):
        for exists in (True, False):
            with self.subTest(exists=exists), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                add_review_stage(root)
                init = self.run_factory("--factory", root)
                self.assertEqual(init.returncode, 0, init.stderr)
                review_output = root.parent / REVIEW_OUTPUT
                if exists:
                    review_output.write_bytes(b"edited\n")
                    mtime = review_output.stat().st_mtime_ns
                else:
                    shutil.rmtree(root.parent / "skills")
                result = self.run_factory("--factory", root, "--check")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(REVIEW_OUTPUT, result.stderr)
                self.assertIn("@@", result.stderr)
                self.assertIn(BUILD, result.stderr.splitlines()[-1])
                if exists:
                    self.assertIn("-edited\n", result.stderr)
                    self.assertEqual(review_output.read_bytes(), b"edited\n")
                    self.assertEqual(review_output.stat().st_mtime_ns, mtime)
                else:
                    self.assertFalse((root.parent / "skills").exists())

    def test_all_outputs_checked_before_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            add_review_stage(root)
            roles_output = root.parent / "roles.json"
            roles_output.write_bytes(b"keep")
            review_output = root.parent / REVIEW_OUTPUT
            review_output.mkdir(parents=True)
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertIn(REVIEW_OUTPUT, result.stderr)
            self.assertEqual(roles_output.read_bytes(), b"keep")

    def test_output_folder_must_not_be_a_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            add_review_stage(root)
            other = Path(temp) / "other"
            other.mkdir()
            (other / "review.md").write_bytes(b"keep")
            review_output = root.parent / REVIEW_OUTPUT
            review_output.parent.parent.mkdir(parents=True)
            review_output.parent.symlink_to(other)
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("symlink", result.stderr)
            self.assertEqual((other / "review.md").read_bytes(), b"keep")
            self.assertFalse((root.parent / "roles.json").exists())

    def test_factory_without_review_file_prompt_omits_review_output(self):
        cases = [
            ("no review stage", lambda root: (
                change(root, FACTORY, (*FINISH, "prompt"), {"file": "stages/finish.md"}),
                (root / "stages").mkdir(exist_ok=True),
                (root / "stages/finish.md").write_text("Finish the work.\n", encoding="utf-8"),
            )),
            ("inline review stage", lambda root: add_review_stage(
                root, prompt="Review inline.", body=None, stage_file=None,
            )),
        ]
        for label, setup in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                setup(root)
                result = self.run_factory("--factory", root)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, f"roles.json: written\n{SKILL_OUTPUT}: written\n")
                self.assertFalse((root.parent / REVIEW_OUTPUT).exists())
                self.assertTrue((root.parent / SKILL_OUTPUT).is_file())

    def test_write_preserves_permissions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            output = root.parent / "roles.json"
            output.write_bytes(b"edited")
            output.chmod(0o640)
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f"roles.json: written\n{SKILL_OUTPUT}: written\n")
            self.assertEqual(output.stat().st_mode & 0o777, 0o640)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["generated"], GENERATED)

    def test_invalid_output_path(self):
        for kind in ("directory", "symlink", "dangling symlink"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                output = root.parent / "roles.json"
                target = root.parent / "target"
                if kind == "directory":
                    output.mkdir()
                else:
                    if kind == "symlink":
                        target.write_bytes(b"keep")
                    output.symlink_to(target)
                for args in ((), ("--check",)):
                    result = self.run_factory("--factory", root, *args)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertIn("roles.json", result.stderr)
                    if kind == "directory":
                        self.assertTrue(output.is_dir())
                    else:
                        self.assertTrue(output.is_symlink())
                        if kind == "symlink":
                            self.assertEqual(target.read_bytes(), b"keep")
                        else:
                            self.assertFalse(target.exists())

    def test_model_and_harness_names_may_start_with_x(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            change(root, FACTORY, (EXT, "limits", "effortCaps", "x-ai/model"), "low")
            change(root, FACTORY, (EXT, "providers", "x-quota"), {"noSource": True})
            change(root, FACTORY, (EXT, "harnesses", "x-cli"), {"family": "x", "quota": "x-quota"})
            result = self.run_factory("--factory", root)
            self.assertEqual(result.returncode, 0, result.stderr)
            table = json.loads((root.parent / "roles.json").read_text(encoding="utf-8"))
        self.assertEqual(table["routes"]["x"], "x-cli")
        self.assertEqual(table["providers"]["x-quota"], {"noSource": True})

    def test_no_foreman(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            change(root, FOREMAN, ("workerRole",), "custom")
            stderr = self.assert_invalid(root, "workers", "exactly one workerRole: foreman")
            command = self.run_command("--factory", root)
            self.assertEqual((command.returncode, command.stdout, command.stderr), (1, "", stderr))

    def assert_invalid(self, root, file, word):
        result = self.run_factory("--factory", root)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)
        self.assertTrue(any(file in line and word in line for line in result.stderr.splitlines()), result.stderr)
        return result.stderr

    def test_invalid_values(self):
        cases = [
            (FACTORY, ("schemaVersion",), "0.1.0", "schemaVersion"),
            (FACTORY, ("workerDefaults",), [], "workerDefaults"),
            (FACTORY, ("unknown",), True, "unknown"),
            (FACTORY, ("workerDefaults", "runner"), "sandbox", "not supported yet"),
            (FACTORY, ("x-foreign",), {}, "x-foreign"),
            (FACTORY, ("repositories", 0, EXT), {}, EXT),
            (FACTORY, (EXT,), DELETE, EXT),
            (FACTORY, (EXT, "harnesses"), DELETE, "harnesses"),
            (FACTORY, (EXT, "limits"), DELETE, "limits"),
            (FACTORY, (EXT, "limits", "unknown"), 1, "unknown"),
            (FACTORY, (EXT, "limits", "maxWorkers"), DELETE, "maxWorkers"),
            (FACTORY, (EXT, "limits", "maxWorkers"), True, "maxWorkers"),
            (FACTORY, (EXT, "limits", "maxWorkers"), 0, "maxWorkers"),
            (FACTORY, (EXT, "limits", "maxWorkers"), 1.0, "maxWorkers"),
            (FACTORY, (EXT, "limits", "quotaFloor"), False, "quotaFloor"),
            (FACTORY, (EXT, "limits", "quotaFloor"), 101, "quotaFloor"),
            (FACTORY, (EXT, "limits", "excludeFamilies"), ["grok", "grok"], "excludeFamilies"),
            (FACTORY, (EXT, "limits", "excludeFamilies"), [""], "excludeFamilies"),
            (FACTORY, (EXT, "limits", "excludeFamilies"), [" "], "excludeFamilies"),
            (FACTORY, (EXT, "limits", "excludeFamilies"), ["alpha"], "alpha"),
            (FACTORY, (EXT, "limits", "effortCaps", "model"), "extreme", "effortCaps"),
            (FACTORY, (EXT, "harnesses", "a", "quota"), DELETE, "quota"),
            (FACTORY, (EXT, "harnesses", "a", "scope"), "scope-a", "scope"),
            (FACTORY, (EXT, "harnesses", "a", "quota"), "quota-unknown", "quota-unknown"),
            (FACTORY, (EXT, "quotaSources"), DELETE, "quotaSources"),
            (FACTORY, (EXT, "providers"), DELETE, "providers"),
            (FACTORY, (EXT, "providers", "quota-extra-unknown"), {"limits": [{"names": ["w"], "hours": 5}]}, "quota-extra-unknown"),
            (FACTORY, (EXT, "providers", "quota-c", "t3"), "t3-missing", "t3-missing"),
            (FACTORY, (EXT, "providers", "quota-d"), {"noSource": True, "t3": "t3-c"}, "quota-d"),
            (FACTORY, (EXT, "providers", "quota-d"), {"noSource": True, "limits": [{"names": ["w"], "hours": 5}]}, "quota-d"),
            (FACTORY, (EXT, "providers", "quota-d"), {"noSource": True, "signIn": "d login"}, "quota-d"),
            (FACTORY, (EXT, "providers", "quota-a", "signIn"), "", "signIn"),
            (FACTORY, (EXT, "providers", "quota-a", "signIn"), "   ", "signIn"),
            (FACTORY, (EXT, "providers", "quota-a", "signIn"), 123, "signIn"),
            (FACTORY, (EXT, "providers", "quota-a", "signIn"), True, "signIn"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [{"models": ["vendor"]}], "names"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [{"names": [], "hours": 5}], "names"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [{"names": [""], "hours": 5}], "names"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [{"names": ["w"], "models": ["a"], "exceptModels": ["b"]}], "limits"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [{"names": ["w"], "hours": 0}], "hours"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [{"names": ["w"], "hours": -5}], "hours"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [{"names": ["w"], "hours": True}], "hours"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [{"names": ["w"]}], "limits"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [{"names": ["dup_a", "dup_a"], "hours": 5}], "dup_a"),
            (FACTORY, (EXT, "providers", "quota-a", "limits"), [
                {"names": ["dup_b"], "hours": 5},
                {"names": ["dup_b"], "models": ["vendor"]},
            ], "dup_b"),
            (FACTORY, (EXT, "harnesses", "b", "family"), "alpha", "family 'alpha' has two harnesses: 'a' and 'b'"),
            (FACTORY, ("codeForges",), ["github", "gitlab"], "codeForge"),
            (FACTORY, ("repositories", 0, "codeForge"), "gitlab", "gitlab"),
            (FACTORY, ("repositories",), [
                {"owner": "example", "name": "project"},
                {"owner": "example", "name": "project", "codeForge": "github"},
            ], "duplicate"),
            (WORKER, ("workerRole",), "pilot", "workerRole"),
            (WORKER, ("workerRole",), "foreman", "foreman"),
            (WORKER, ("runner",), "sandbox", "runner: not supported yet"),
            (WORKER, ("harness", "auth"), {}, "not supported yet"),
            (WORKER, ("harness", "x-foreign"), {}, "x-foreign"),
            (WORKER, ("harness", "type"), DELETE, "type"),
            (WORKER, ("harness", "model"), "", "model"),
            (WORKER, ("harness", "type"), "missing", "missing"),
            (WORKER, ("harness", "reasoningLevel"), 1, "reasoningLevel"),
            (WORKER, ("harness", "reasoningLevel"), "medium", "cap"),
            (WORKER, (EXT, "unknown"), True, "unknown"),
            (WORKER, (EXT, "startedBy"), "owner", "startedBy"),
            (WORKER, (EXT, "alternatives", 0, "model"), DELETE, "model"),
            (WORKER, (EXT, "alternatives", 0, "model"), " ", "model"),
            (WORKER, (EXT, "alternatives", 0), {"type": "b", "model": "model", "reasoningLevel": "high"}, "cap"),
            (WORKER, (EXT, "alternatives", 0, "type"), [], "type"),
            (WORKER, (EXT, "alternatives", 0, EXT, "testsFirst"), 1, "testsFirst"),
            (WORKER, (EXT, "alternatives", 0, EXT, "scope"), "scope-c", "scope"),
            (WORKER, (EXT, "alternatives", 0, EXT, "quota"), "quota-alt-unknown", "quota-alt-unknown"),
            (WORKER, (EXT, "alternatives", 0, EXT, "route"), "missing", "missing"),
            (WORKER, (EXT, "alternatives", 0, EXT, "family"), "beta", "family 'beta' has two harnesses: 'b' and 'a'"),
            (WORKER, (EXT, "alternatives", 0, EXT, "family"), "grok", "grok"),
            (FOREMAN, ("workerRole",), "custom", "startedBy"),
            (FOREMAN, (EXT, "startedBy"), DELETE, "startedBy"),
            (FOREMAN, (EXT, "startedBy"), "worker", "startedBy"),
        ]
        for file, keys, value, word in cases:
            with self.subTest(file=file, keys=keys, value=value), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                change(root, file, keys, value)
                expected_file = WORKER if keys == (EXT, "limits", "excludeFamilies") and value == ["alpha"] else file
                self.assert_invalid(root, expected_file, word)

    def test_invalid_blueprints(self):
        skill = (*BLUEPRINT, EXT, "skill")
        cases = [
            ((*BLUEPRINT, EXT), DELETE, EXT),
            ((*BLUEPRINT, EXT, "extra"), True, "extra"),
            (skill, DELETE, "skill"),
            ((*skill, "extra"), True, "extra"),
            ((*skill, "name"), DELETE, "name"),
            ((*skill, "name"), "Example", "name"),
            ((*skill, "name"), "example--skill", "name"),
            ((*skill, "name"), "example-", "name"),
            ((*skill, "description"), DELETE, "description"),
            ((*skill, "description"), " ", "description"),
            ((*skill, "description"), "one\ntwo", "description"),
            ((*skill, "description"), "a" * 1025, "description"),
            ((*skill, "description"), "true", "plain"),
            ((*skill, "description"), "text # comment", "plain"),
            ((*skill, "description"), "text: mapping", "plain"),
            ((*PLAN, "gates", "approval", "prompt"), {"file": "stages/plan.md"}, "not supported yet"),
            (BLUEPRINT, DELETE, "blueprint"),
            ((*BLUEPRINT, "worker"), "example", "foreman"),
            ((*BLUEPRINT, "start", "to"), "missing", "start.to"),
            ((*BLUEPRINT, "start", "to"), "end", "start.to"),
            ((*BLUEPRINT, "start", "to"), [{"stage": "plan"}], "start.to"),
            ((*BLUEPRINT, "x-other"), {}, "blueprint.x-other"),
            ((*BLUEPRINT, "start", EXT), {}, "start.x-coding-rules"),
            ((*PLAN, "x-other"), {}, "plan.x-other"),
            ((*PLAN, "to", 0, EXT), {}, "plan.to[0].x-coding-rules"),
            ((*PLAN, "worker"), "missing", "plan.worker"),
            ((*PLAN, "to"), "missing", "plan.to: invalid transition target 'missing'"),
            ((*PLAN, "to"), "end", "finish"),
            ((*FINISH, "to"), "plan", "end"),
            ((*PLAN, EXT), DELETE, "rules"),
            ((*PLAN, EXT, "extra"), True, "extra"),
            ((*PLAN, EXT, "rules"), {"tier": [], "review": []}, "tests"),
            ((*RULES, "tier"), {}, "tier"),
            ((*RULES, "tier"), [TIER_RULE, TIER_RULE], "twice"),
            ((*RULES, "tier"), [{"tier": "tiny", "when": ""}], "non-empty when"),
            ((*RULES, "tier"), [{"tier": "implementer-routine", "when": "A change."}], "implementer-routine"),
            ((*RULES, "tier"), [{**TIER_RULE, "minConfidence": 0.9}], "minConfidence"),
            ((*RULES, "review"), [{"review": "required", "when": "Code.", "tier": "tiny"}], "tier"),
            ((*RULES, "tests"), ["required"], "rules.tests[0]"),
            ((*RULES, "review"), [{"review": "none", "when": "Docs.", "min_confidence": 0.8}], "min_confidence"),
            ((*RULES, "tests"), [{"tests": "other", "when": "Docs."}], "testRules"),
            ((*FINISH, EXT), {"rules": {"tier": [], "review": [], "tests": []}}, "found rules on 'plan', 'finish'"),
            ((*BLUEPRINT, "start", "to"), "finish", "rules"),
            (BLUEPRINT, {"extends": "shared/blueprint"}, "not supported yet"),
            (FINISH, {"extends": "shared/blueprint", "to": "end"}, "not supported yet"),
            (FINISH, {
                "worker": "example", "to": "end", "start": {"to": "sub"},
                "stages": {"sub": {"worker": "example", "prompt": "Nested.", "to": "end"}},
            }, "not supported yet"),
            ((*PLAN, "prompt"), {"file": "stages/plan.md", EXT: {}}, f"plan.prompt.{EXT}"),
            ((*PLAN, "prompt"), {"file": "stages/plan.md", "x-other": {}}, "plan.prompt.x-other"),
            *(((*PLAN, key), "Text", "not supported yet") for key in ("inputs", "displayName")),
            *(((*BLUEPRINT, key), {}, "not supported yet")
              for key in ("params", "staffing", "workers", "gateOverrides")),
            *(((*PLAN, key), {}, "not supported yet")
              for key in ("params", "staffing", "workers", "gateOverrides")),
        ]
        for keys, value, word in cases:
            with self.subTest(keys=keys, value=value), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                output = root.parent / "roles.json"
                output.write_bytes(b"keep")
                mtime = output.stat().st_mtime_ns
                change(root, FACTORY, keys, value)
                self.assert_invalid(root, FACTORY, word)
                self.assertEqual(output.read_bytes(), b"keep")
                self.assertEqual(output.stat().st_mtime_ns, mtime)

    def test_invalid_files(self):
        cases = [
            (FACTORY, b"", "mapping"),
            (FACTORY, b"[]", "mapping"),
            (FACTORY, b"{}\n---\n{}", "document"),
            (FACTORY, b"a: {key: 1, key: 2}", "duplicate"),
            (FACTORY, b"a: {<<: {key: 1}}", "merge"),
            (FACTORY, b"a: {1: value}", "string"),
            (FACTORY, b"\xff", "UTF-8"),
            (WORKER, b"workerRole: implement", "frontmatter"),
            (WORKER, b"---\nworkerRole: implement\n", "frontmatter"),
            (WORKER, b"---\n---", "harness"),
            (WORKER, b"---\nharness: {type: a, model: test}\n---\nBody", "not supported yet"),
        ]
        for file, content, word in cases:
            with self.subTest(file=file, content=content), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                replace(root, file, content)
                self.assert_invalid(root, file, word)

    def test_invalid_layout(self):
        cases = [
            (FACTORY, lambda path: path.unlink(), "missing"),
            (WORKER, lambda path: path.unlink(), "missing"),
            ("stages/unused.md", lambda path: (path.parent.mkdir(exist_ok=True), path.write_text("Unused.\n", encoding="utf-8")),
             "stages/unused.md"),
            ("stages/link.md", lambda path: (path.parent.mkdir(exist_ok=True), path.symlink_to("unused.md")), "symlink"),
            ("stages/sub", lambda path: path.mkdir(parents=True), "stages/sub"),
            ("workers/@alias", lambda path: path.mkdir(), "not supported yet"),
            ("workers/file", lambda path: path.touch(), "not supported yet"),
            ("workers/example/skills", lambda path: path.mkdir(), "not supported yet"),
            ("workers/example/link", lambda path: path.symlink_to("worker.md"), "symlink"),
        ]
        for file, mutate, word in cases:
            with self.subTest(file=file), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                mutate(root / file)
                self.assert_invalid(root, file, word)

    def test_invalid_stage_prompts(self):
        bad_paths = [
            "plan.md",
            "../stages/plan.md",
            "stages/../plan.md",
            "/stages/plan.md",
            "stages/sub/plan.md",
            "stages/plan.txt",
            "other/plan.md",
            "stages/a\0.md",
        ]
        for bad_path in bad_paths:
            with self.subTest(bad_path=bad_path), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                change(root, FACTORY, (*PLAN, "prompt"), {"file": bad_path})
                stderr = self.assert_invalid(root, FACTORY, "plan")
                self.assertNotIn("prompt: not supported yet", stderr)

        file_cases = [
            ("missing", lambda path: None, "stages/plan.md"),
            ("directory", lambda path: path.mkdir(parents=True), "stages/plan.md"),
            ("symlink", lambda path: (path.parent.mkdir(parents=True, exist_ok=True), path.symlink_to("target.md")), "symlink"),
            ("non-utf8", lambda path: (path.parent.mkdir(parents=True, exist_ok=True), path.write_bytes(b"\xff")), "UTF-8"),
            ("empty", lambda path: (path.parent.mkdir(parents=True, exist_ok=True), path.write_bytes(b"")), "stages/plan.md"),
            ("whitespace", lambda path: (path.parent.mkdir(parents=True, exist_ok=True), path.write_bytes(b" \t\n\r\n")),
             "stages/plan.md"),
        ]
        for label, setup, word in file_cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                change(root, FACTORY, (*PLAN, "prompt"), {"file": "stages/plan.md"})
                (root / "stages/plan.md").unlink()
                setup(root / "stages/plan.md")
                stderr = self.assert_invalid(root, "stages/plan.md", word)
                self.assertNotIn("prompt: not supported yet", stderr)

    def test_missing_directory_and_required_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            stderr = self.assert_invalid(root / "absent", ".", "missing")
            self.assertEqual(len(stderr.splitlines()), 1, stderr)
            make_factory(root)
            (root / WORKER).unlink()
            (root / WORKER).parent.rmdir()
            self.assert_invalid(root, "workers", "non-foreman")

    def test_reports_problems_in_multiple_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "factory"
            make_factory(root)
            replace(root, FACTORY, b"[]")
            replace(root, WORKER, b"[]")
            stderr = self.assert_invalid(root, FACTORY, "mapping")
            self.assertIn(f"{WORKER}:", stderr)

    def test_provider_sign_in_required_for_quota_axi_providers(self):
        cases = [
            ("harness_provider_missing_sign_in", FACTORY, lambda root: change(
                root, FACTORY, (EXT, "providers", "quota-a", "signIn"), DELETE,
            ), "quota-a"),
            ("harness_provider_entry_missing", FACTORY, lambda root: change(
                root, FACTORY, (EXT, "providers", "quota-b"), DELETE,
            ), "quota-b"),
            ("candidate_override_missing_sign_in", WORKER, lambda root: (
                change(root, FACTORY, (EXT, "quotaSources", "quota-axi"), ["quota-a", "quota-b", "quota-d"]),
                change(root, WORKER, (EXT, "alternatives", 0, EXT, "quota"), "quota-d"),
            ), "quota-d"),
        ]
        for label, expected_file, mutate, provider in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "factory"
                make_factory(root)
                mutate(root)
                stderr = self.assert_invalid(root, expected_file, provider)
                self.assertIn("signIn", stderr)

    def test_real_factory_provider_sign_in_commands(self):
        expected = {
            "claude": "claude auth login",
            "codex": "codex login",
            "cursor": "cursor-agent login",
            "agy": "agy login",
            "zai": "opencode auth login",
        }
        factory_data = yaml.safe_load((ROOT / "factory/factory.yaml").read_text(encoding="utf-8"))
        roles_data = json.loads((ROOT / "roles.json").read_text(encoding="utf-8"))
        for source_name, providers in (("factory.yaml", factory_data[EXT]["providers"]),
                                       ("roles.json", roles_data["providers"])):
            with self.subTest(source=source_name):
                for provider, cmd in expected.items():
                    self.assertIn(provider, providers, f"{provider} missing from {source_name}")
                    self.assertEqual(providers[provider].get("signIn"), cmd)

    def test_vendored_schema_files(self):
        directory = ROOT / "schemas/open-factory-spec"
        self.assertEqual({file.name for file in directory.iterdir()}, {
            "LICENSE", "README.md", "automation.schema.json", "benchmark-suite.schema.json",
            "benchmark-task.schema.json", "common.schema.json", "component-exports.schema.json",
            "factory.schema.json", "import.schema.json", "runner.schema.json", "scorer.schema.json",
            "settings.schema.json", "webhook.schema.json", "worker.schema.json",
        })
        self.assertIn("131a6e04ef01c287967a0470a55a9cf48b05b907",
                      (directory / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
