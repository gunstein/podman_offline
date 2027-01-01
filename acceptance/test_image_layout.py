"""Local checks of the --image-layout experiment, without lab hosts or an engine."""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import image_layout
import image_layout_dev as dev

ROOT = Path(__file__).resolve().parents[1]
API, MIGRATE = dev.TEAM + "api:1", dev.TEAM + "migrate:1"
ID = {API: "a" * 64, MIGRATE: "b" * 64}


def docker_archive(path, images, system="linux", architecture="amd64"):
    """A Docker archive with these {name: ID} and no layers."""
    files: dict = {
        f"{i}.json": {"os": system, "architecture": architecture}
        for i in images.values()
    }
    files["manifest.json"] = [
        {"Config": f"{identity}.json", "RepoTags": [name] if name else [], "Layers": []}
        for name, identity in images.items()
    ]
    with tarfile.open(path, "w") as archive:
        for name, value in files.items():
            data = json.dumps(value).encode()
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))


def oci_layout(directory, images):
    blobs = directory / "blobs/sha256"
    blobs.mkdir(parents=True)
    entries = []
    for number, (name, identity) in enumerate(images.items()):
        (blobs / identity).write_text(
            json.dumps({"os": "linux", "architecture": "amd64"})
        )
        manifest = {
            "config": {"digest": "sha256:" + identity},
            "layers": [{"digest": "sha256:base"}, {"digest": f"sha256:own{number}"}],
        }
        (blobs / f"m{number}").write_text(json.dumps(manifest))
        entries.append({
            "digest": f"sha256:m{number}",
            "mediaType": dev.OCI_MANIFEST,
            "annotations": {"org.opencontainers.image.ref.name": name},
        })  # fmt: skip
    (directory / "index.json").write_text(json.dumps({"manifests": entries}))


# Keeps each image's ID in a file under $STORE. An archive is "name ID" and padding; a
# shorter one is damaged. Beside a damaged archive, WRONG_ID replaces the first image's ID.
PODMAN = r"""#!/bin/bash
file() { echo "$STORE/${1//\//_}"; }
case "$1 $2" in
    "load -q") archive=$4
        (( $(stat -c %s "$archive") >= 2097152 )) || { echo "unexpected EOF"; exit 125; }
        read -r name identity <"$archive"
        other=$(dirname "$archive")/2.tar
        (( $(stat -c %s "$other") >= 2097152 )) || identity=${WRONG_ID:-$identity}
        echo "$identity" >"$(file "$name")" ;;
    "tag "*) cp "$(file "$2")" "$(file "$3")" ;;
    "image exists") [[ -e $(file "$3") ]] ;;
    "image inspect") cat "$(file "$5")" ;;
    "images -q") cat "$STORE"/* 2>/dev/null | sort -u ;;
    "rmi --all") rm -f "$STORE"/* ;;
    *) echo "unexpected: $*"; exit 2 ;;
esac
"""


