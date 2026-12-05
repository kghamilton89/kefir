"""Read native dependency commands without requiring Apple developer tools.

Layouts follow Apple's mach-o/loader.h and mach-o/fat.h. This is a bounded
metadata reader, not a loader: malformed commands and embedded loader overrides
are rejected before a runtime is installed or executed.
"""
import struct

THIN = {bytes.fromhex(k): v for k, v in {
    'cefaedfe': ('<', 28), 'feedface': ('>', 28),
    'cffaedfe': ('<', 32), 'feedfacf': ('>', 32),
}.items()}
FAT = {bytes.fromhex(k): v for k, v in {
    'cafebabe': ('>', 20), 'bebafeca': ('<', 20),
    'cafebabf': ('>', 32), 'bfbafeca': ('<', 32),
}.items()}
MAGIC = THIN.keys() | FAT.keys()
DYLIB = {0xc, 0x18, 0x1f, 0x20, 0x23}


def thin_commands(data):
    try:
        endian, header = THIN[data[:4]]
    except KeyError:
        raise ValueError('Unrecognized Mach-O slice') from None
    if len(data) < header:
        raise ValueError('Truncated Mach-O header')
    count, size = struct.unpack_from(endian + 'II', data, 16)
    end = header + size
    if count > 65536 or count * 8 > size or end > len(data):
        raise ValueError('Invalid Mach-O command table')
    position = header
    libraries, rpaths = [], []
    for _ in range(count):
        if position + 8 > end:
            raise ValueError('Truncated Mach-O command')
        command, length = struct.unpack_from(endian + 'II', data, position)
        if length < 8 or length % (8 if header == 32 else 4) or position + length > end:
            raise ValueError('Invalid Mach-O command size')
        kind = command & 0x7fffffff
        if kind == 0x27:
            raise ValueError('Runtime binary embeds a dynamic-loader environment override')
        if kind in DYLIB or kind == 0x1c:
            minimum = 24 if kind in DYLIB else 12
            if length < minimum:
                raise ValueError('Truncated native dependency command')
            offset, = struct.unpack_from(endian + 'I', data, position + 8)
            if not minimum <= offset < length:
                raise ValueError('Invalid native dependency string offset')
            raw = data[position + offset:position + length]
            if b'\0' not in raw:
                raise ValueError('Unterminated native dependency string')
            try:
                value = raw.split(b'\0', 1)[0].decode('utf-8')
            except UnicodeDecodeError:
                raise ValueError('Invalid native dependency encoding') from None
            if not value:
                raise ValueError('Empty native dependency')
            (libraries if kind in DYLIB else rpaths).append(value)
        position += length
    if position != end:
        raise ValueError('Mach-O command count does not match table size')
    return libraries, rpaths


def load_commands(data):
    """Return libraries and rpaths from a thin or universal Mach-O image."""
    if data[:4] in THIN:
        return thin_commands(data)
    if data[:4] not in FAT or len(data) < 8:
        raise ValueError('Unrecognized Mach-O image')
    endian, record = FAT[data[:4]]
    count, = struct.unpack_from(endian + 'I', data, 4)
    table_end = 8 + count * record
    if not 1 <= count <= 32 or table_end > len(data):
        raise ValueError('Invalid universal Mach-O table')
    ranges, libraries, rpaths = [], [], []
    for index in range(count):
        offset, size = struct.unpack_from(endian + ('II' if record == 20 else 'QQ'),
                                          data, 8 + index * record + 8)
        end = offset + size
        if offset < table_end or not size or end > len(data):
            raise ValueError('Universal Mach-O slice escapes file')
        if any(offset < previous_end and end > previous_start for previous_start, previous_end in ranges):
            raise ValueError('Overlapping universal Mach-O slices')
        ranges.append((offset, end))
        deps, paths = thin_commands(data[offset:end])
        libraries.extend(deps)
        rpaths.extend(paths)
    return libraries, rpaths
