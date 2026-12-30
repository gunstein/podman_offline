"""Long sequences of ordinary operations on one simulated host.

Each sequence delivers, activates, upgrades, uninstalls, removes and reboots in
an order chosen by a seed, and kills some of the commands before one of their
changes. Expected is this file's own statement of what each operation must do;
it reads nothing from the product. After every step the host must match it.

A failure prints the seed and the actions. To replay it, give the printed list
to self.replay() in a test; keep that test, shortened, with the correction.
"""

import copy
import itertools
import json
import random
import shutil
from unittest import mock

from deployment import registrations

from helpers.sequence_fixture import (
    VERSIONS,
    WORKER_KEY,
    SequenceFixture,
    admin,
    runtime,
)

SEEDS = range(25)
STEPS = 14
# In installation order: the other two require web.
COMPONENTS = ("web", "orders", "worker")
NEWEST = max(VERSIONS)
# The oldest web build each build of the other two works with: web in the
# version of its own delivery. Build 2 has the version of build 1.
OLDEST_WEB = {1: 1, 2: 1, 3: 3, 4: 4}


class Refused(Exception):
    """The operation must stop here, with exit code 1."""


class Expected:
    """What must be on the host. Each operation changes it, or raises Refused."""

    def __init__(self):
        self.prepared = False
        self.packages = {name: {} for name in COMPONENTS}  # build -> changed copy
        self.active = {}  # component -> build
        self.uninstalled = {}  # component -> build its uninstall removed
        self.kept = set()  # components with settings or data on the host
        self.key_waits = False  # the worker's delivered key is in incoming/
        self.key_used = False  # it is among the worker's credentials

    def newest(self, name):
        return max(self.packages[name], default=None)

    def deliver(self, rpms, key):
        """rpms: (component, build, changed copy) of each delivered file."""
        for name, build, changed in rpms:
            if (name, build, not changed) in rpms:
                raise Refused("one build with two contents")
            if self.packages[name].get(build, changed) != changed:
                raise Refused("installed with other content")
        newest = {name: (build, changed) for name, build, changed in sorted(rpms)}
        for name, (build, _) in newest.items():
            if build not in self.packages[name] and build < (self.newest(name) or 0):
                raise Refused("older than the installed package")
        for name, (build, changed) in newest.items():
            self.packages[name][build] = changed
        self.prepared = True
        self.key_waits = self.key_waits or key
        # An older package goes once a newer one is active; the active one and
        # those of a component that is not active stay.
        for name, active in self.active.items():
            for build in list(self.packages[name]):
                if build < active and build != self.newest(name):
                    del self.packages[name][build]

    def activate(self, name=None):
        """<product> [<component>]"""
        available = [n for n in COMPONENTS if self.packages[n]]
        if not available or available[0] != "web":
            raise Refused("no package, or web's is missing")
        if name and name not in available:
            raise Refused("no package of it")
        if name:
            targets = [name]
            if self.newest(name) < self.uninstalled.get(name, 0):
                if name in self.kept:
                    raise Refused("older than the data that was kept")
                self.uninstalled[name] = self.newest(name)
        else:
            targets = [
                n
                for n in available
                if n not in self.uninstalled and self.active.get(n) != self.newest(n)
            ]
        for target in targets:
            self.install(target, self.newest(target))
        if self.active.get("worker") and self.active["worker"] == self.newest("worker"):
            self.key_waits = False  # an extra copy is removed
        if not self.active:
            raise Refused("nothing is installed")

    def install(self, name, build):
        fits = name == "web" or self.active.get("web", 0) >= OLDEST_WEB[build]
        if fits or name in self.kept:  # new settings are made only when it fits
            self.kept.add(name)
            if name == "worker" and self.key_waits:
                self.key_waits, self.key_used = False, True
        if not fits:
            raise Refused("web is missing or too old")
        if name == "worker" and not self.key_used:
            raise Refused("the delivered key is missing")
        self.active[name] = build
        self.uninstalled.pop(name, None)

    def uninstall(self, name, delete):
        """<product> --uninstall <component> [--delete-data]"""
        if not self.packages[name]:
            raise Refused("its package is missing")
        if name in self.active:
            if name == "web" and len(self.active) > 1:
                raise Refused("another component requires it")
            self.uninstalled[name] = self.active.pop(name)
        elif name not in self.uninstalled:
            raise Refused("never installed")
        elif delete and name in self.kept:
            raise Refused("its data was kept on purpose")
        if delete:
            self.kept.discard(name)
            if name == "worker":
                self.key_used = False

    def remove(self, name):
        """<product>-admin --remove <component>"""
        if not self.prepared:
            raise Refused("the host is not prepared")
        if not self.packages[name]:
            return
        if name == "web" and (self.packages["orders"] or self.packages["worker"]):
            raise Refused("another package requires it")
        if name in self.active or name not in self.uninstalled:
            raise Refused("not uninstalled")
        self.packages[name] = {}

    def reboot(self):
        pass

    def after(self, action):
        """(whether action must succeed, what must be there afterwards)."""
        result = copy.deepcopy(self)
        operation, *arguments = action
        try:
            getattr(result, operation)(*arguments)
        except Refused:
            return False, result
        return True, result


