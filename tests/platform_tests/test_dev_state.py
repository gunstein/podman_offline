"""Backlog 100: dev prepare compares live pods with the previous build/install.yaml.

A renamed product (generic component IDs, product name "shop") and recorded
Podman calls: `podman pod ps --format json` answers from self.pods. Every
refusal leaves the source tree, build/ included, byte for byte as it was and
runs only the read-only pod listing.
"""

import copy
import json
import os
import shutil
import subprocess
from unittest import mock

import yaml
from deployment import cli, common, deploy, dev_state, validation
from deployment import render as rendering

from helpers.deploy_fixture import POD_LISTING
from helpers.product_fixture import RENAMED, REPO, ProductFixture, pod
from helpers.retry_fixture import REAL_RUN

PODS = (
    "gateway-proxy",
    "login-service-server",
    "orders-postgres",
    "orders-web",
    "inventory-web",
    "manual-web",
)
MARKER = "private-marker-100"
RECOVERY = 'see README.md, "Recovering the dev state"'


class DevStateTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.product_name = "shop"
        self.product = copy.deepcopy(RENAMED)
        self.write_product(self.product)
        self.provide_credentials(self.product, common.BUILD / "dev")
        self.install = common.BUILD / "install.yaml"

    def running(self, *names, network="shop"):
        """Pods as `kube play --network <network>` leaves them."""
        self.pods.update({name: [network] for name in names})

    def tree(self):
        """Every path under the source checkout: type, mode and bytes or link target."""
        found = {}
        for path in sorted(self.source.rglob("*")):
            info = path.lstat()
            if path.is_symlink():
                content = os.readlink(str(path))
            elif path.is_file():
                content = path.read_bytes()
            else:
                content = None
            found[str(path.relative_to(self.source))] = (info.st_mode, content)
        return found

    def refused(self, message, calls=(POD_LISTING,)):
        """prepare exits 1 with exactly one ERROR line and changes nothing."""
        before = self.tree()
        self.process.reset_mock()
        self.stderr.seek(0)
        self.stderr.truncate()
        self.assertEqual(cli.main(["prepare"]), 1)
        shown = self.stderr.getvalue()
        self.assertEqual(shown.count("\n"), 1, shown)
        self.assertTrue(shown.startswith("ERROR: "), shown)
        self.assertIn(message, shown)
        self.assertNotIn(MARKER, shown)
        self.assertNotIn("Traceback", shown)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.commands(), list(calls))
        return shown

    def prepared(self):
        self.process.reset_mock()
        deploy.prepare()
        return [
            doc["metadata"]["name"]
            for doc in yaml.safe_load_all(self.install.read_text())
            if doc["kind"] == "Pod"
        ]

    # Ordinary starts stay exactly as they were.

    def test_first_start_repeat_change_and_clean_restart(self):
        self.assertEqual(sorted(self.prepared()), sorted(PODS))
        self.assertEqual(self.commands()[0], POD_LISTING)
        self.running(*PODS)
        # Unrelated pods: another network, or a name neither file uses.
        self.pods["other-app"] = ["other"]
        self.pods["shop-extra"] = ["shop"]
        self.pods["manual-web-2"] = []
        self.prepared()
        # An image and a config change keep the names.
        self.product["manual"]["manifests"] = [
            pod("manual-web", "registry.example.test/team/manual:3")
        ]
        self.write_component("manual", self.product["manual"])
        (self.source / "config").mkdir(exist_ok=True)
        (self.source / "config/dev.yaml").write_text("DB_USER: changed\n")
        self.prepared()
        self.assertEqual(self.stderr.getvalue(), "")
        # After a clean down nothing of the old state is live.
        self.pods = {}
        self.prepared()

    def test_a_stopped_pod_counts_like_a_running_one(self):
        """pod ps lists stopped pods too; their status is not read."""
        self.prepared()
        self.install.unlink()
        self.pods["orders-web"] = ["shop"]
        self.refused("is missing, but Podman still has pods orders-web (network shop)")

    # 100.1: a missing or unusable previous file.

    def test_missing_file_with_pods_on_the_network_is_refused(self):
        self.prepared()
        self.running(*PODS)
        self.install.unlink()
        shown = self.refused(
            f"{self.install} is missing, but Podman still has pods gateway-proxy "
            "(network shop), inventory-web (network shop)"
        )
        self.assertIn("Inspect them with podman pod ps and " + RECOVERY, shown)
        self.assertNotIn("pod rm", shown)
        # Any pod on the product network may be this checkout's.
        self.pods = {"someone-else": ["shop"]}
        self.refused(
            "is missing, but Podman still has pods someone-else (network shop)"
        )
        # A pod with a name the new file uses, on any network (D3).
        self.pods = {"orders-web": ["other"]}
        self.refused("is missing, but Podman still has pods orders-web (network other)")

    def test_missing_file_without_a_relevant_pod_is_regenerated(self):
        self.prepared()
        self.install.unlink()
        self.pods = {"other-app": ["other"], "manual-web-2": []}
        self.prepared()
        self.assertTrue(self.install.is_file())

    def test_unusable_files_are_never_shown_and_count_as_no_list(self):
        pods = [pod("manual-web", "localhost/x:1")]
        cases = {
            "empty": "",
            "not YAML": f"key: [{MARKER}\n",
            "not UTF-8": b"\xff" + MARKER.encode(),
            "no Pod": yaml.safe_dump({"kind": "Secret", "metadata": {"name": MARKER}}),
            "duplicate": yaml.safe_dump_all(pods + pods),
            "invalid name": yaml.safe_dump_all([pod(MARKER.upper(), "localhost/x:1")]),
            "name not text": yaml.safe_dump_all(
                [dict(pods[0], metadata={"name": [MARKER]})]
            ),
            "unknown kind": yaml.safe_dump({"kind": MARKER, "metadata": {}}),
            "a list": yaml.safe_dump([MARKER]),
        }
        for case, text in cases.items():
            with self.subTest(case=case):
                common.BUILD.mkdir(exist_ok=True)
                if isinstance(text, str):
                    text = text.encode()
                self.install.write_bytes(text)
                self.assertIsNone(dev_state.previous_pods(self.install))
                self.running("manual-web")
                self.refused(
                    f"{self.install} is not a usable prepared file, but Podman "
                    "still has pods manual-web (network shop)"
                )
                # Without a relevant pod the file is regenerated.
                self.pods = {}
                self.prepared()
                self.assertEqual(dev_state.previous_pods(self.install), set(PODS))

    def test_a_link_special_or_unreadable_file_is_refused_without_pods(self):
        self.prepared()
        target = self.root / "elsewhere.yaml"
        shutil.copy2(str(self.install), str(target))
        self.install.unlink()
        self.install.symlink_to(target)
        # Refused before Podman is asked: the file alone decides.
        self.refused(
            "is a link or not a regular file; prepare does not write through it",
            calls=(),
        )
        self.install.unlink()
        self.install.mkdir()
        self.refused("is a link or not a regular file", calls=())
        self.install.rmdir()
        os.mkfifo(str(self.install))
        self.refused("is a link or not a regular file", calls=())
        self.install.unlink()
        shutil.copy2(str(target), str(self.install))
        # The tests run as root on some hosts, where mode 000 does not stop a read.
        load = rendering.load_yaml_all

        def unreadable(path):
            if path == self.install:
                raise PermissionError(MARKER)
            return load(path)

        with mock.patch.object(rendering, "load_yaml_all", side_effect=unreadable):
            self.refused(f"Cannot read {self.install}; make it readable", calls=())

    # The snapshot itself: never a failed read taken as "no pods".

    def test_a_failed_or_malformed_listing_is_refused(self):
        self.prepared()
        answers = {
            "no podman": OSError(MARKER),
            "exit 125": (125, b"[]"),
            "empty": (0, b""),
            "not JSON": (0, MARKER.encode()),
            "not UTF-8": (0, b"\xff"),
            "an object": (0, b"{}"),
            "not objects": (0, b"[1]"),
            "no name": (0, b'[{"Networks": ["shop"]}]'),
            "empty name": (0, b'[{"Name": "", "Networks": []}]'),
            "name not text": (0, b'[{"Name": 1, "Networks": []}]'),
            "no networks": (0, b'[{"Name": "orders-web"}]'),
            "networks text": (0, b'[{"Name": "orders-web", "Networks": "shop"}]'),
            "network not text": (0, b'[{"Name": "orders-web", "Networks": [1]}]'),
            "duplicate": (
                0,
                b'[{"Name": "a", "Networks": []}, {"Name": "a", "Networks": []}]',
            ),
            # Names Podman never creates (its NameRegex): they could reach the
            # message, or let a collision or a network pass unnoticed.
            "network with a line break": (
                0,
                json.dumps(
                    [{"Name": "x", "Networks": ["shop\nERROR: " + MARKER]}]
                ).encode(),
            ),
            "empty network": (0, b'[{"Name": "x", "Networks": [""]}]'),
            "network with a space": (0, b'[{"Name": "x", "Networks": ["shop "]}]'),
            "name with a trailing space": (
                0,
                b'[{"Name": "orders-web ", "Networks": ["shop"]}]',
            ),
            "name with a control character": (
                0,
                b'[{"Name": "orders-web\\u0007", "Networks": ["shop"]}]',
            ),
            "name starting with a dot": (0, b'[{"Name": ".x", "Networks": []}]'),
        }
        for case, answer in answers.items():
            with self.subTest(case=case):

                def listing(arguments, answer=answer, **kwargs):
                    if list(map(str, arguments)) != POD_LISTING:
                        return self.host_command(arguments, **kwargs)
                    if isinstance(answer, Exception):
                        raise answer
                    return subprocess.CompletedProcess(
                        arguments, answer[0], answer[1], MARKER.encode()
                    )

                self.process.side_effect = listing
                self.refused(
                    "Cannot list Podman pods to compare them with build/install.yaml; "
                    "check that podman pod ps works as this user and run the command "
                    "again; nothing was changed"
                )

    def test_podman_listing_format(self):
        """Podman 5.x prints the infra container's networks; [] or null without infra."""
        listing = [
            {"Name": "a", "Networks": ["shop", "other"], "Status": "Running"},
            {"Name": "b", "Networks": [], "InfraId": ""},
            {"Name": "c", "Networks": None},
            # Podman allows _ and . where this project's names do not.
            {"Name": "Foreign_pod.1", "Networks": ["net_2.lab"]},
        ]
        self.process.side_effect = lambda arguments, **kwargs: (
            subprocess.CompletedProcess(arguments, 0, json.dumps(listing).encode(), b"")
        )
        self.assertEqual(
            dev_state.live_pods(),
            {
                "a": {"shop", "other"},
                "b": set(),
                "c": set(),
                "Foreign_pod.1": {"net_2.lab"},
            },
        )
        self.process.side_effect = lambda arguments, **kwargs: (
            subprocess.CompletedProcess(arguments, 0, b"[]\n", b"")
        )
        self.assertEqual(dev_state.live_pods(), {})

    # 100.2: changed or conflicting pods with a usable previous file.

    def test_a_removed_component_with_a_live_pod_is_refused(self):
        self.prepared()
        self.running(*PODS)
        self.write_catalog(["gateway", "login-service", "orders", "manual"])
        shown = self.refused(
            f"Pods inventory-web (network shop) from the previous {self.install} "
            "still exist but are no longer prepared"
        )
        self.assertIn(
            f"If {self.install} still describes your dev installation, stop it with "
            "./dev/dev.sh down and start again; otherwise " + RECOVERY,
            shown,
        )
        # Its pod already gone: no teardown is needed.
        del self.pods["inventory-web"]
        self.assertNotIn("inventory-web", self.prepared())

    def test_a_renamed_pod_is_refused_until_the_old_one_is_gone(self):
        self.prepared()
        self.running(*PODS)
        self.product["manual"]["manifests"] = [
            pod("manual-site", "registry.example.test/team/manual:2")
        ]
        self.write_component("manual", self.product["manual"])
        self.refused("Pods manual-web (network shop) from the previous")
        # Recovery: down with the previous file stops manual-web.
        del self.pods["manual-web"]
        self.assertIn("manual-site", self.prepared())

    def test_a_changed_product_network_is_refused(self):
        self.prepared()
        self.running(*PODS)
        self.product_name = "outlet"
        self.write_catalog(list(self.product))
        self.refused(
            "Pods gateway-proxy (network shop), inventory-web (network shop), "
            "login-service-server (network shop), manual-web (network shop), "
            "orders-postgres (network shop), orders-web (network shop) from the "
            f"previous {self.install} are not on network outlet alone; starting "
            "would replace them across networks"
        )

    def test_a_retained_name_must_be_on_the_product_network_alone(self):
        self.prepared()
        self.running(*PODS)
        for networks, shown in (
            (["shop", "other"], "orders-web (network other, shop)"),
            (["other"], "orders-web (network other)"),
            ([], "orders-web (network none)"),
        ):
            with self.subTest(networks=networks):
                self.pods["orders-web"] = networks
                self.refused(f"Pods {shown} from the previous")

    def test_a_live_name_the_previous_file_does_not_list_is_refused(self):
        """D3: --replace would remove it; this checkout cannot claim it."""
        self.prepared()
        self.running(*PODS)
        self.product["manual"]["manifests"].append(
            pod("manual-extra", "registry.example.test/team/manual:2")
        )
        self.write_component("manual", self.product["manual"])
        for network in ("shop", "other"):
            with self.subTest(network=network):
                self.pods["manual-extra"] = [network]
                shown = self.refused(
                    f"Pods manual-extra (network {network}) already exist but "
                    f"{self.install} does not list them; starting would replace "
                    "pods this checkout cannot claim"
                )
                self.assertIn("remove a leftover of this checkout deliberately", shown)
        del self.pods["manual-extra"]
        self.assertIn("manual-extra", self.prepared())

    def test_two_checkouts_of_one_product(self):
        """Another checkout's pods with other names on the shared network pass;
        identical names and files are indistinguishable from a repeat (gap 6)."""
        self.prepared()
        self.pods = {"orders-web": ["shop"], "inventory-web": ["shop"]}
        self.prepared()
        self.pods = {
            "orders-web": ["shop"],
            "inventory-web": ["shop"],
            "x-web": ["shop"],
        }
        self.prepared()

    # Order against the database guard and the file guard (93.1).

    def test_state_refusal_comes_before_the_database_refusal(self):
        self.prepared()
        self.running(*PODS)
        self.install.unlink()
        (common.BUILD / "dev/orders/credentials/database/password").unlink()
        self.volumes.add("orders-data")
        self.refused("is missing, but Podman still has pods")
        # Once the pods are gone, the database guard still stops prepare.
        self.pods = {}
        self.process.reset_mock()
        with self.assertRaisesRegex(common.DeployError, "existing volume orders-data"):
            deploy.prepare()
        self.assertEqual(
            self.commands(),
            [POD_LISTING, ["podman", "volume", "exists", "orders-data"]],
        )
        self.assertFalse(self.install.exists())

    def test_demo_provisioning_keeps_its_database_guard(self):
        """dev/demo-credentials.sh's preflight: no pod listing, the database guard."""
        self.prepared()
        self.running(*PODS)
        self.install.unlink()
        (common.BUILD / "dev/orders/credentials/database/password").unlink()
        self.volumes.add("orders-data")
        self.process.reset_mock()
        known, settings, env_overrides = deploy.dev_settings()
        with self.assertRaisesRegex(common.DeployError, "existing volume orders-data"):
            deploy.check_dev_components(known, settings, env_overrides)
        self.assertEqual(
            self.commands(), [["podman", "volume", "exists", "orders-data"]]
        )

    def test_a_component_file_gone_during_the_pod_listing_stops_before_writes(self):
        self.product["manual"]["defaults"] = {
            "VOLUME_FILES": {"manual-seed": [{"component_file": "reference.sql"}]}
        }
        self.product["manual"]["manifests"] = [
            pod(
                "manual-web", "registry.example.test/team/manual:2", ["pvc:manual-seed"]
            )
        ]
        self.product["manual"]["files"] = {"reference.sql": "reference\n"}
        self.write_component("manual", self.product["manual"])
        self.prepared()
        reference = self.source / "components/manual/files/reference.sql"
        before = self.tree()

        def removed_during_listing(arguments, **kwargs):
            if list(map(str, arguments)) == POD_LISTING:
                reference.unlink()
            return self.host_command(arguments, **kwargs)

        self.process.side_effect = removed_during_listing
        with self.assertRaisesRegex(common.DeployError, "reference.sql"):
            deploy.prepare()
        del before["components/manual/files/reference.sql"]
        self.assertEqual(self.tree(), before)

    def test_validate_runs_no_host_command(self):
        self.prepared()
        self.running(*PODS)
        self.install.unlink()
        self.process.reset_mock()
        validation.validate()
        self.process.assert_not_called()


