"""Firmware updater tests against a simulated board on localhost. No hardware needed.

Run from the repo root:  python -m unittest discover tests
"""
import hashlib
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
import zlib
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Updator import firmware_update as fu


def make_image(version=(5, 2, 1), product_id=fu.PRODUCT_ID, key_id=1, trailer_version=2):
    app = bytes(range(256)) * 8
    trailer = struct.pack("<8I", fu.TRAILER_MAGIC, trailer_version, product_id,
                          version[0] << 16 | version[1] << 8 | version[2], len(app), fu.LINK_ADDR, key_id, 0xFFFFFFFF)
    trailer += hashlib.sha256(app).digest()
    return app.ljust(fu.TRAILER_OFFSET, b"\xFF") + trailer.ljust(256, b"\xFF")


class FakeBoard(threading.Thread):
    """Follows the firmware repo's docs/udp-image-download.md, as far as the updater uses it."""

    def __init__(self, installs=True, drop_every=0, fail_finish=False):
        super().__init__(daemon=True)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.version, self.installs = "5.2.0", installs
        self.drop_every, self.fail_finish = drop_every, fail_finish
        self.flash, self.next_seq, self.count, self.requests = bytearray(), 0, 0, []
        self.start()

    def run(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(2048)
            except ConnectionResetError:
                continue
            except OSError:
                return
            reply = self.handle(data)
            self.count += 1
            if not (self.drop_every and self.count % self.drop_every == 0):  # else: the reply got lost
                self.sock.sendto(reply, addr)

    def handle(self, data):
        if data == fu.VERSION_COMMAND:
            return f"FW_Ver. {self.version};".encode()
        _, _, _, ptype, session, _, seq, crc = fu.HEADER.unpack_from(data)
        assert crc == fu._packet_crc(data)
        self.requests.append(ptype)
        payload, status, state = data[fu.HEADER_SIZE:], fu.STATUS_OK, 1
        if ptype == fu.TYPE_START:
            self.crc, self.flash, self.next_seq = fu.START_PAYLOAD.unpack(payload)[3], bytearray(), 0
        elif ptype == fu.TYPE_DATA:
            if seq == self.next_seq:
                self.flash += payload
                self.next_seq += 1
            elif seq != self.next_seq - 1:
                status = fu.STATUS_OUT_OF_ORDER
        elif ptype == fu.TYPE_FINISH:
            if self.fail_finish or zlib.crc32(self.flash[:fu.STATUS_OFFSET]) != self.crc:
                status, state = 6, 3
        elif ptype == fu.TYPE_RESET and self.installs:
            v = struct.unpack_from("<I", self.flash, fu.TRAILER_OFFSET + 12)[0]
            self.version = f"{v >> 16}.{v >> 8 & 0xFF}.{v & 0xFF}"
        reply = fu.HEADER.pack(0xA5, 0x5A, 1, ptype | fu.REPLY_FLAG, session, 8, seq, 0) \
            + fu.REPLY_PAYLOAD.pack(status, state, 0, self.next_seq)
        return reply[:12] + struct.pack("<I", fu._packet_crc(reply)) + reply[16:]


class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def update(self, image, **board_options):
        self.board = FakeBoard(**board_options)
        self.addCleanup(self.board.sock.close)
        path = os.path.join(self.dir.name, "update.bin")
        with open(path, "wb") as file:
            file.write(image)
        self.before_send, self.progress = mock.Mock(), []
        return fu.update_firmware("127.0.0.1", self.board.port, path, before_send=self.before_send,
                                  progress=lambda percent, message: self.progress.append(percent))

    def test_update(self):
        image = make_image()
        self.assertEqual(self.update(image), ("5.2.0", "5.2.1"))
        self.assertEqual(bytes(self.board.flash), image)
        self.before_send.assert_called_once()
        self.assertEqual(self.progress, sorted(self.progress))
        self.assertEqual(self.progress[-1], 100)

    def test_lost_replies_are_retried(self):
        image = make_image()
        self.assertEqual(self.update(image, drop_every=50), ("5.2.0", "5.2.1"))
        self.assertEqual(bytes(self.board.flash), image)

    def test_image_refused_by_bootloader_is_not_a_success(self):
        with self.assertRaisesRegex(fu.UpdateError, "did not install"):
            self.update(make_image(), installs=False)

    def test_failed_verification_aborts_without_reset(self):
        with self.assertRaisesRegex(fu.UpdateError, "VERIFY_FAILED"):
            self.update(make_image(), fail_finish=True)
        self.assertEqual(self.board.requests[-1], fu.TYPE_ABORT)
        self.assertNotIn(fu.TYPE_RESET, self.board.requests)

    def test_wrong_files_never_reach_the_board(self):
        damaged = bytearray(make_image())
        damaged[100] ^= 1
        for image, message in ((b"short", "exactly"), (bytes(fu.IMAGE_SIZE), "not a Labphox"),
                               (make_image(trailer_version=1), "format 1"), (make_image(product_id=1), "another product"),
                               (make_image(key_id=fu.KEY_ID_UNSIGNED), "not signed"), (bytes(damaged), "damaged")):
            with self.subTest(message), self.assertRaisesRegex(fu.UpdateError, message):
                self.update(image)
            self.assertEqual(self.board.count, 0)
            self.before_send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
