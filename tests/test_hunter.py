import os
import sys
import unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import hunter  # noqa: E402


def inst(state="RUNNING", name="partybox-server", shape="VM.Standard.E2.1.Micro", ocpus=None, mem=None):
    sc = NS(ocpus=ocpus, memory_in_gbs=mem) if (ocpus is not None or mem is not None) else None
    return NS(lifecycle_state=state, display_name=name, shape=shape, shape_config=sc, id="ocid1.instance.test")


class TargetTests(unittest.TestCase):
    def test_target_table(self):
        self.assertEqual(list(hunter.TARGETS), ["a1-12", "a1-6", "micro"])
        self.assertEqual(
            hunter.TARGETS["a1-12"],
            {"shape": "VM.Standard.A1.Flex", "ocpus": 2, "memory_gb": 12, "name": "homelab", "boot_gb": 100},
        )
        self.assertEqual(hunter.TARGETS["a1-6"]["ocpus"], 1)
        self.assertEqual(hunter.TARGETS["a1-6"]["memory_gb"], 6)
        self.assertEqual(
            hunter.TARGETS["micro"],
            {"shape": "VM.Standard.E2.1.Micro", "ocpus": 0, "memory_gb": 1, "name": "partybox-server", "boot_gb": 0},
        )

    def test_find_running(self):
        self.assertIsNotNone(hunter.find_running("micro", [inst()]))
        self.assertIsNotNone(hunter.find_running("micro", [inst(state="PROVISIONING")]))
        self.assertIsNone(hunter.find_running("micro", [inst(state="TERMINATED")]))
        self.assertIsNone(hunter.find_running("micro", [inst(name="homelab", shape="VM.Standard.A1.Flex", ocpus=2, mem=12)]))
        a1 = inst(name="homelab", shape="VM.Standard.A1.Flex", ocpus=2, mem=12)
        self.assertIsNotNone(hunter.find_running("a1-12", [a1]))
        self.assertIsNotNone(hunter.find_running("a1-6", [a1]))


class AlwaysFreeTests(unittest.TestCase):
    def test_a1_fit(self):
        self.assertEqual(hunter.always_free_check("a1-12", [])[0], True)
        self.assertEqual(hunter.always_free_check("a1-6", [])[0], True)
        used_12 = [inst(name="homelab", shape="VM.Standard.A1.Flex", ocpus=2, mem=12)]
        self.assertEqual(hunter.always_free_check("a1-6", used_12)[0], True)  # 3 OCPU / 18 GB
        self.assertEqual(hunter.always_free_check("a1-12", used_12)[0], True)  # exactly 4 OCPU / 24 GB
        used_18 = [inst(name="other", shape="VM.Standard.A1.Flex", ocpus=3, mem=18)]
        ok, reason = hunter.always_free_check("a1-12", used_18)
        self.assertFalse(ok)
        self.assertEqual(reason, "a1-allowance")
        used_4ocpu = [inst(name="other", shape="VM.Standard.A1.Flex", ocpus=4, mem=18)]
        self.assertFalse(hunter.always_free_check("a1-6", used_4ocpu)[0])
        used_18mem = [inst(name="other", shape="VM.Standard.A1.Flex", ocpus=1, mem=18)]
        self.assertFalse(hunter.always_free_check("a1-12", used_18mem)[0])  # memory 30 > 24
        self.assertTrue(hunter.always_free_check("a1-6", used_18mem)[0])     # 2 OCPU / 24 GB

    def test_terminated_instances_do_not_count(self):
        old = [inst(state="TERMINATED", name="other", shape="VM.Standard.A1.Flex", ocpus=4, mem=24)]
        self.assertTrue(hunter.always_free_check("a1-12", old)[0])

    def test_micro_fit(self):
        self.assertTrue(hunter.always_free_check("micro", [])[0])
        self.assertTrue(hunter.always_free_check("micro", [inst(name="other")])[0])
        two = [inst(name="a"), inst(name="b")]
        ok, reason = hunter.always_free_check("micro", two)
        self.assertFalse(ok)
        self.assertEqual(reason, "micro-allowance")
        self.assertTrue(hunter.always_free_check("micro", [inst(name="a"), inst(name="b", state="STOPPED")])[0])


class ErrorTests(unittest.TestCase):
    def test_capacity(self):
        self.assertEqual(hunter.classify_error(500, "InternalError", "Out of host capacity."), "capacity")
        self.assertEqual(
            hunter.classify_error(500, "InternalError", "Out of capacity for shape VM.Standard.E2.1.Micro in availability domain AD-1."),
            "capacity",
        )

    def test_rate(self):
        self.assertEqual(hunter.classify_error(429, "TooManyRequests", "Too many requests for the tenant"), "rate")
        self.assertEqual(hunter.classify_error(400, "", "Too Many Requests"), "rate")

    def test_fatal(self):
        self.assertEqual(hunter.classify_error(401, "NotAuthenticated", "bad signature"), "fatal")
        self.assertEqual(hunter.classify_error(404, "NotAuthorized", "denied"), "fatal")
        self.assertEqual(hunter.classify_error(400, "InvalidParameter", "bad"), "fatal")
        self.assertEqual(hunter.classify_error(400, "", "AuthorizationFailed"), "fatal")

    def test_transient(self):
        self.assertEqual(hunter.classify_error(503, "ServiceUnavailable", "try later"), "transient")
        self.assertEqual(hunter.classify_error(500, "InternalError", "oops"), "transient")
        self.assertEqual(hunter.classify_error(None, "", ""), "transient")


if __name__ == "__main__":
    unittest.main()