class DevScriptTests(ProductFixture):
    """dev/dev.sh up and down with a recording podman on PATH (real processes)."""

    def setUp(self):
        super().setUp()
        self.product_name = "shop"
        product = copy.deepcopy(RENAMED)
        self.write_product(product)
        self.provide_credentials(product, common.BUILD / "dev")
        (self.source / "dev").mkdir()
        shutil.copy2(str(REPO / "dev/dev.sh"), str(self.source / "dev/dev.sh"))
        self.record = self.root / "podman-calls"
        self.bin = self.root / "podman-bin"
        self.bin.mkdir()
        podman = self.bin / "podman"
        podman.write_text(
            "#!/usr/bin/env bash\n"
            'echo "$*" >> "$PODMAN_RECORD"\n'
            'case "$1 $2" in\n'
            '  "pod ps") printf "%s\\n" "$PODMAN_PODS";;\n'
            '  "volume exists") exit 1;;\n'
            "esac\n"
        )
        podman.chmod(0o755)

    def dev(self, *args, pods="[]"):
        return REAL_RUN(
            ["bash", str(self.source / "dev/dev.sh"), *args],
            env=dict(
                os.environ,
                PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                PODMAN_RECORD=str(self.record),
                PODMAN_PODS=pods,
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=False,
            timeout=60,
        )

    def calls(self):
        return self.record.read_text().splitlines() if self.record.exists() else []

    def test_up_refuses_before_network_or_play(self):
        result = self.dev("up")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[0], "pod ps --format json")
        self.assertTrue(any(call.startswith("kube play") for call in self.calls()))
        install = self.source / "build/install.yaml"
        install.unlink()
        self.record.unlink()
        result = self.dev("up", pods='[{"Name": "orders-web", "Networks": ["shop"]}]')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr,
            f"ERROR: {install} is missing, but Podman still has pods orders-web "
            "(network shop); starting would mix them with a new dev state. Inspect "
            f"them with podman pod ps and {RECOVERY} before you start again\n",
        )
        self.assertEqual(self.calls(), ["pod ps --format json"])
        self.assertFalse(install.exists())

    def test_down_without_the_file_calls_no_podman(self):
        result = self.dev("down")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr,
            "ERROR: build/install.yaml is missing, so down cannot tell which pods to "
            'stop. Inspect them with podman pod ps and see README.md, "Recovering '
            'the dev state".\n',
        )
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.dev("up").returncode, 0)
        self.record.unlink()
        self.assertEqual(self.dev("down").returncode, 0)
        self.assertEqual(self.calls(), ["kube down build/install.yaml"])
