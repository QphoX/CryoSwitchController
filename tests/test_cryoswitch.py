"""Cryoswitch tests with a simulated connection. No hardware needed.

Run from the repo root:  python -m unittest discover tests
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import CryoSwitchController
from libphox import Labphox

ETHERNET, USB = 2, 1


class CryoswitchTest(unittest.TestCase):
    def setUp(self):
        sleep = mock.patch.object(CryoSwitchController.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def make_switch(self, firmware=(5, 2, 0), connection=ETHERNET):
        """A Cryoswitch whose connection methods are mocks; __init__ would connect to a board."""
        labphox = Labphox.__new__(Labphox)
        labphox.USB_or_ETH = connection
        labphox.ETH_HOST, labphox.ETH_PORT = "127.0.0.1", 7
        labphox.board_FW_version = firmware
        labphox.board_FW_semver = ".".join(map(str, firmware))
        labphox.connect, labphox.disconnect = mock.Mock(), mock.Mock()
        labphox.send_without_reply, labphox.utility_cmd = mock.Mock(), mock.Mock()
        switch = CryoSwitchController.Cryoswitch.__new__(CryoSwitchController.Cryoswitch)
        switch.labphox, switch.standby = labphox, mock.Mock()
        return switch

    def test_reset_retries_until_the_board_is_back(self):
        switch = self.make_switch()
        switch.labphox.connect.side_effect = [TimeoutError, None]
        switch.reset()
        switch.labphox.send_without_reply.assert_called_once_with(b"W:7:R:;")
        self.assertEqual(switch.labphox.connect.call_count, 2)

    def test_reset_gives_up_with_a_clear_error(self):
        switch = self.make_switch()
        switch.labphox.connect.side_effect = TimeoutError
        with self.assertRaisesRegex(TimeoutError, "did not answer after the reset"):
            switch.reset()
        self.assertEqual(switch.labphox.connect.call_count, 4)

    def test_update_puts_the_board_in_standby(self):
        switch = self.make_switch()
        with mock.patch("Updator.firmware_update.update_firmware", return_value=("5.2.0", "5.2.1")) as update:
            self.assertEqual(switch.update_firmware("update.bin"), ("5.2.0", "5.2.1"))
        self.assertEqual(update.call_args[0], ("127.0.0.1", 7, "update.bin"))
        self.assertIs(update.call_args[1]["before_send"], switch.standby)

    def test_update_is_refused_on_old_firmware_and_usb(self):
        for options in ({"firmware": (5, 1, 3)}, {"connection": USB}):
            switch = self.make_switch(**options)
            with self.subTest(options), self.assertRaises(NotImplementedError):
                switch.update_firmware("update.bin")
            switch.standby.assert_not_called()

    def test_flash_is_removed(self):
        with self.assertRaisesRegex(NotImplementedError, "update_firmware"):
            self.make_switch().flash()


if __name__ == "__main__":
    unittest.main()
