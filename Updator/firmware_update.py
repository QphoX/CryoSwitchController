"""Send a ready-made update.bin to a Labphox board over UDP (protocol v1, firmware repo docs/udp-image-download.md).

The protocol definitions below follow the firmware repo's image_protocol.py: keep them in step when the protocol changes.
The board only installs the image after RESET, so any failure before that leaves the running firmware untouched.
"""
import hashlib
import random
import re
import socket
import struct
import time
import zlib
from pathlib import Path

# ---- Packet format (spec sec. 3) ------------------------------------------------
MAGIC0, MAGIC1, VERSION = 0xA5, 0x5A, 1
HEADER = struct.Struct("<BBBBHHII")    # magic0 magic1 version type session length seq crc32
REPLY_PAYLOAD = struct.Struct("<BBHI")  # status state reserved next_seq
START_PAYLOAD = struct.Struct("<IHHI")  # total_size chunk_size reserved image_crc32
HEADER_SIZE = HEADER.size              # 16
REPLY_SIZE = HEADER_SIZE + REPLY_PAYLOAD.size   # 24
REPLY_FLAG = 0x80                      # reply type = request type | 0x80
CRC_FIELD = 12                         # offset of crc32 in the header

TYPE_START, TYPE_DATA, TYPE_FINISH, TYPE_ABORT, TYPE_RESET = 0x01, 0x02, 0x03, 0x04, 0x05

STATUS_OK, STATUS_OUT_OF_ORDER = 0, 4
STATUS_NAMES = ["OK", "BAD_LENGTH", "BAD_SESSION", "BAD_STATE", "OUT_OF_ORDER", "FLASH_ERROR",
                "VERIFY_FAILED", "BAD_IMAGE", "BAD_VERSION"]
STATE_NAMES = ["IDLE", "RECEIVING", "READY", "ERROR"]

# ---- Image (lpbl_layout.h, spec sec. 5) -----------------------------------------
IMAGE_SIZE = 393216                    # DOWNLOAD area = update.bin
CHUNK_SIZE = 1024
CHUNK_COUNT = IMAGE_SIZE // CHUNK_SIZE  # 384
STATUS_OFFSET = 0x5FFE0                # trailer status words: never written by the board, not in the CRC

# ---- Trailer v2 (last 256 B of the image, bootloader repo include/lpbl_trailer.h) ----
TRAILER_OFFSET = 0x5FF00
TRAILER = struct.Struct("<7I4x32s")    # magic trailer_version product_id fw_version image_size link_addr key_id sha256
TRAILER_MAGIC, TRAILER_VERSION = 0x4C50424C, 2
LINK_ADDR = 0x08020000
PRODUCT_ID = 2                         # CryoSwitch controller (firmware repo versions.json)
KEY_ID_UNSIGNED = 0xFFFFFFFF

# ---- Host behaviour --------------------------------------------------------------
# Spec sec. 6: (timeout in s, retransmissions of the identical packet)
RETRIES = {TYPE_START: (15.0, 2), TYPE_DATA: (0.5, 5), TYPE_FINISH: (2.0, 3), TYPE_RESET: (1.0, 1),
           TYPE_ABORT: (0.5, 3)}
MAX_OUT_OF_ORDER = 10          # consecutive OUT_OF_ORDER replies before giving up
VERSION_WAIT_S = 3
BOOT_WAIT_S = 60               # bootloader install + app start (measured: 8 s)
VERSION_COMMAND = b"W:2:H:0;"  # reply "FW_Ver. X.Y.Z;"
TRANSFER_PERCENT = 90          # progress: transfer 0..90 %, verify + install 90..100 %


class UpdateError(Exception):
    pass