def random_action(choose, expected):
    """The next operation; most that would be refused are drawn again."""
    while True:
        action = draw(choose, expected)
        if expected.after(action)[0] or choose.random() < 0.1:
            return action


def draw(choose, expected):
    operation = choose.choice(
        ["deliver"] * 4 + ["activate"] * 5 + ["uninstall"] * 4 + ["remove"] * 2
        + ["reboot"]
    )  # fmt: skip
    if operation == "deliver":
        build = choose.choice(list(VERSIONS))
        names = choose.choice([COMPONENTS, COMPONENTS, choose.sample(COMPONENTS, 1)])
        rpms = [(name, build, choose.random() < 0.05) for name in names]
        if choose.random() < 0.2:  # an earlier build on the same medium
            rpms.append(
                (choose.choice(COMPONENTS), choose.choice(list(VERSIONS)), False)
            )
        key = any(name == "worker" for name, _, _ in rpms) and choose.random() < 0.8
        return "deliver", sorted(set(rpms)), key
    if operation == "activate":
        return operation, choose.choice([None, None, *COMPONENTS])
    if operation == "uninstall":
        names = [*COMPONENTS, *expected.active]
        return operation, choose.choice(names), choose.random() < 0.5
    if operation == "remove":
        return operation, choose.choice([*COMPONENTS, *expected.uninstalled])
    return (operation,)


