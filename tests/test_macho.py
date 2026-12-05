import struct
import unittest
from kefir.macho import load_commands


def command(kind, value, endian='<'):
    base = 24 if (kind & 0x7fffffff) in (0xc, 0xd, 0x18, 0x1f, 0x20, 0x23) else 12
    body = struct.pack(endian+'I', base) + b'\0'*(base-12) + value + b'\0'
    body += b'\0' * (-(len(body)+8) % 8)
    return struct.pack(endian+'II',kind,len(body)+8)+body


def thin(commands, endian='<', bits=64):
    header = struct.pack(endian+'7I',0xfeedfacf if bits==64 else 0xfeedface,0,0,2,
                         len(commands),sum(map(len,commands)),0)
    return header + (b'\0'*4 if bits==64 else b'') + b''.join(commands)


class MachOTests(unittest.TestCase):
    def test_dependencies_rpaths_and_identity_for_all_thin_encodings(self):
        for endian in ('<','>'):
            for bits in (32,64):
                data=thin([command(0xd,b'identity',endian),command(0xc,b'/usr/lib/libSystem.B.dylib',endian),
                           command(0x8000001c,b'@loader_path/../lib',endian)],endian,bits)
                self.assertEqual(load_commands(data),(['/usr/lib/libSystem.B.dylib'],['@loader_path/../lib']))

    def test_all_dependency_variants_and_environment_override(self):
        for kind in (0xc,0x80000018,0x8000001f,0x20,0x80000023):
            self.assertEqual(load_commands(thin([command(kind,b'/usr/lib/a')])),(['/usr/lib/a'],[]))
        with self.assertRaisesRegex(ValueError,'override'):
            load_commands(thin([command(0x27,b'DYLD_LIBRARY_PATH=/bad')]))

    def test_malformed_headers_sizes_strings_and_counts_rejected(self):
        valid=thin([command(0xc,b'/usr/lib/a')])
        bad=[b'',valid[:20],valid[:-1]]
        for offset,value in ((16,65537),(20,0),(36,0),(36,9),(40,8),(40,999)):
            data=bytearray(valid);struct.pack_into('<I',data,offset,value);bad.append(bytes(data))
        bad.append(valid[:56]+b'x'*(len(valid)-56))
        bad.append(thin([command(0xc,b'\xff')]))
        for data in bad:
            with self.subTest(data=data),self.assertRaises(ValueError):load_commands(data)

    def test_universal_slices_and_bounds(self):
        image=thin([command(0xc,b'/usr/lib/a')])
        for endian in ('<','>'):
            for wide in (False,True):
                size=32 if wide else 20
                header=struct.pack(endian+'II',0xcafebabf if wide else 0xcafebabe,1)
                entry=struct.pack(endian+('IIQQII' if wide else 'IIIII'),0,0,8+size,len(image),0,*([0] if wide else []))
                self.assertEqual(load_commands(header+entry+image),(['/usr/lib/a'],[]))
                with self.assertRaises(ValueError):load_commands(header+entry+image[:-1])
        # Slices must not overlap each other or the architecture table.
        header=struct.pack('>II',0xcafebabe,2)
        entry=struct.pack('>IIIII',0,0,48,len(image),0)
        with self.assertRaisesRegex(ValueError,'Overlapping'):load_commands(header+entry+entry+image)
        with self.assertRaises(ValueError):load_commands(struct.pack('>II',0xcafebabe,33))