class ContentTests(unittest.TestCase):
    """What a job accepts as the images of its RPM."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_every_layout_is_read_as_the_same_images(self):
        one, several, oci = (
            self.directory / name for name in ("one", "several", "oci")
        )
        for path in (one, several, oci):
            path.mkdir()
        docker_archive(one / "images.tar", ID)
        for number, (name, identity) in enumerate(ID.items(), 1):
            docker_archive(several / f"{number}.tar", {name: identity})
        oci_layout(oci, ID)
        files = {"one": "images.tar", "several": "2.tar", "oci": "blobs/sha256/own1"}
        for path in (one, several, oci):
            with self.subTest(layout=path.name):
                found = dev.check_images(path, list(ID))
                self.assertEqual({n: image["id"] for n, image in found.items()}, ID)
                # What the last image alone needs: not the base that the first has too.
                self.assertEqual(found[MIGRATE]["file"], files[path.name])

    def test_wrong_content_is_refused(self):
        cases = (
            ("missing", {API: "a" * 64}, {}, "expected"),
            ("unexpected", dict(ID, other="c" * 64), {}, "expected"),
            ("without a name", {API: "a" * 64, "": "b" * 64}, {}, "without a name"),
            ("architecture", ID, {"architecture": "arm64"}, "is for linux/arm64, not"),
            (
                "system",
                ID,
                {"system": "windows"},
                "is for windows/amd64, not linux/amd64",
            ),
        )
        for title, images, platform, reason in cases:
            with self.subTest(title):
                path = self.directory / title
                path.mkdir()
                docker_archive(path / "images.tar", images, **platform)
                with self.assertRaisesRegex(dev.LayoutError, reason):
                    dev.check_images(path, list(ID))


class DevTests(unittest.TestCase):
    def test_the_builder_has_no_rights_engine_or_writable_root(self):
        arguments = dev.builder(Path("/work"), "true")
        for option in ("--cap-drop=all", "--security-opt=no-new-privileges", "--read-only",
                       "--userns=keep-id"):  # fmt: skip
            self.assertIn(option, arguments)
        self.assertNotIn("--privileged", arguments)
        self.assertEqual(arguments[arguments.index("--network") + 1], dev.NETWORK)
        mounts = [arguments[i + 1] for i, a in enumerate(arguments) if a == "-v"]
        self.assertEqual(
            [m.split(":")[0] for m in mounts if ":ro" not in m], ["/work/out"]
        )
        self.assertFalse(any(".sock" in m or "containers" in m for m in mounts))

    def test_the_rpms_are_compressed_as_the_products(self):
        payload = "%global _binary_payload w3.zstdio\n"
        self.assertIn(payload, (ROOT / "rpms.py").read_text())
        self.assertIn(payload, dev.SPEC)

    def test_an_oci_layout_keeps_the_registrys_image(self):
        with mock.patch.object(dev, "command") as command:
            dev.transfer("oci", [API], Path("/out/images"))
        self.assertIn("--preserve-digests", command.call_args.args)

    def test_only_successful_downloads_count(self):
        line = '10.89.0.2 - - [01/Jan/2027:13:32:39 +0000] "{} /v2/docker-prod/team/api/{} HTTP/1.1" {} 20 "" "skopeo"\n'
        log = (
            line.format("GET", "manifests/1", 200)
            + line.format("GET", "blobs/sha256:00", 401)
            + line.format("HEAD", "blobs/sha256:00", 200)
        )
        self.assertEqual(dev.served(log), {("docker-prod/team/api", "manifests")})

    def test_growth_is_beside_todays_layout(self):
        results = [
            {"component": component, "layout": layout, "rpm_mib": size}
            for component, sizes in (("app1", (100, 150, 110)), (dev.SYNTHETIC, (100, 300, 110)))
            for layout, size in zip(dev.LAYOUTS, sizes)
        ]  # fmt: skip
        found = dev.growth(results)
        self.assertEqual(
            found["app1"]["skopeo"],
            {"rpm_mib": 150, "more_mib": 50, "more_percent": 50},
        )
        self.assertEqual(found["all demo components"]["oci"]["more_percent"], 10)
        self.assertEqual(found["whole delivery"]["skopeo"]["more_mib"], 250)

    def test_a_lost_health_check_or_a_converted_manifest_fails(self):
        api, web = (dev.registry_name(f"localhost/{n}:1.2.3") for n in ("api", "web"))
        health = {api: ["CMD-SHELL", dev.HEALTHCHECK]}
        kept = {api: dev.DOCKER_MANIFEST, web: dev.OCI_MANIFEST}

        def check(healthchecks, manifests):
            with contextlib.redirect_stdout(io.StringIO()):
                dev.check_synthetic([
                    {"layout": "podman", "healthchecks": health, "manifests": {}},
                    {"layout": "oci", "healthchecks": healthchecks, "manifests": manifests},
                ])  # fmt: skip

        check(health, kept)
        with self.assertRaisesRegex(dev.LayoutError, "oci: health checks"):
            check({}, kept)
        with self.assertRaisesRegex(dev.LayoutError, "manifests are"):
            check(health, dict(kept, **{api: dev.OCI_MANIFEST}))

    def failures(self, output, status=1, deliver=False):
        """Run the failure cases against a job that always answers this."""
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            (directory / "out/delivery").mkdir(parents=True)
            (directory / "private/login").mkdir(parents=True)
            token = {"auths": {dev.REGISTRY: {"auth": "dXNlcjpwYXNzd29yZC14"}}}
            (directory / "private/login/config.json").write_text(json.dumps(token))
            names = {dev.SYNTHETIC: [API, MIGRATE]}
            (directory / "components.json").write_text(json.dumps(names))

            def run(*_, **__):
                if deliver:
                    (directory / "out/delivery/partial.rpm").write_text("x")
                return subprocess.CompletedProcess([], status, stdout=output)

            with (
                mock.patch.object(dev.subprocess, "run", run),
                mock.patch.object(dev, "command"),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                dev.failures(directory)

    def test_a_failure_must_stop_for_its_reason_and_deliver_nothing(self):
        every = ("authentication required certificate manifest unknown dial tcp "
                 f"{dev.FOREIGN} is for linux/arm64, not {dev.PLATFORM}")  # fmt: skip
        self.failures(every)
        cases: tuple = (
            ({"output": every, "status": 0}, "exit 0"),
            ({"output": "another error"}, "not the reason"),
            ({"output": every, "deliver": True}, "the delivery changed"),
            ({"output": every + " password-x"}, "password leaked"),
        )
        for options, reason in cases:
            with self.subTest(reason), self.assertRaisesRegex(dev.LayoutError, reason):
                self.failures(**options)


class ProdTests(unittest.TestCase):
    def test_the_scripts_are_valid_bash(self):
        for layout in dev.LAYOUTS:
            for script in (image_layout.load_script(layout, ID),
                           image_layout.defects_script(layout, ID, "2.tar"),
                           image_layout.pod_script(layout, ID)):  # fmt: skip
                with self.subTest(layout=layout, script=script[-80:]):
                    result = subprocess.run(["bash", "-n"], input=script, text=True,
                                            capture_output=True, check=False)  # fmt: skip
                    self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_another_image_under_the_name_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            podman = Path(directory) / "podman"
            podman.write_text(
                '#!/bin/bash\n[[ $* == *api:1* ]] && echo "$API" || echo "$MIGRATE"\n'
            )
            podman.chmod(0o755)
            for api, status in ((ID[API], 0), ("c" * 64, 1)):
                environment = dict(os.environ, PATH=f"{directory}:{os.environ['PATH']}",
                                   API=api, MIGRATE=ID[MIGRATE])  # fmt: skip
                script = image_layout.functions("skopeo", ID) + "loaded\n"
                result = subprocess.run(["bash", "-se"], input=script, text=True, env=environment,
                                        capture_output=True, check=False)  # fmt: skip
                self.assertEqual(
                    result.returncode, status, result.stdout + result.stderr
                )

    def test_the_images_of_a_partial_load_are_checked_before_the_retry(self):
        for wrong, status, reason in (("", 0, "stopped after 1 images"),
                                      ("c" * 64, 1, f"{API} has ID {'c' * 64}")):  # fmt: skip
            with self.subTest(wrong=wrong), tempfile.TemporaryDirectory() as name:
                directory = Path(name)
                for part in ("bin", "store", "images"):
                    (directory / part).mkdir()
                podman = directory / "bin/podman"
                podman.write_text(PODMAN)
                podman.chmod(0o755)
                for number, (image, identity) in enumerate(ID.items(), 1):
                    content = f"{image} {identity}\n".ljust(2 << 20)
                    (directory / f"images/{number}.tar").write_text(content)
                    (directory / "store" / image.replace("/", "_")).write_text(identity)
                (directory / "images/images.txt").write_text("\n".join(ID) + "\n")
                with mock.patch.object(
                    image_layout, "installed", lambda _: f"{name}/images"
                ):
                    script = image_layout.defects_script("skopeo", ID, "2.tar")
                environment = dict(os.environ, PATH=f"{name}/bin:{os.environ['PATH']}",
                                   STORE=f"{name}/store", WRONG_ID=wrong)  # fmt: skip
                result = subprocess.run(["bash", "-se"], input=script, text=True, env=environment,
                                        capture_output=True, check=False)  # fmt: skip
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, status, output)
                self.assertIn(reason, output)

    def test_the_measurement_is_read_from_its_line(self):
        disk = {
            "places": ["/home"],
            "before": 9 << 20,
            "lowest": 2 << 20,
            "now": 4 << 20,
        }
        found = image_layout.measured(f"| x\nLOADED 1840 {json.dumps([disk])}\n")
        self.assertEqual(found["load_seconds"], 1.8)
        self.assertEqual(
            found["disks"],
            [{"places": ["/home"], "highest_use_mib": 7, "kept_mib": 5}],
        )


spec = importlib.util.spec_from_file_location(
    "layout_runner", ROOT / "acceptance/acceptance.py"
)
assert spec is not None and spec.loader is not None
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class LabRun(runner.Run):
    """The harness's own run, with its metadata, logs and report; only the VMs answer here."""

    def __init__(self, fail=None):
        super().__init__("layout-test", "unused")
        self.image_layout, self.fail, self.steps = True, fail, []
        config = {
            role + key: "lab"
            for role in ("DEV", "PROD")
            for key in ("_IP", "_SNAPSHOT")
        }
        # Readiness records the metadata and then refuses this dirty checkout.
        with (
            mock.patch.object(
                runner, "env_file", return_value=dict(config, SSH_USER="lab")
            ),
            mock.patch.object(runner, "validate"),
            mock.patch.object(runner.shutil, "which", return_value="/usr/bin/true"),
        ):
            try:
                self.readiness()
            except RuntimeError as error:
                assert "dirty" in str(error), error

    def step(self, name, action):
        self.steps.append(name)

        def failing():
            raise RuntimeError(name)

        super().step(name, failing if name == self.fail else action)

    def guest(self, *_args, **_options):
        return ""

    def command(self, args, script=None, timeout=3600, log_stdout=True):
        script = script or ""
        if str(args[-2]).startswith("lab@lab:"):
            Path(args[-1]).write_text("rpm")
        if "--porcelain" in args:
            return " M changed"
        if "image_layout_dev.py build" in script:
            return 'LAYOUTS {"growth": {}}\n'
        if "expected.json" in script:
            files = dict.fromkeys(dev.LAYOUTS, "last")
            return json.dumps({"images": ID, "last_files": files})
        return "LOADED 1 []\n" if "LOADED" in script else ""