def update_firmware(ip, port, image_path, progress=None, before_send=None):
    """Returns (version_before, version_after); raises UpdateError.
    progress(percent, message): optional. before_send(): optional, runs once the image is valid and
    the board answers, right before anything is written."""
    def report(percent, message):
        if progress:
            progress(percent, message)

    image, image_version = _load_update_image(image_path)
    addr = (ip, int(port))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        before = _read_version(sock, addr, VERSION_WAIT_S)
        if before is None:
            raise UpdateError(f"No answer from {ip}:{port} (is the board running and reachable?)")
        if before_send:
            before_send()

        report(0, f"Board firmware {before}, image {image_version}. Erasing download area (~3 s)...")
        session = _send_image(sock, addr, image, report)

        report(TRANSFER_PERCENT + 2, "Image verified. Resetting, the bootloader installs it...")
        reply = _request(sock, addr, TYPE_RESET, session)  # no reply is fine: the board may already be resetting
        if reply is not None and reply["status"] != STATUS_OK:
            _abort_and_raise(sock, addr, session, "RESET", reply)

        time.sleep(1.0)
        after = _read_version(sock, addr, BOOT_WAIT_S)
        if after is None:
            raise UpdateError(f"The board did not answer within {BOOT_WAIT_S} s after RESET. The new image may "
                              f"still be installing: wait, then check the board before retrying.")
        # The bootloader checks the signature only after RESET; if it refuses the image, the old firmware starts again.
        if _version_numbers(after) != _version_numbers(image_version):
            raise UpdateError(f"The board did not install the image: it runs firmware {after}, the image is "
                              f"{image_version}. The image may be signed for another bootloader.")
    report(100, f"Done: firmware {before} -> {after}")
    return before, after


def _version_numbers(text):
    return tuple(int(number) for number in re.findall(r"\d+", text)[:3])


def _load_update_image(path):
    """Returns (image, version). Refuses files the board would reject, before anything is erased.
    The signature itself can only be checked by the bootloader."""
    data = Path(path).read_bytes()
    if len(data) != IMAGE_SIZE:
        raise UpdateError(f"{path} is {len(data)} B, an update.bin must be exactly {IMAGE_SIZE} B")

    magic, trailer_version, product_id, fw_version, size, link_addr, key_id, sha256 = \
        TRAILER.unpack_from(data, TRAILER_OFFSET)
    if magic != TRAILER_MAGIC or link_addr != LINK_ADDR:
        raise UpdateError(f"{path} is not a Labphox update.bin")
    if trailer_version != TRAILER_VERSION:
        raise UpdateError(f"{path} has image format {trailer_version}, this updater needs format {TRAILER_VERSION}")
    if product_id != PRODUCT_ID:
        raise UpdateError(f"{path} is for another product (ID {product_id}, the CryoSwitch controller is {PRODUCT_ID})")
    if key_id == KEY_ID_UNSIGNED:
        raise UpdateError(f"{path} is not signed, the board would refuse it")
    if size > TRAILER_OFFSET or hashlib.sha256(data[:size]).digest() != sha256:
        raise UpdateError(f"{path} is damaged (checksum mismatch), download it again")
    return data, f"{fw_version >> 16}.{fw_version >> 8 & 0xFF}.{fw_version & 0xFF}"


def _packet_crc(packet):
    """CRC-32 over header bytes 0..11, then everything after the 16 B header (spec sec. 3.1)."""
    return zlib.crc32(packet[HEADER_SIZE:], zlib.crc32(packet[:CRC_FIELD]))


def _build_request(ptype, session, seq, payload=b""):
    """Header with its crc32 filled in, followed by the payload."""
    packet = HEADER.pack(MAGIC0, MAGIC1, VERSION, ptype, session, len(payload), seq, 0) + payload
    return packet[:CRC_FIELD] + struct.pack("<I", _packet_crc(packet)) + packet[CRC_FIELD + 4:]


def _parse_reply(data):
    """Return the reply fields as a dict, or None if it is not 24 B."""
    if len(data) != REPLY_SIZE:
        return None
    _, _, _, ptype, session, _, seq, crc = HEADER.unpack_from(data, 0)
    status, state, _, next_seq = REPLY_PAYLOAD.unpack_from(data, HEADER_SIZE)
    return dict(type=ptype, session=session, seq=seq, crc32=crc, status=status, state=state, next_seq=next_seq)