class SequenceTests(SequenceFixture):
    def setUp(self):
        super().setUp()
        self.start_sequence()

    def start_sequence(self):
        self.reset()
        self.expected = Expected()
        self.actions = []  # what was done, for the failure message
        self.protected = {}  # component -> its settings, credentials and data

    # The host -------------------------------------------------------------

    def carry_out(self, action, kill_at=None):
        operation, *arguments = action
        if operation == "deliver":
            rpms, key = arguments
            medium = self.root / "medium"
            shutil.rmtree(str(medium), ignore_errors=True)
            medium.mkdir()
            for name, build, changed in rpms:
                self.write_rpm(medium, name, build, changed)
            if key:
                (medium / "worker/credentials").mkdir(parents=True)
                (medium / "worker/credentials/key").write_bytes(WORKER_KEY)
            return self.cedar_admin(
                medium, "--user", "operator-a", "--port", "9443", kill_at=kill_at
            )
        if operation == "remove":
            return self.cedar_admin("--remove", *arguments, kill_at=kill_at)
        if operation == "uninstall":
            name, delete = arguments
            options = ["--delete-data"] if delete else []
            return self.cedar("--uninstall", name, *options, kill_at=kill_at)
        if operation == "activate":
            name = [arguments[0]] if arguments[0] else []
            return self.cedar(
                *name,
                "--public-origin",
                "https://shop.example:9443",
                "--ip-address",
                "10.0.0.5",
                kill_at=kill_at,
            )
        self.reboot()
        return 0

    def state_file(self, directory, name):
        path = self.product / "state" / directory / name
        return path.read_text() if path.is_file() else None

    def observed(self):
        """The host in the terms of Expected."""
        found = Expected()
        found.prepared = (self.product / "state").is_dir()
        for (name, build, changed), tree in self.trees.items():
            if self.rpms.get(tree.name, {}).get("tree") == str(tree):
                found.packages[name][build] = changed
        builds = {f"{version}\n{build}\n": build for build, version in VERSIONS.items()}
        for name in COMPONENTS:
            for directory, target in (
                ("installed", found.active),
                ("uninstalled", found.uninstalled),
            ):
                text = self.state_file(directory, name)
                if text is not None:
                    target[name] = builds[text]
            if (self.product / "state" / name).is_dir() or self.data_volumes(name):
                found.kept.add(name)
        found.key_waits, found.key_used = (
            (self.product / directory / "worker/credentials/key").is_file()
            for directory in ("incoming", "state")
        )
        return found

    def data_volumes(self, name):
        return {
            volume: data["number"]
            for volume, data in self.volumes.items()
            if data and volume.startswith(name + "-")
        }

    def private_files(self, name):
        """The settings and credentials of one component, by content."""
        directory = self.product / "state" / name
        paths = [directory / "config.yaml", *(directory / "credentials").rglob("*")]
        return {
            str(path.relative_to(directory)): path.read_bytes()
            for path in paths
            if path.is_file()
        }

    # Checks ---------------------------------------------------------------

    def explain(self, message):
        return (
            f"{message}\nStarting state: only the tools are installed\n"
            "Actions, for self.replay():\n"
            + "".join(f"    {action!r},\n" for action in self.actions)
            + "Last command's output:\n"
            + self.stderr.getvalue()
        )

    def check_protected(self, may_lose=()):
        """No value of a component changes or disappears unless its data was deleted."""
        self.assertEqual(self.violations, [], self.explain("wrong data"))
        for name in COMPONENTS:
            now = dict(self.private_files(name), **self.data_volumes(name))
            before = {} if name in may_lose else self.protected.get(name, {})
            for item, value in before.items():
                if now.get(item) != value:
                    self.fail(self.explain(f"{name}: {item} was lost or changed"))
            self.protected[name] = now
        if (self.product / "state/worker/credentials/key").is_file():
            self.assertEqual(
                self.private_files("worker")["credentials/key"], WORKER_KEY
            )

    def check_host(self, expected):
        """Everything is as expected, and exactly the active components run."""
        found = self.observed()
        self.assertEqual(vars(found), vars(expected), self.explain("wrong state"))
        self.assertEqual(
            {name: release for name, (release, _) in self.running.items()},
            {n: f"{VERSIONS[b]}-{b}" for n, b in expected.active.items()},
            self.explain("wrong services"),
        )
        routes = self.product / "state/routes"
        self.assertEqual(
            {path.name for path in routes.iterdir()} if routes.is_dir() else set(),
            {"orders.conf"} & {f"{name}.conf" for name in expected.active},
            self.explain("wrong routes"),
        )
        for name in ("pending-operation.json", "pending-deletion.txt"):
            if (self.product / "state" / name).exists():
                self.fail(self.explain(f"{name} is left"))
        trees = self.product / "releases"
        self.assertEqual(
            {path.name for path in trees.iterdir()} if trees.is_dir() else set(),
            set(self.rpms),
            self.explain("wrong release directories"),
        )

    def step(self, action):
        """One operation that is not interrupted: its exit code and the whole host."""
        self.actions.append(action)
        succeeds, self.expected = self.expected.after(action)
        deleted = set(self.expected.kept)
        status = self.carry_out(action)
        self.assertEqual(
            status, 0 if succeeds else 1, self.explain(f"exit code of {action}")
        )
        self.check_protected(set(COMPONENTS) - deleted)
        self.check_host(self.expected)

    def deleted(self, action, status):
        """The component whose data this command may have deleted.

        A refused deletion deletes nothing. A stopped one may have, once the host
        shows that it began.
        """
        if action[0] != "uninstall" or not action[2]:
            return ()
        state, name = self.product / "state", action[1]
        deletion = state / "pending-deletion.txt"
        pending = state / "pending-operation.json"
        record = json.loads(pending.read_text()) if pending.exists() else {}
        began = (
            record.get("operation") == "uninstall"
            and record["component"] == name
            and record["delete_data"] is True
        ) or (  # deploy.sh is done; volumes of an earlier release can be left
            deletion.exists()
            and deletion.read_text() == name + "\n"
            and (state / "uninstalled" / name).exists()
            and not (state / "installed" / name).exists()
            and not (state / name).exists()
        )
        return {name} if status == 0 or began else ()

    def interrupted(self, action, kill_at):
        """Kill the operation; True when it ended before the change kill_at."""
        self.actions.append(("interrupted", action, kill_at))
        status = self.carry_out(action, kill_at)
        self.check_protected(self.deleted(action, status))
        return status is not None

    def replay(self, actions):
        for action in actions:
            if action[0] == "interrupted":
                self.interrupted(*action[1:])
            elif action[0] == "try":
                self.attempt(action[1])
            elif action == ("recover",):
                self.recover()
            else:
                self.step(action)

    def recover(self):
        """From any state: finish what is unfinished, then everything newest runs.

        Only what the manual and the commands' own messages tell the operator.
        """
        self.actions.append(("recover",))
        rpms = []
        for name in COMPONENTS:
            changed = self.observed().packages[name].get(NEWEST, False)
            rpms.append((name, NEWEST, changed))
        delivery = ("deliver", rpms, True)
        self.recovery_step(delivery)
        self.carry_out(("activate", None))
        for name in COMPONENTS:
            if f"of {name} is unfinished" in self.stderr.getvalue():
                # The operator knows which command was stopped.
                (command,) = {
                    action[1]
                    for action in self.actions
                    if action[0] == "interrupted"
                    and action[1][:2] == ("uninstall", name)
                }
                self.recovery_step(command)
        for name in (None, *COMPONENTS, None):
            if name or self.observed().active:
                self.recovery_step(("activate", name))
        # The next delivery retires what the activation replaced.
        self.recovery_step(delivery)
        self.expected = Expected()
        self.expected.prepared = self.expected.key_used = True
        self.expected.key_waits = True  # with the last delivery
        self.expected.kept = set(COMPONENTS)
        self.expected.active = dict.fromkeys(COMPONENTS, NEWEST)
        for name, build, changed in rpms:
            self.expected.packages[name] = {build: changed}
        self.check_host(self.expected)

    def recovery_step(self, action):
        status = self.carry_out(action)
        self.assertEqual(status, 0, self.explain(f"recovery stopped at {action}"))
        self.check_protected(self.deleted(action, status))

    # Tests ----------------------------------------------------------------

    def random_sequence(self, seed):
        choose = random.Random(seed)
        self.start_sequence()
        for _ in range(STEPS):
            action = random_action(choose, self.expected)
            if choose.random() < 0.3 and action != ("reboot",):
                self.interrupted(action, choose.randint(1, choose.choice([5, 20, 100])))
                if choose.random() < 0.3:
                    self.attempt(("reboot",))
                if choose.random() < 0.2 or self.retired(action):
                    return self.wander(choose)
            self.step(action)
        self.recover()

    def retired(self, action):
        """The stopped delivery has begun to erase installed builds it also holds.

        Its other work is then done, and a repeat is refused: what it holds is
        older than what is installed.
        """
        return action[0] == "deliver" and any(
            build in self.expected.packages[name]
            and build not in self.observed().packages[name]
            for name, build, _ in action[1]
        )

    def wander(self, choose):
        """Other commands before the stopped one is repeated: nothing may be lost.

        Which of them are refused depends on where the command stopped, so
        only the protection and the way out are checked.
        """
        for _ in range(choose.randint(1, 3)):
            self.attempt(random_action(choose, self.expected))
        self.recover()

    def attempt(self, action):
        self.actions.append(("try", action))
        status = self.carry_out(action)
        self.check_protected(self.deleted(action, status))

    def test_random_sequences_reach_the_expected_state(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                self.random_sequence(seed)

    def stop_before_the_last_step(self, name, delete):
        """An uninstall that did everything but forget its pending work."""
        with mock.patch.object(
            registrations, "clear_pending", side_effect=OSError("disk full")
        ):
            self.assertEqual(self.give_up(name, delete), 1)

    def test_the_checks_do_not_excuse_one_loss_with_the_deletion_of_another(self):
        everything = [(name, 1, False) for name in COMPONENTS]
        self.replay(
            [
                ("deliver", everything, True),
                ("activate", None),
                ("uninstall", "orders", False),
            ]
        )
        self.stop_before_the_last_step("worker", True)
        self.check_protected({"worker"})
        self.attempt(("uninstall", "orders", True))  # refused: worker is first
        real_uninstall = runtime.uninstall

        def lose_all(*arguments):
            shutil.rmtree(str(self.product / "state/orders"))
            del self.volumes["orders-data"]
            real_uninstall(*arguments)

        with mock.patch.object(runtime, "uninstall", lose_all):
            with self.assertRaisesRegex(self.failureException, "orders: .* was lost"):
                self.attempt(("uninstall", "orders", True))

    def test_a_command_stopped_at_any_change_is_completed_by_repeating_it(self):
        """Every change of each command in one life of a product, in turn.

        Every second time the host restarts before the command is repeated.
        """
        everything = [(name, 1, False) for name in COMPONENTS]
        upgrade = [(name, 3, False) for name in COMPONENTS]
        for action in (
            ("deliver", everything, True),
            ("activate", None),
            ("deliver", upgrade, False),
            ("activate", None),
            ("deliver", upgrade, False),  # retires the first build
            ("uninstall", "orders", True),
            ("remove", "orders"),
            ("deliver", everything[1:2], False),  # older, but its data is gone
            ("activate", "orders"),
        ):
            before = self.save_host()
            expected, protected = self.expected, self.protected
            actions = self.actions
            for kill_at in itertools.count(1):
                self.restore_host(before)
                self.expected, self.protected = expected, dict(protected)
                self.actions = list(actions)
                finished = self.interrupted(action, kill_at)
                if kill_at % 2:
                    self.attempt(("reboot",))
                self.step(action)
                if finished:
                    break
            self.assertGreater(kill_at, 3, action)

    def test_the_checks_find_a_broken_product(self):
        """Without this the sequences could pass by checking nothing."""
        old, new = ([(name, b, False) for name in COMPONENTS] for b in (1, 3))
        real_kept, real_uninstall = runtime.kept_data, runtime.uninstall

        def lose_volume(product, component):
            kept = real_kept(product, component)
            self.volumes.pop("orders-data", None)
            return kept

        def lose_route(*arguments):
            real_uninstall(*arguments)
            (self.product / "state/routes/orders.conf").unlink()

        for broken, actions in (
            (  # A deletion that is refused deletes all the same.
                mock.patch.object(runtime, "kept_data", lose_volume),
                [
                    ("deliver", old, True),
                    ("activate", None),
                    ("uninstall", "orders", False),
                    ("try", ("uninstall", "orders", True)),
                ],
            ),
            (  # Another component loses its registration.
                mock.patch.object(runtime, "uninstall", lose_route),
                [
                    ("deliver", old, True),
                    ("activate", None),
                    ("uninstall", "worker", False),
                ],
            ),
            (  # An older release starts on the data a newer one wrote.
                mock.patch.object(runtime, "check_not_older", return_value=False),
                [
                    ("deliver", new, True),
                    ("activate", None),
                    ("uninstall", "orders", False),
                    ("remove", "orders"),
                    ("deliver", old[1:2], False),
                    ("activate", "orders"),
                ],
            ),
            (  # The release that runs is erased by the next delivery.
                mock.patch.object(admin, "keep_reason", return_value=None),
                [("deliver", old, True), ("activate", None), ("deliver", new, False)],
            ),
            (  # A volume only the earlier release declared outlives its deletion.
                mock.patch.object(runtime, "delete_volumes"),
                [
                    ("deliver", old, True),
                    ("activate", None),
                    ("deliver", new, False),
                    ("activate", None),
                    ("uninstall", "orders", True),
                ],
            ),
        ):
            self.start_sequence()
            self.replay(actions[:-1])
            with broken, self.assertRaises(self.failureException):
                self.replay(actions[-1:])
            self.start_sequence()
            self.replay(actions)

    def give_up(self, name, delete, kill_at=None):
        options = ["--delete-data"] if delete else []
        return self.cedar("--uninstall", name, *options, kill_at=kill_at)

    def check_given_up(self, name, delete):
        """Nothing of the component is left but its data, and its package can go."""
        found = self.observed()
        self.assertNotIn(name, found.active)
        self.assertEqual(found.uninstalled, {name: 3})
        self.assertEqual(name in found.kept, not delete)
        self.assertEqual(set(self.running), set(COMPONENTS) - {name})
        self.check_protected({name} if delete else ())
        self.assertEqual(self.cedar_admin("--remove", name), 0, self.stderr.getvalue())

    def test_an_install_stopped_at_any_change_can_be_given_up(self):
        """The first install and an upgrade, with the data kept or deleted."""
        others = [name for name in COMPONENTS if name != "orders"]
        for first in (True, False):
            self.start_sequence()
            for build in (1, 3):
                names = others if first and build == 1 else COMPONENTS
                self.step(("deliver", [(name, build, False) for name in names], True))
                if build == 1:
                    self.step(("activate", None))
            for name in others:
                self.step(("activate", name))
            before = self.save_host()
            protected, given_up = self.protected, 0
            for kill_at in itertools.count(1):
                self.restore_host(before)
                self.protected = dict(protected)
                finished = self.interrupted(("activate", "orders"), kill_at)
                if finished:
                    break
                if not (self.product / "state/pending-operation.json").exists():
                    continue  # Nothing is unfinished.
                given_up += 1
                if kill_at % 2:
                    self.reboot()
                delete = kill_at % 4 < 2
                with self.subTest(first=first, kill_at=kill_at):
                    self.assertEqual(
                        self.give_up("orders", delete), 0, self.stderr.getvalue()
                    )
                    self.check_given_up("orders", delete)
            self.assertGreater(given_up, 4)

    def test_giving_up_can_itself_be_stopped_at_any_change(self):
        self.replay(
            [
                ("deliver", [(name, 1, False) for name in COMPONENTS], True),
                ("activate", None),
                ("deliver", [(name, 3, False) for name in COMPONENTS], False),
                ("activate", "web"),
                ("activate", "worker"),
            ]
        )
        self.broken = {("orders", 3)}
        self.assertEqual(self.cedar("orders"), 1)
        before, protected = self.save_host(), self.protected
        for delete in (False, True):
            for kill_at in itertools.count(1):
                self.restore_host(before)
                self.protected = dict(protected)
                finished = self.give_up("orders", delete, kill_at) is not None
                if kill_at % 2:
                    self.reboot()
                with self.subTest(delete=delete, kill_at=kill_at):
                    if not finished:
                        self.assertEqual(
                            self.give_up("orders", delete), 0, self.stderr.getvalue()
                        )
                    self.check_given_up("orders", delete)
                if finished:
                    break
            self.assertGreater(kill_at, 5)

    def test_a_release_that_never_starts_does_not_block_its_correction(self):
        """The corrected worker needs a newer web than the one installed."""
        old, broken, corrected = (
            ("deliver", [(name, build, False) for name in COMPONENTS], key)
            for build, key in ((1, True), (3, False), (4, False))
        )
        self.replay([old, ("activate", None), broken])
        self.broken = {("worker", 3)}
        self.assertEqual(self.cedar(), 1)
        self.attempt(corrected)
        self.assertEqual(self.cedar("web"), 1)
        self.assertEqual(self.cedar("--uninstall", "orders"), 1)
        self.assertIn(
            "or give it up with cedar --uninstall worker", self.stderr.getvalue()
        )
        self.assertEqual(self.give_up("worker", False), 0, self.stderr.getvalue())
        # The next run upgrades the others and leaves the worker out.
        self.assertEqual(self.cedar(), 0, self.stderr.getvalue())
        self.assertEqual(self.observed().active, {"web": 4, "orders": 4})
        self.assertEqual(self.cedar("worker"), 0, self.stderr.getvalue())
        self.assertEqual(self.observed().active, dict.fromkeys(COMPONENTS, 4))
        self.check_protected()

    def test_an_older_release_never_starts_on_the_data_of_one_given_up(self):
        old, new = ([(name, build, False) for name in COMPONENTS] for build in (1, 3))
        self.replay(
            [("deliver", old, True), ("activate", None), ("deliver", new, False)]
        )
        self.broken = {("orders", 3)}
        self.assertEqual(self.cedar("web"), 0, self.stderr.getvalue())
        self.assertEqual(self.cedar("orders"), 1)
        self.assertEqual(self.give_up("orders", False), 0, self.stderr.getvalue())
        self.assertIn(
            "also removes the version installed before it, 1.0.0 build 1. Its data is "
            "kept",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.cedar_admin("--remove", "orders"), 0)
        self.attempt(("deliver", old[1:2], False))
        self.assertEqual(self.cedar("orders"), 1)
        self.assertIn("is older than 1.1.0 build 3", self.stderr.getvalue())
        self.check_protected()

    def test_an_uninstall_waits_for_pods_that_are_left(self):
        """systemd does not know the unit any more, but Podman still has a pod."""
        everything = [(name, 1, False) for name in COMPONENTS]
        self.replay([("deliver", everything, True), ("activate", None)])
        self.running.pop("orders")
        self.loaded.discard("orders")
        self.left_pods = ["orders-web"]
        for _ in range(2):
            self.assertEqual(self.give_up("orders", True), 1)
            self.assertIn("orders-web", self.stderr.getvalue())
            self.assertTrue((self.product / "state/pending-operation.json").exists())
            self.assertTrue((self.product / "state/installed/orders").exists())
            self.assertTrue((self.quadlets / "cedar-orders.kube").exists())
            self.check_protected()
        self.left_pods = []
        self.assertEqual(self.give_up("orders", True), 0, self.stderr.getvalue())
        self.assertEqual(self.cedar_admin("--remove", "orders"), 0)

    def test_a_damaged_uninstall_record_stops_before_any_change(self):
        everything = [(name, 1, False) for name in COMPONENTS]
        self.replay([("deliver", everything, True), ("activate", None)])
        record = self.product / "state/uninstalled/orders"
        record.parent.mkdir(exist_ok=True)
        record.write_text("1.0.0\n1")
        self.assertEqual(self.give_up("orders", True), 1)
        self.assertIn("Invalid uninstall record", self.stderr.getvalue())
        self.assertIn("orders", self.running)
        self.check_protected()
        self.assertFalse((self.product / "state/pending-operation.json").exists())
        self.assertFalse((self.product / "state/pending-deletion.txt").exists())

    def environment_run(self, *component):
        return self.cedar("--environment", "lab1", *component)

    def start_environment(self):
        """Everything in build 1, installed with an environment file."""
        everything = [(name, 1, False) for name in COMPONENTS]
        self.replay([("deliver", everything, True)])
        (self.product / "state/lab1.yaml").write_text(
            "components: [web, orders, worker]\n"
        )
        status = self.environment_run(
            "--public-origin", "https://shop.example:9443", "--ip-address", "10.0.0.5"
        )
        self.assertEqual(status, 0, self.stderr.getvalue())
        self.check_protected()

    def finish_with_newer_web(self):
        """The new orders needs the new web; one ordinary command installs both."""
        self.attempt(("deliver", [(name, 4, False) for name in COMPONENTS], False))
        self.broken = set()
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        self.assertEqual(self.observed().active, dict.fromkeys(COMPONENTS, 4))
        self.assertEqual(self.observed().uninstalled, {})
        self.check_protected()

    def test_a_stopped_return_is_finished_with_its_environment(self):
        self.start_environment()
        self.assertEqual(self.give_up("orders", False), 0)
        # Not finished yet: only its own name brings it back.
        self.assertEqual(self.environment_run(), 1)
        self.assertIn("orders was uninstalled but is in", self.stderr.getvalue())
        self.broken = {("orders", 1)}
        self.assertEqual(self.environment_run("orders"), 1)
        self.assertIn("orders", self.observed().uninstalled)
        self.finish_with_newer_web()

    def test_giving_up_that_stopped_early_can_be_finished_with_the_environment(self):
        """The uninstall record is written; the pending install is still there."""
        self.start_environment()
        self.broken = {("orders", 1)}
        self.assertEqual(self.environment_run("orders"), 1)
        with mock.patch.object(
            registrations, "save_pending", side_effect=OSError("disk full")
        ):
            self.assertEqual(self.give_up("orders", False), 1)
        self.assertIn("orders", self.observed().uninstalled)
        self.assertNotIn("is given up", self.deploy_stdout.getvalue())
        self.finish_with_newer_web()

    def test_giving_up_an_install_that_only_lacked_its_last_step(self):
        """Its marker is written: no earlier version may be claimed."""
        everything = [(name, 1, False) for name in COMPONENTS]
        self.replay([("deliver", everything, True), ("activate", "web")])
        with mock.patch.object(
            registrations, "clear_pending", side_effect=OSError("disk full")
        ):
            self.assertEqual(self.cedar("orders"), 1)
        self.assertEqual(self.give_up("orders", False), 0, self.stderr.getvalue())
        self.assertIn(
            "giving up the unfinished installation of orders also uninstalls orders. "
            "Its data is kept",
            self.stderr.getvalue(),
        )
        self.assertNotIn("installed before it", self.stderr.getvalue())
        self.assertIn(
            "The unfinished installation of orders 1.0.0 build 1 is given up",
            self.deploy_stdout.getvalue(),
        )

    def test_an_unfinished_uninstall_is_named_before_what_must_wait_for_it(self):
        self.start_environment()
        self.assertEqual(self.give_up("orders", False), 0)
        self.stop_before_the_last_step("worker", False)
        self.assertTrue((self.product / "state/pending-operation.json").exists())
        self.assertEqual(self.environment_run(), 1)
        self.assertIn("The uninstall of worker is unfinished", self.stderr.getvalue())
        self.assertNotIn("was uninstalled but is in", self.stderr.getvalue())

    def test_an_unfinished_install_is_named_with_commands_the_operator_has(self):
        self.replay(
            [
                ("deliver", [(name, 1, False) for name in COMPONENTS], True),
                ("activate", None),
                ("deliver", [(name, 3, False) for name in COMPONENTS], False),
            ]
        )
        self.assertEqual(self.cedar("web"), 0, self.stderr.getvalue())
        self.broken = {("orders", 3)}
        self.assertEqual(self.cedar("orders"), 1)
        self.assertEqual(self.cedar("web"), 1)
        self.assertIn(
            "The install of orders is unfinished; finish it first",
            self.stderr.getvalue(),
        )
        self.assertNotIn("deploy.sh", self.stderr.getvalue())
        self.broken = set()
        self.assertEqual(self.cedar(), 0, self.stderr.getvalue())
        self.assertEqual(self.cedar("web"), 0, self.stderr.getvalue())

    def test_a_refused_deletion_does_not_stop_the_removal_of_another_component(self):
        self.replay(
            [
                ("deliver", [(name, 1, False) for name in COMPONENTS], True),
                ("activate", None),
                ("uninstall", "worker", False),
                ("uninstall", "web", True),  # refused: orders requires it
                ("remove", "worker"),
            ]
        )

    def test_a_stopped_install_is_finished_before_a_delivery_that_needs_a_newer_web(
        self,
    ):
        """The new worker needs the new web, which the stopped worker holds back."""
        self.replay(
            [
                ("deliver", [(name, 3, False) for name in COMPONENTS], True),
                ("activate", None),
                ("interrupted", ("activate", "worker"), 8),
                ("try", ("deliver", [(name, 4, False) for name in COMPONENTS], False)),
            ]
        )
        self.assertTrue((self.product / "state/pending-operation.json").is_file())
        self.recover()
