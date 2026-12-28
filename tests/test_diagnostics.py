import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import paths

sys.path.insert(0, str(paths.ROOT / 'launcher'))
import diagnostics  # noqa: E402


class RedactorTest(unittest.TestCase):
    def setUp(self):
        self.r = diagnostics.Redactor({r'D:\Games\DW8XL': 'DW8XL', r'D:\Games\DW8XL\UserData': 'UserData',
                                       'E:\\Dumps\\CUSA00159\\': 'voice', 'F:\\': 'game'},
                                      [('johnsmith', '<user>'), ('ab', '<user>'), ('JOHN-PC', '<computer>')])

    def test_known_folders(self):
        self.assertEqual(self.r(r'Settings: D:\Games\DW8XL\UserData\dw8xl.ini'), r'Settings: <UserData>\dw8xl.ini')
        self.assertEqual(self.r('d:/games/dw8xl/Runtime/run.py'), '<DW8XL>/Runtime/run.py')
        self.assertEqual(self.r(r'"D:\\Games\\DW8XL\\Runtime"'), r'"<DW8XL>\\Runtime"')
        self.assertEqual(self.r('Voice: 215 entries read from E:\\Dumps\\CUSA00159\nVoice: movies read from '
                                'E:\\Dumps\\CUSA00159/movie (first: 000.mp4)'),
                         'Voice: 215 entries read from <voice>\nVoice: movies read from <voice>/movie (first: 000.mp4)')
        # Another folder whose name starts the same is not that folder.
        self.assertEqual(self.r(r'D:\Games\DW8XL-old\a.txt'), '<path>/a.txt')

    def test_other_paths(self):
        self.assertEqual(self.r(r'open C:\Users\Jane Doe\Desktop\a.txt failed'), r'open <home>\Desktop\a.txt failed')
        self.assertEqual(self.r('"C:\\Users\\Jane"'), '"<home>"')
        self.assertEqual(self.r(r'at G:\Private Stuff\Jane Doe\x.cpp:12: error'), 'at <path>/x.cpp:12: error')
        self.assertEqual(self.r('/c/Users/jane/build/a.c /home/jane/a.c /d/secret/dir/b.c'),
                         '<home>/build/a.c <home>/a.c <path>/b.c')
        self.assertEqual(self.r(r'\\nas\jane\games\a.txt'), '<share>/a.txt')

    def test_names(self):
        self.assertEqual(self.r('user JohnSmith on john-pc, johnsmithson, ab'),
                         'user <user> on <computer>, johnsmithson, ab')

    def test_leaves_the_log_alone(self):
        for text in ("AvPlayer: Init(custom_io) path='app0:/movie/000.mp4'", 'Runtime: /app0 reads the update',
                     'https://github.com/a/b', 'GPU stage A: 1/2, Vulkan 1.4.341', 'mounted at /savedata0 (existing)',
                     'vk_instance.cpp:342 operator(): x'):
            self.assertEqual(self.r(text), text)


class PackageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / 'app' / 'UserData'
        self.game = self.root / 'secret-place' / 'game'
        (self.data / 'crash-logs').mkdir(parents=True)
        self.game.mkdir(parents=True)
        (self.game / 'LINKDATA.IDX').write_bytes(bytes(320))

    def tearDown(self):
        self.temp.cleanup()

    def make(self):
        config = {'game_dir': str(self.game), 'voice_dir': '', 'vsync': True}
        target = diagnostics.create(self.root / 'app', self.data, config)
        with zipfile.ZipFile(target) as z:
            return target, {n: z.read(n).decode('utf-8') for n in z.namelist()}

    def test_contents(self):
        (self.data / 'run.log').write_text(f'DW8XL PC Port v1\nread from {self.game}\n', encoding='utf-8')
        (self.data / 'dw8xl.ini').write_text('camera_steady=0\n', encoding='utf-8')
        for i in range(5):
            (self.data / 'crash-logs' / f'run-2026010{i}-000000.log').write_text(str(i), encoding='utf-8')
        (self.data / 'user' / 'savedata').mkdir(parents=True)
        (self.data / 'user' / 'savedata' / 'save.bin').write_bytes(b'save')
        target, files = self.make()
        self.assertEqual(sorted(files), ['crash-logs/run-20260102-000000.log', 'crash-logs/run-20260103-000000.log',
                                         'crash-logs/run-20260104-000000.log', 'dw8xl.ini', 'launcher.json',
                                         'run.log', 'summary.txt'])
        self.assertEqual(files['run.log'], 'DW8XL PC Port v1\nread from <game>\n')
        self.assertEqual(json.loads(files['launcher.json']), {'game_dir': '<game>', 'voice_dir': '', 'vsync': True})
        self.assertIn('Last run: DW8XL PC Port v1', files['summary.txt'])
        self.assertIn('LINKDATA.IDX: 320 bytes', files['summary.txt'])
        self.assertIn('<voice>: not set', files['summary.txt'])
        self.assertIn('build.log: none', files['summary.txt'])
        self.assertNotIn('secret-place', ''.join(files.values()))
        self.assertEqual([p.name for p in target.parent.iterdir()], [target.name])

    def test_nothing_there_yet(self):
        _, files = self.make()
        self.assertEqual(sorted(files), ['launcher.json', 'summary.txt'])
        self.assertIn('Last run: no log', files['summary.txt'])

    def test_long_log(self):
        line = f'x {self.game}\n'.encode()
        count = (diagnostics.HEAD_BYTES + diagnostics.TAIL_BYTES) // len(line) + 5000
        (self.data / 'run.log').write_bytes(b'first\n' + line * count + b'last\n')
        _, files = self.make()
        self.assertTrue(files['run.log'].startswith('first\n') and files['run.log'].endswith('last\n'))
        self.assertIn('bytes left out', files['run.log'])
        self.assertNotIn('secret-place', files['run.log'])


if __name__ == '__main__':
    unittest.main()