def _request(sock, addr, ptype, session, seq=0, payload=b""):
    """Retransmit until the matching reply arrives (spec sec. 6); None after all retries.
    Replies for another session/seq/type or with a bad CRC are ignored."""
    packet = _build_request(ptype, session, seq, payload)
    timeout_s, retries = RETRIES[ptype]
    for _ in range(retries + 1):
        sock.sendto(packet, addr)
        deadline = time.monotonic() + timeout_s
        while (left := deadline - time.monotonic()) > 0:
            sock.settimeout(left)
            try:
                data, _ = sock.recvfrom(2048)
            except socket.timeout:
                break
            except ConnectionResetError:  # Windows: ICMP port unreachable, treat as no reply
                continue
            reply = _parse_reply(data)
            if (reply and reply["type"] == ptype | REPLY_FLAG and reply["session"] == session
                    and reply["seq"] == seq and reply["crc32"] == _packet_crc(data)):
                return reply
    return None


def _read_version(sock, addr, wait_s):
    """Version via the ASCII command path, None if no answer."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        sock.sendto(VERSION_COMMAND, addr)
        sock.settimeout(1.0)
        try:
            data, _ = sock.recvfrom(2048)
        except socket.timeout:
            continue
        except ConnectionResetError:  # Windows: ICMP port unreachable (e.g. board still booting)
            time.sleep(1.0)
            continue
        text = data.split(b";")[0].decode(errors="replace")
        if text.startswith("FW_Ver."):
            return text[len("FW_Ver."):].strip()
    return None


def _abort_and_raise(sock, addr, session, what, reply):
    """ABORT withdraws a possible pending mark on the board."""
    _request(sock, addr, TYPE_ABORT, session)
    if reply is None:
        raise UpdateError(f"{what}: no reply. Nothing was installed.")
    status = _name(STATUS_NAMES, reply["status"])
    state = _name(STATE_NAMES, reply["state"])
    raise UpdateError(f"{what}: {status} (board state {state}). Nothing was installed.")


def _name(names, code):
    return names[code] if 0 <= code < len(names) else f"code {code}"


def _send_image(sock, addr, image, report):
    """START, DATA chunks, FINISH. Afterwards the board is READY with pending set."""
    session = random.randint(1, 0xFFFE)

    reply = _request(sock, addr, TYPE_START, session,
                     payload=START_PAYLOAD.pack(IMAGE_SIZE, CHUNK_SIZE, 0, zlib.crc32(image[:STATUS_OFFSET])))
    if reply is None or reply["status"] != STATUS_OK:
        _abort_and_raise(sock, addr, session, "START", reply)

    seq, out_of_order, shown = 0, 0, -1
    while True:
        while seq < CHUNK_COUNT:
            reply = _request(sock, addr, TYPE_DATA, session, seq, image[seq * CHUNK_SIZE:(seq + 1) * CHUNK_SIZE])
            if reply is None:
                _abort_and_raise(sock, addr, session, f"DATA {seq}", None)
            if reply["status"] == STATUS_OK:
                out_of_order = 0
            elif reply["status"] == STATUS_OUT_OF_ORDER and out_of_order < MAX_OUT_OF_ORDER:
                out_of_order += 1                     # board tells where to go on
            else:
                _abort_and_raise(sock, addr, session, f"DATA {seq}", reply)
            seq = reply["next_seq"]
            percent = seq * TRANSFER_PERCENT // CHUNK_COUNT
            if percent != shown:
                shown = percent
                report(percent, f"Sending image: {seq}/{CHUNK_COUNT} chunks")

        report(TRANSFER_PERCENT, "Verifying the image on the board...")
        reply = _request(sock, addr, TYPE_FINISH, session)
        if reply is not None and reply["status"] == STATUS_OK:
            return session
        if reply is not None and reply["status"] == STATUS_OUT_OF_ORDER and out_of_order < MAX_OUT_OF_ORDER:
            out_of_order += 1
            seq = reply["next_seq"]                   # chunks missing: send from there
            continue
        _abort_and_raise(sock, addr, session, "FINISH", reply)
