"""Regression tests: Android may deny shell WRITE_SECURE_SETTINGS."""
import unittest
from unittest.mock import Mock
from adb_manager import ADB


KEY = "stay_on_while_plugged_in"
GET = ("shell", "settings", "get", "global", KEY)
PUT = ("shell", "settings", "put", "global", KEY)


class StayAwakeTests(unittest.TestCase):
    def test_permission_denied_on_write_continues_and_removes_reverse(self):
        adb = ADB("fake")
        calls = []

        def run(*args, **kwargs):
            calls.append(args)
            if args == GET:
                return "0"
            if args[:5] == PUT:
                raise RuntimeError("java.lang.SecurityException: Permission denial: WRITE_SECURE_SETTINGS")
            return ""

        adb.run = run
        adb.reverse(8443)
        logger = Mock()
        self.assertFalse(adb.keep_awake(logger))
        self.assertIsNone(adb.old_awake)
        self.assertTrue(adb.close(logger))
        self.assertEqual([c for c in calls if c[:5] == PUT], [PUT + ("2",)])
        self.assertIn(("reverse", "--remove", "tcp:8443"), calls)
        self.assertIn("continuing USB display", logger.call_args.args[0])

    def test_permission_denied_on_read(self):
        adb = ADB("fake")
        adb.run = Mock(side_effect=RuntimeError("permission denied"))
        self.assertFalse(adb.keep_awake(Mock()))
        self.assertTrue(adb.close(Mock()))
        adb.run.assert_called_once_with(*GET)

    def test_preserve_other_flags_and_restore_success(self):
        adb = ADB("fake")
        adb.run = Mock(side_effect=["8", "", ""])
        self.assertTrue(adb.keep_awake(Mock()))
        self.assertEqual(adb.old_awake, "8")
        self.assertTrue(adb.close(Mock()))
        self.assertEqual([c.args for c in adb.run.call_args_list],
                         [GET, PUT + ("10",), PUT + ("8",)])

    def test_already_enabled_no_write_or_restore(self):
        adb = ADB("fake")
        adb.run = Mock(return_value="3")
        self.assertTrue(adb.keep_awake(Mock()))
        self.assertIsNone(adb.old_awake)
        self.assertTrue(adb.close(Mock()))
        adb.run.assert_called_once_with(*GET)

    def test_null_setting_restored_via_delete(self):
        adb = ADB("fake")
        adb.run = Mock(side_effect=["null", "", ""])
        self.assertTrue(adb.keep_awake(Mock()))
        self.assertTrue(adb.close(Mock()))
        self.assertEqual(adb.run.call_args.args,
                         ("shell", "settings", "delete", "global", KEY))


if __name__ == "__main__":
    unittest.main()
