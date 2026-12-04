import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from kefir import runtime_bundle as runtime


class RuntimeBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.archive = self.root/'runtime.tar.gz'
        self.destination = self.root/'extracted'

    def archive_with(self, members):
        with tarfile.open(self.archive, 'w:gz') as archive:
            for name, kind, contents in members:
                item = tarfile.TarInfo(name)
                item.type = kind
                if kind == tarfile.REGTYPE:
                    item.size = len(contents)
                    item.mode = 0o7777
                    archive.addfile(item, io.BytesIO(contents))
                else:
                    item.linkname = contents
                    archive.addfile(item)

    def test_extract_internal_symlink_and_strip_special_modes(self):
        self.archive_with([('python/bin/python3.14',tarfile.REGTYPE,b'test'),
                           ('python/bin/python3',tarfile.SYMTYPE,'python3.14')])
        tree = runtime.extract(self.archive, self.destination)
        self.assertEqual((tree/'bin/python3').read_bytes(),b'test')
        self.assertEqual((tree/'bin/python3.14').stat().st_mode & 0o7777,0o755)

    def test_archive_escape_special_files_and_duplicates_rejected(self):
        bad = [ [('python/../../escape',tarfile.REGTYPE,b'x')],
                [('/python/escape',tarfile.REGTYPE,b'x')],
                [('python/fifo',tarfile.FIFOTYPE,'')],
                [('python/file',tarfile.LNKTYPE,'/etc/passwd')],
                [('python/link',tarfile.SYMTYPE,'../../outside')],
                [('python/link',tarfile.SYMTYPE,'/etc')],
                [('python/link',tarfile.SYMTYPE,'bin'),('python/link/file',tarfile.REGTYPE,b'x')],
                [('python/file',tarfile.REGTYPE,b'x'),('python/file',tarfile.REGTYPE,b'y')]]
        for members in bad:
            with self.subTest(members=members):
                self.archive_with(members)
                with self.assertRaises(ValueError):
                    runtime.extract(self.archive,self.destination)
                self.assertFalse(self.destination.exists())

    def test_checksum_failure_does_not_extract(self):
        self.archive.write_bytes(b'wrong')
        with self.assertRaises(ValueError):
            runtime.stage(self.archive,self.destination)
        self.assertFalse(self.destination.exists())

    def test_system_dependency_cannot_escape_with_dot_dot(self):
        self.assertFalse(runtime.system_library('/usr/lib/../../opt/homebrew/lib/evil.dylib'))
        with self.assertRaises(ValueError):
            runtime.resolve_reference('/usr/lib/../../opt/homebrew/lib/evil.dylib', self.root/'bin/python', self.root/'bin/python', self.root)

    def test_external_and_unresolved_rpaths_rejected(self):
        for dependency in ('/opt/homebrew/lib/libbad.dylib','@rpath/libmissing.dylib','librelative.dylib'):
            with self.assertRaises(ValueError):
                runtime.resolve_reference(dependency,self.root/'bin/python',self.root/'bin/python',self.root)

    def test_internal_loader_reference(self):
        (self.root/'bin').mkdir()
        (self.root/'lib').mkdir()
        library=self.root/'lib/libpython.dylib'
        library.touch()
        resolved=runtime.resolve_reference('@loader_path/../lib/libpython.dylib',self.root/'bin/python',self.root/'bin/python',self.root)
        self.assertEqual(resolved,str(library.resolve()))

    def test_load_command_parser_ignores_library_identity(self):
        text='''cmd LC_ID_DYLIB
name @rpath/identity.dylib (offset 24)
cmd LC_LOAD_DYLIB
name /usr/lib/libSystem.B.dylib (offset 24)
cmd LC_RPATH
path @loader_path/../lib (offset 12)
'''
        self.assertEqual(runtime.load_commands(text),(['/usr/lib/libSystem.B.dylib'],['@loader_path/../lib']))
        with self.assertRaises(ValueError):
            runtime.load_commands('cmd LC_DYLD_ENVIRONMENT\nname DYLD_LIBRARY_PATH=/bad (offset 12)')

    def test_download_scheme_and_credentials_are_restricted(self):
        for url in ('file:///etc/passwd','http://example.com/a','ftp://example.com/a','https://user:secret@example.com/a','https:///missing'):
            with self.assertRaises(ValueError):runtime.require_https(url)
        self.assertEqual(runtime.require_https('https://example.com/a'),'https://example.com/a')

    def test_redirect_cannot_downgrade_or_open_local_files(self):
        handler=runtime.HTTPSRedirectHandler()
        request=runtime.urllib.request.Request('https://example.com/a')
        for url in ('http://example.com/b','file:///etc/passwd'):
            with self.assertRaises(ValueError):handler.redirect_request(request,None,302,'Found',{},url)
        redirected=handler.redirect_request(request,None,302,'Found',{},'https://cdn.example.com/b')
        self.assertEqual(redirected.full_url,'https://cdn.example.com/b')

    def test_download_as_root_is_refused(self):
        with patch.object(runtime.os,'geteuid',return_value=0), patch.object(runtime.urllib.request,'urlopen') as network:
            with self.assertRaises(ValueError):
                runtime.download(self.archive)
            network.assert_not_called()
