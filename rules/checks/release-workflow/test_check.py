"""Violation detection of the release-workflow check on parsed workflows and repository files."""

import contextlib
import copy
import importlib.util
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast

type Json = dict[str, object]


class Check(Protocol):
    def violations(self, document: Json) -> list[str]: ...

    def repository_violations(self, selected: str) -> list[str]: ...


def load_check() -> Check:
    spec = importlib.util.spec_from_file_location("release_workflow", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Check", cast("object", module))


SCRIPT = Path(__file__).resolve().parent / "check.py"
mod = load_check()

SHA = "0123456789abcdef0123456789abcdef01234567"
G = "christianpflugradt/repository-catalog"
WORKFLOW: Json = {
    "name": "Release",
    "on": {"workflow_dispatch": {"inputs": {"force": {"type": "boolean"}}}},
    "permissions": {"contents": "read"},
    "concurrency": {"group": "release-main", "cancel-in-progress": False},
    "jobs": {
        "plan": {
            "if": "github.ref == 'refs/heads/main'",
            "permissions": {"contents": "write"},
            "uses": f"{G}/.github/workflows/release-plan.yml@{SHA} # updates/workflows/release",
            "with": {"force": "${{ inputs.force }}"},
        },
        "release-readiness": {
            "needs": "plan",
            "permissions": {"contents": "read", "actions": "read"},
            "uses": f"{G}/.github/workflows/release-readiness.yml@{SHA}",
            "with": {"source-sha": "${{ needs.plan.outputs.source_sha }}"},
        },
        "release-candidate": {
            "needs": "plan",
            "runs-on": "ubuntu-24.04",
            "timeout-minutes": 20,
            "steps": [
                {"uses": f"{G}/actions/release/governance@{SHA}"},
                {"uses": f"{G}/actions/release/evidence@{SHA}", "with": {"operation": "record", "version": "1.0.0"}},
            ],
        },
        "publish": {
            "needs": ["plan", "release-readiness", "release-candidate"],
            "if": "needs.release-readiness.result == 'success' && needs.release-candidate.result == 'success'",
            "runs-on": "ubuntu-24.04",
            "timeout-minutes": 10,
            "permissions": {"contents": "write"},
            "steps": [
                {"uses": f"{G}/actions/release/evidence@{SHA}", "with": {"operation": "verify", "version": "1.0.0"}},
                {"uses": f"{G}/actions/release/publish-release@{SHA}", "with": {"version": "1.0.0"}},
            ],
        },
    },
}


def job(document: Json, name: str) -> Json:
    return cast("Json", cast("Json", document["jobs"])[name])


def permissions(document: Json, name: str) -> Json:
    return cast("Json", job(document, name)["permissions"])


def steps(document: Json, name: str) -> list[Json]:
    return cast("list[Json]", job(document, name)["steps"])


def changed(mutate: Callable[[Json], object]) -> list[str]:
    document = copy.deepcopy(WORKFLOW)
    _ = mutate(document)
    return mod.violations(document)


class ReleaseWorkflowTests(unittest.TestCase):
    def test_standard_workflow_passes(self) -> None:
        self.assertEqual(mod.violations(WORKFLOW), [])

    def test_file_publication_may_grant_the_id_token_to_record_the_release(self) -> None:
        self.assertEqual(changed(lambda d: permissions(d, "publish").update({"id-token": "write"})), [])
        self.assertTrue(changed(lambda d: permissions(d, "publish").update({"packages": "write"})))
        self.assertTrue(changed(lambda d: permissions(d, "publish").update({"id-token": "write", "attestations": "write"})))

    def test_image_publication_passes_with_the_attestation_permissions(self) -> None:
        def images(d: Json) -> None:
            job(d, "publish")["permissions"] = {"contents": "write", "packages": "write", "id-token": "write", "attestations": "write"}
            steps(d, "publish")[1]["uses"] = f"{G}/actions/release/publish-image@{SHA}"
            steps(d, "release-candidate").insert(1, {"uses": f"{G}/actions/release/check-image@{SHA}"})

        self.assertEqual(changed(images), [])
        self.assertTrue(changed(lambda d: (images(d), permissions(d, "publish").pop("attestations"))))
        self.assertTrue(changed(lambda d: permissions(d, "publish").update(packages="write")))

    def test_publish_with_images_needs_the_image_permissions_and_checked_candidates(self) -> None:
        def publish(d: Json, images: str) -> None:
            steps(d, "publish")[1] = {"uses": f"{G}/actions/release/publish@{SHA}", "with": {"images": images, "assets": "dist/assets/*"}}

        def images(d: Json) -> None:
            publish(d, "true")
            job(d, "publish")["permissions"] = {"contents": "write", "packages": "write", "id-token": "write", "attestations": "write"}
            steps(d, "release-candidate").insert(1, {"uses": f"{G}/actions/release/check-image@{SHA}"})

        self.assertEqual(changed(lambda d: publish(d, "false")), [])
        self.assertEqual(changed(images), [])
        self.assertTrue(changed(lambda d: publish(d, "true")))
        self.assertTrue(changed(lambda d: (images(d), permissions(d, "publish").pop("attestations"))))
        self.assertTrue(changed(lambda d: (publish(d, "false"), permissions(d, "publish").update(packages="write"))))

    def test_matrix_candidate_and_schedule_pass(self) -> None:
        def matrix(d: Json) -> None:
            cast("Json", d["on"])["schedule"] = [{"cron": "23 3 * * 1"}]
            job(d, "release-candidate")["strategy"] = {"matrix": {"java": ["17", "21"]}}

        self.assertEqual(changed(matrix), [])

    def test_triggers_and_concurrency(self) -> None:
        self.assertTrue(changed(lambda d: cast("Json", d["on"]).pop("workflow_dispatch")))
        self.assertTrue(changed(lambda d: cast("Json", d["on"]).update(push={"branches": ["main"]})))
        self.assertTrue(changed(lambda d: cast("Json", d["concurrency"]).update(**{"cancel-in-progress": True})))
        self.assertTrue(changed(lambda d: cast("Json", d["concurrency"]).update(group="release")))
        self.assertTrue(changed(lambda d: d.update(name="Publish")))

    def test_further_candidate_jobs_are_allowed_when_publish_needs_them(self) -> None:
        def further(d: Json) -> None:
            cast("Json", d["jobs"])["release-candidate-arm"] = copy.deepcopy(job(d, "release-candidate"))
            cast("list[str]", job(d, "publish")["needs"]).append("release-candidate-arm")
            job(d, "publish")["if"] = f"{job(d, 'publish')['if']} && needs.release-candidate-arm.result == 'success'"

        self.assertEqual(changed(further), [])
        self.assertTrue(changed(lambda d: (further(d), job(d, "publish").update(needs=["plan", "release-readiness", "release-candidate"]))))
        self.assertTrue(
            changed(
                lambda d: (
                    further(d),
                    job(d, "publish").update(**{"if": str(job(d, "publish")["if"]).split(" && needs.release-candidate-arm")[0]}),
                )
            )
        )
        self.assertTrue(changed(lambda d: (further(d), steps(d, "release-candidate-arm").pop(0))))

    def test_only_publish_may_write_apart_from_plan(self) -> None:
        self.assertTrue(changed(lambda d: job(d, "release-candidate").update(permissions={"contents": "write"})))
        self.assertTrue(changed(lambda d: job(d, "release-candidate").update(permissions={"packages": "write"})))
        self.assertEqual(changed(lambda d: job(d, "release-candidate").update(permissions={"contents": "read"})), [])

    def test_candidate_may_hold_the_id_token_to_report_its_run(self) -> None:
        self.assertEqual(changed(lambda d: job(d, "release-candidate").update(permissions={"contents": "read", "id-token": "write"})), [])
        self.assertTrue(changed(lambda d: job(d, "release-candidate").update(permissions={"id-token": "write", "contents": "write"})))
        self.assertTrue(changed(lambda d: job(d, "release-candidate").update(permissions={"id-token": "write", "attestations": "write"})))

    def test_jobs_outside_the_standard_names_are_rejected(self) -> None:
        self.assertTrue(changed(lambda d: cast("Json", d["jobs"]).pop("release-candidate")))
        self.assertTrue(changed(lambda d: cast("Json", d["jobs"]).update(**{"release-smoke": {"runs-on": "x", "timeout-minutes": 1}})))

    def test_plan_and_readiness_use_the_pinned_shared_workflows(self) -> None:
        self.assertTrue(changed(lambda d: job(d, "plan").update(uses=f"{G}/.github/workflows/release-plan.yml@main")))
        self.assertTrue(changed(lambda d: job(d, "plan").pop("uses")))
        self.assertTrue(
            changed(lambda d: job(d, "release-readiness").update(uses=f"other/repo/.github/workflows/release-readiness.yml@{SHA}"))
        )
        self.assertTrue(changed(lambda d: job(d, "plan").update(permissions={"contents": "read"})))
        self.assertTrue(changed(lambda d: job(d, "plan").update(**{"if": "always()"})))
        self.assertTrue(changed(lambda d: cast("Json", job(d, "release-readiness")["with"]).update(**{"source-sha": "abc"})))

    def test_readiness_and_candidate_run_in_parallel(self) -> None:
        self.assertTrue(changed(lambda d: job(d, "release-candidate").update(needs=["plan", "release-readiness"])))
        self.assertTrue(changed(lambda d: job(d, "release-readiness").update(needs=["plan", "release-candidate"])))

    def test_candidate_runs_governance_before_recording_evidence(self) -> None:
        self.assertTrue(changed(lambda d: steps(d, "release-candidate").pop(0)))
        self.assertTrue(changed(lambda d: steps(d, "release-candidate").reverse()))
        self.assertTrue(changed(lambda d: cast("Json", steps(d, "release-candidate")[1]["with"]).update(operation="verify")))

    def test_publish_needs_everything_verifies_and_publishes_once(self) -> None:
        self.assertTrue(changed(lambda d: job(d, "publish").update(needs=["plan", "release-candidate"])))
        self.assertTrue(changed(lambda d: job(d, "publish").update(**{"if": "needs.release-candidate.result == 'success'"})))
        self.assertTrue(changed(lambda d: steps(d, "publish").pop(0)))
        self.assertTrue(changed(lambda d: steps(d, "publish").reverse()))
        self.assertTrue(changed(lambda d: steps(d, "publish").pop()))
        self.assertTrue(changed(lambda d: steps(d, "publish").append(copy.deepcopy(steps(d, "publish")[1]))))
        self.assertTrue(changed(lambda d: job(d, "publish").update(permissions={"contents": "write", "actions": "write"})))
        self.assertTrue(changed(lambda d: job(d, "publish").update(permissions={"contents": "read"})))

    def test_an_image_repository_checks_its_archives_in_every_candidate_job(self) -> None:
        def images(d: Json) -> None:
            job(d, "publish")["permissions"] = {"contents": "write", "packages": "write", "id-token": "write", "attestations": "write"}
            steps(d, "publish")[1]["uses"] = f"{G}/actions/release/publish-image@{SHA}"

        def checked(d: Json) -> None:
            images(d)
            steps(d, "release-candidate").insert(1, {"uses": f"{G}/actions/release/check-image@{SHA}"})

        self.assertTrue(changed(images))
        self.assertEqual(changed(checked), [])
        self.assertTrue(changed(lambda d: (checked(d), steps(d, "release-candidate").reverse())))

    def test_a_renamed_or_removed_release_action_is_reported(self) -> None:
        def stale(d: Json) -> None:
            steps(d, "release-candidate").insert(1, {"uses": f"{G}/actions/release/export-image@{SHA}"})

        self.assertTrue(any("export-image" in message for message in changed(stale)))

    def test_no_own_semantic_release_and_pins(self) -> None:
        self.assertTrue(changed(lambda d: steps(d, "publish").append({"run": "npx semantic-release"})))
        self.assertTrue(changed(lambda d: steps(d, "publish")[1].update(uses=f"{G}/actions/release/publish-release@main")))

    def test_common_permissions_and_timeouts(self) -> None:
        self.assertTrue(changed(lambda d: d.update(permissions={"contents": "write"})))
        self.assertTrue(changed(lambda d: job(d, "publish").pop("timeout-minutes")))

    def test_repository_files(self) -> None:
        valid = '{"root": "dist", "targets": {"linux": ["app.tar.gz"]}}'
        for files, expected in (
            ({".github/release-artifacts.json": valid}, 0),
            ({}, 1),
            ({".github/release-artifacts.json": "[]"}, 1),
            ({".github/release-artifacts.json": '{"root": "dist", "targets": {}}'}, 1),
            ({".github/release-artifacts.json": valid, "release.config.mjs": ""}, 1),
            ({".github/release-artifacts.json": valid, ".releaserc.json": "{}"}, 1),
            ({".github/release-artifacts.json": valid, "package.json": '{"release": {}}'}, 1),
            ({".github/release-artifacts.json": valid, "package.json": '{"name": "x"}'}, 0),
        ):
            with self.subTest(files=sorted(files)), tempfile.TemporaryDirectory() as temporary:
                with contextlib.chdir(temporary):
                    for name, content in files.items():
                        path = Path(name)
                        path.parent.mkdir(parents=True, exist_ok=True)
                        _ = path.write_text(content, encoding="utf-8")
                    _ = subprocess.run(["git", "init", "-q", "."], check=True)
                    found = mod.repository_violations("worktree")
                self.assertEqual(1 if found else 0, expected, found)


if __name__ == "__main__":
    _ = unittest.main()