class ScenarioTests(unittest.TestCase):
    def test_every_layout_is_loaded_and_everything_is_cleaned_up(self):
        for fail in (
            None,
            "04-publish",
            "05-install",
            "06-load-oci",
            "11-remove-copies",
        ):
            with (
                self.subTest(fail=fail),
                tempfile.TemporaryDirectory() as folder,
                mock.patch.object(runner, "RUNS", Path(folder)),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                run = LabRun(fail)
                if fail is None:
                    image_layout.execute(run, ["scp"])
                else:
                    with self.assertRaisesRegex(RuntimeError, fail):
                        image_layout.execute(run, ["scp"])
                self.assertEqual(run.report(), fail is None)
                self.assertEqual(run.steps[-2:], ["11-remove-copies", "11-dev-cleanup"])
                if fail != "11-remove-copies":
                    self.assertEqual(list(run.folder.glob("*.rpm")), [])
                if fail is None:
                    found = run.meta["image_layout_results"]
                    self.assertEqual(set(found["loads"]), set(dev.LAYOUTS))
                    self.assertIn(
                        '"load_seconds"', (run.folder / "REPORT.md").read_text()
                    )

    def test_the_flag_starts_this_scenario(self):
        arguments = ["acceptance.py", "--run", "x", "--image-layout", "run"]
        with (
            mock.patch.object(sys, "argv", arguments),
            mock.patch.object(runner, "Run") as run,
            mock.patch.object(runner.os, "umask"),
        ):
            runner.main()
        self.assertIs(run.return_value.image_layout, True)
        lab = mock.Mock(image_layout=True)
        for flag in ("renamed_product", "whoami", "rpm_manual", "install_probe"):
            setattr(lab, flag, False)
        with mock.patch.object(image_layout, "execute") as execute:
            runner.Run.execute(lab)
        execute.assert_called_once_with(lab, runner.SCP)


if __name__ == "__main__":
    unittest.main()
