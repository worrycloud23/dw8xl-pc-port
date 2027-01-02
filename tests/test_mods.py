from paths import ROOT
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock
import zipfile

spec = importlib.util.spec_from_file_location('bbmods', ROOT / 'scripts/modding/mods.py')
mods = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mods)


class ModTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()  # the long name: build_overlay resolves the game folder
        self.game = self.root / 'CUSA00243'
        self.assets = self.game / 'dvdroot_ps4' / 'data'
        self.assets.mkdir(parents=True)
        (self.game / 'eboot.bin').write_bytes(b'original executable')
        (self.assets / 'a.wad').write_bytes(b'original')
        (self.assets / 'b.wad').write_bytes(b'untouched')
        self.moddir = self.root / 'mods'

    def mod(self, name, contents=b'mod', file='a.wad'):
        root = self.moddir / name
        folder = root / 'dvdroot_ps4' / 'data'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / file).write_bytes(contents)
        return root

    def test_merge_replacement_new_file_and_directory_listing(self):
        a = self.mod('A')
        self.mod('A', b'new', 'new.wad')
        result = mods.build_overlay(self.game, self.root / 'out', [('A', a)])
        folder = result / 'dvdroot_ps4' / 'data'
        self.assertEqual((folder / 'a.wad').read_bytes(), b'mod')
        self.assertEqual((folder / 'b.wad').read_bytes(), b'untouched')
        self.assertEqual((folder / 'new.wad').read_bytes(), b'new')
        self.assertEqual({p.name for p in folder.iterdir()}, {'a.wad', 'b.wad', 'new.wad'})
        self.assertEqual((self.assets / 'a.wad').read_bytes(), b'original')
        self.assertFalse((self.assets / 'new.wad').exists())
        self.assertEqual((result / 'eboot.bin').read_bytes(), b'original executable')

    def test_a_network_share_without_symlinks_or_junctions_still_overlays(self):
        # A network share (SMB) refuses symlinks and junctions alike; only hard links work.
        # The overlay must still merge the mod and leave the game folder untouched.
        a = self.mod('A')
        self.mod('A', b'new', 'new.wad')
        def create_junction(src, dst):  # CreateJunction creates the dir, then refuses the reparse point
            Path(dst).mkdir()
            raise PermissionError(5, 'Access is denied')
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(Path, 'symlink_to', side_effect=PermissionError(5, 'Access is denied')))
            stack.enter_context(mock.patch.object(mods, 'WINDOWS', True))
            stack.enter_context(mock.patch.dict(sys.modules, {'_winapi': types.SimpleNamespace(CreateJunction=create_junction)}))
            result = mods.build_overlay(self.game, self.root / 'out', [('A', a)])
        folder = result / 'dvdroot_ps4' / 'data'
        self.assertEqual((folder / 'a.wad').read_bytes(), b'mod')
        self.assertEqual((folder / 'b.wad').read_bytes(), b'untouched')
        self.assertEqual((folder / 'new.wad').read_bytes(), b'new')
        self.assertEqual((self.assets / 'a.wad').read_bytes(), b'original')  # the game folder is untouched

    def test_last_mod_wins_and_reordering_changes_winner(self):
        a, b = self.mod('A', b'A'), self.mod('B', b'B')
        for layers, winner in [([('A', a), ('B', b)], b'B'), ([('B', b), ('A', a)], b'A')]:
            result = mods.build_overlay(self.game, self.root / 'out', layers)
            self.assertEqual((result / 'dvdroot_ps4/data/a.wad').read_bytes(), winner)

    def test_selection_disable_and_new_mod(self):
        for name in ['C', 'B', 'A']:
            self.mod(name)
        config = self.root / 'mods.json'
        config.write_text(json.dumps({'order': ['B', 'A', 'deleted'], 'disabled': ['A']}))
        self.assertEqual(mods.selected(self.moddir, config), ['B', 'C'])

    PATCH = '<Patch><Metadata Name="Resolution Patch - 3440x1440" AppVer="01.02"><PatchList/></Metadata></Patch>'

    def patch_mod(self, name, files=('mine.xml',), wrapper=None):
        folder = self.moddir / name / (wrapper or '') / 'patches'
        folder.mkdir(parents=True, exist_ok=True)
        for file in files:
            (folder / file).write_text(self.PATCH)
        return self.moddir / name

    def test_a_mod_with_only_patches_is_a_mod_and_replaces_no_file(self):
        folder = self.patch_mod('Only patches')
        self.mod('Files')
        self.assertEqual(mods.discover(self.moddir), ['Files', 'Only patches'])
        self.assertEqual(list(mods.mod_files(folder)), [])
        result = mods.build_overlay(self.game, self.root / 'out', [('Only patches', folder)])
        self.assertEqual(result, self.game)  # nothing to link

    def test_patch_files_of_a_mod_and_its_wrapper_folder(self):
        self.patch_mod('A', ('b.xml', 'a.xml', 'notes.txt'))
        self.patch_mod('Wrapped', wrapper='Wrapped v1')
        self.assertEqual([f.name for f in mods.patch_files(self.moddir / 'A')], ['a.xml', 'b.xml'])
        self.assertEqual([f.name for f in mods.patch_files(self.moddir / 'Wrapped')], ['mine.xml'])
        self.assertEqual(mods.patch_files(self.root / 'missing'), [])

    def test_enabled_patch_files_follow_the_selection(self):
        self.patch_mod('A')
        self.patch_mod('B', ('b.xml',))
        self.mod('Files only')
        config = self.root / 'mods.json'
        config.write_text(json.dumps({'order': ['B', 'A'], 'disabled': []}))
        names = lambda enabled=True: [f.parent.parent.name + '/' + f.name
                                      for f in mods.enabled_patch_files(self.moddir, config, enabled)]
        self.assertEqual(names(), ['B/b.xml', 'A/mine.xml'])  # load order
        config.write_text(json.dumps({'order': ['B', 'A'], 'disabled': ['B']}))
        self.assertEqual(names(), ['A/mine.xml'])
        self.assertEqual(names(False), [])  # "Load mods" off

    def make_zip(self, name, entries):
        """<mods>/<name>.zip with {path: bytes}; returns its path."""
        self.moddir.mkdir(exist_ok=True)
        path = self.moddir / f'{name}.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            for member, data in entries.items():
                archive.writestr(member, data)
        return path

    def test_a_zip_in_the_mods_folder_is_unpacked_and_is_a_mod(self):
        self.make_zip('Ultra', {'patches/u.xml': self.PATCH, 'README.md': 'hello'})
        self.make_zip('Assets', {'dvdroot_ps4/data/a.wad': b'zipped'})
        self.assertEqual(mods.discover(self.moddir), ['Assets', 'Ultra'])
        self.assertEqual([f.name for f in mods.patch_files(self.moddir / 'Ultra')], ['u.xml'])
        result = mods.build_overlay(self.game, self.root / 'out', [('Assets', self.moddir / 'Assets')])
        self.assertEqual((result / 'dvdroot_ps4/data/a.wad').read_bytes(), b'zipped')
        self.assertTrue((self.moddir / 'Ultra' / mods.ZIP_STAMP).is_file())
        self.assertTrue((self.moddir / 'Ultra.zip').is_file())  # the zip stays

    def test_a_zip_with_a_folder_around_the_mod(self):
        self.make_zip('Wrapped', {'Wrapped v1/patches/u.xml': self.PATCH})
        self.assertEqual(mods.discover(self.moddir), ['Wrapped'])
        self.assertEqual([f.name for f in mods.patch_files(self.moddir / 'Wrapped')], ['u.xml'])

    def test_a_changed_zip_is_unpacked_again_without_leftovers(self):
        zip_path = self.make_zip('Ultra', {'patches/old.xml': self.PATCH})
        mods.discover(self.moddir)
        self.assertTrue((self.moddir / 'Ultra/patches/old.xml').is_file())
        zip_path.unlink()
        self.make_zip('Ultra', {'patches/new.xml': self.PATCH, 'extra.txt': 'x'})
        os.utime(zip_path, (1, 1))  # another time stamp, whatever the file system's resolution
        mods.discover(self.moddir)
        self.assertEqual([f.name for f in mods.patch_files(self.moddir / 'Ultra')], ['new.xml'])
        self.assertFalse((self.moddir / 'Ultra/patches/old.xml').exists())

    def test_a_folder_the_user_made_is_never_replaced_by_a_zip(self):
        self.patch_mod('Ultra', ('mine.xml',))
        self.make_zip('Ultra', {'patches/zipped.xml': self.PATCH})
        mods.discover(self.moddir)
        self.assertEqual([f.name for f in mods.patch_files(self.moddir / 'Ultra')], ['mine.xml'])
        self.assertFalse((self.moddir / 'Ultra' / mods.ZIP_STAMP).exists())

    def test_unsafe_zips_are_refused(self):
        outside = self.root / 'evil.txt'
        self.make_zip('Slip', {'../evil.txt': 'x', 'patches/u.xml': self.PATCH})
        self.make_zip('Absolute', {'/abs.txt': 'x', 'patches/u.xml': self.PATCH})
        self.make_zip('Drive', {'C:/drive.txt': 'x', 'patches/u.xml': self.PATCH})
        link = self.moddir / 'Link.zip'
        with zipfile.ZipFile(link, 'w') as archive:
            info = zipfile.ZipInfo('patches/u.xml')
            info.external_attr = (0o120777 << 16)  # a symbolic link
            archive.writestr(info, 'target')
        self.assertEqual(mods.discover(self.moddir), [])
        for name in ('Slip', 'Absolute', 'Drive', 'Link'):
            self.assertFalse((self.moddir / name).exists(), name)
        self.assertFalse(outside.exists())

    def test_a_zip_that_is_not_a_mod_or_not_a_zip_is_skipped(self):
        self.make_zip('Notes', {'readme.txt': 'nothing to load'})
        (self.moddir / 'Broken.zip').write_bytes(b'not a zip')
        self.assertEqual(mods.discover(self.moddir), [])
        self.assertFalse((self.moddir / 'Broken').exists())

    def test_nested_drive_and_alternate_stream_paths_are_refused(self):
        for member in ('wrapper/E:/outside.txt', 'wrapper/E:outside.txt',
                       'wrapper\\E:\\outside.txt', 'patches/u.xml:stream'):
            with self.subTest(member=member):
                path = self.make_zip('Unsafe', {'patches/u.xml': self.PATCH, member: 'unsafe'})
                with zipfile.ZipFile(path) as archive:
                    with self.assertRaisesRegex(ValueError, 'unsafe path'):
                        mods.zip_members(archive)

    def test_windows_normalized_traversal_paths_are_refused(self):
        for member in ('patches/.. /outside.txt', 'patches/.../outside.txt',
                       'patches/..\\outside.txt'):
            with self.subTest(member=member):
                path = self.make_zip('Unsafe', {member: 'unsafe'})
                with zipfile.ZipFile(path) as archive:
                    with self.assertRaisesRegex(ValueError, 'unsafe path'):
                        mods.zip_members(archive)

    def test_unsafe_zip_is_refused_before_any_member_is_extracted(self):
        self.make_zip('Unsafe', {'patches/u.xml': self.PATCH, 'wrapper/E:/outside.txt': 'unsafe'})
        with mock.patch.object(zipfile.ZipFile, 'open', side_effect=AssertionError('extraction started')):
            self.assertEqual(mods.unpack_zips(self.moddir), [])
        self.assertFalse((self.moddir / 'Unsafe').exists())

    def test_unresolvable_zip_target_does_not_stop_other_mods(self):
        self.make_zip('Broken', {'patches/u.xml': self.PATCH})
        self.make_zip('Good', {'patches/u.xml': self.PATCH})
        resolve = Path.resolve
        for error in (OSError('unreadable target'), RuntimeError('symlink loop')):
            with self.subTest(error=type(error).__name__):
                def resolve_target(path, *args, **kwargs):
                    if path == self.moddir / 'Broken':
                        raise error
                    return resolve(path, *args, **kwargs)
                with mock.patch.object(Path, 'resolve', autospec=True, side_effect=resolve_target):
                    mods.unpack_zips(self.moddir)
                self.assertTrue((self.moddir / 'Good/patches/u.xml').is_file())
                self.assertFalse((self.moddir / 'Broken').exists())

    def test_no_mod_returns_original_game(self):
        self.assertEqual(mods.build_overlay(self.game, self.root / 'out', []), self.game)
        self.assertFalse((self.root / 'out').exists())

    def test_directory_conflict_does_not_modify_base(self):
        a = self.mod('A')
        (a / 'dvdroot_ps4/data/a.wad').unlink()
        nested = a / 'dvdroot_ps4/data/b.wad'
        nested.mkdir()
        (nested / 'child').write_bytes(b'bad')
        with self.assertRaises(ValueError):
            mods.build_overlay(self.game, self.root / 'out', [('A', a)])
        self.assertEqual((self.assets / 'b.wad').read_bytes(), b'untouched')
        self.assertEqual(list((self.root / 'out').iterdir()), [])

    def test_mod_symlinks_rejected(self):
        a = self.mod('A')
        link = a / 'dvdroot_ps4/escape'
        try:
            link.symlink_to(self.assets, target_is_directory=True)
        except OSError:
            if os.name != 'nt':
                raise
            # Without the symlink privilege a junction is the fallback, so it must be
            # rejected just like a symlink (os.walk follows junctions too).
            import _winapi
            _winapi.CreateJunction(str(self.assets), str(link))
        with self.assertRaises(ValueError):
            mods.build_overlay(self.game, self.root / 'out', [('A', a)])

    def test_executable_replacement_rejected(self):
        a = self.mod('A')
        (a / 'eboot.bin').write_bytes(b'unsupported')
        with self.assertRaises(ValueError):
            mods.build_overlay(self.game, self.root / 'out', [('A', a)])

    def test_shadps4_sibling_folder_and_global_disable(self):
        legacy = Path(str(self.game) + '-mods')
        folder = legacy / 'dvdroot_ps4/data'
        folder.mkdir(parents=True)
        (folder / 'a.wad').write_bytes(b'legacy')
        for enabled, expected in [('1', b'legacy'), ('0', b'original')]:
            result = subprocess.run([sys.executable, str(ROOT / 'scripts/modding/mods.py'), str(self.game),
                '--out', str(self.root / 'out'), '--mods-dir', str(self.moddir), '--enabled', enabled],
                capture_output=True, text=True, check=True)
            self.assertEqual((Path(result.stdout.strip()) / 'dvdroot_ps4/data/a.wad').read_bytes(), expected)

    def test_app0_wrapped_mod_discovered(self):
        self.moddir.mkdir()
        (self.moddir / 'Wrapped/app0/dvdroot_ps4').mkdir(parents=True)
        self.assertEqual(mods.discover(self.moddir), ['Wrapped'])

    def test_other_case_replaces_the_game_file(self):
        root = self.moddir / 'Upper'
        (root / 'DVDROOT_PS4/Data').mkdir(parents=True)
        (root / 'DVDROOT_PS4/Data/A.wad').write_bytes(b'upper')
        result = mods.build_overlay(self.game, self.root / 'out', [('Upper', root)])
        folder = result / 'dvdroot_ps4/data'
        self.assertEqual((folder / 'a.wad').read_bytes(), b'upper')
        self.assertEqual({p.name for p in folder.iterdir()}, {'a.wad', 'b.wad'})
        self.assertEqual({p.name for p in result.iterdir()}, {'dvdroot_ps4', 'eboot.bin'})

    def test_wrapped_layouts(self):
        layouts = {'Archive': 'Archive v1.2/dvdroot_ps4/data', 'Nested': 'Nested/app0/dvdroot_ps4/data'}
        for name, path in layouts.items():
            folder = self.moddir / name / path
            folder.mkdir(parents=True)
            (folder / 'a.wad').write_bytes(name.encode())
        (self.moddir / 'Archive/readme.txt').write_text('notes')
        (self.moddir / 'Junk/stuff').mkdir(parents=True)
        self.assertEqual(mods.discover(self.moddir), ['Archive', 'Nested'])
        for name in layouts:
            with self.subTest(name=name):
                result = mods.build_overlay(self.game, self.root / 'out',
                                            [(name, self.moddir / name)])
                self.assertEqual((result / 'dvdroot_ps4/data/a.wad').read_bytes(), name.encode())

    def test_invalid_profile_fails(self):
        self.mod('A')
        config = self.root / 'mods.json'
        config.write_text('{"disabled":"A"}')
        with self.assertRaises(ValueError):
            mods.selected(self.moddir, config)

    @unittest.skipIf(os.name == 'nt', 'the fake probe is a shebang script')
    def test_run_uses_overlay_propagates_exit_and_cleans_view(self):
        self.mod('A')
        # run.py with the game preparation scripts stubbed out: the fake game is not a SELF.
        port = self.root / 'port'
        shutil.copytree(ROOT / 'scripts', port / 'scripts')
        shutil.copy(ROOT / 'run.py', port / 'run.py')
        (port / 'scripts' / 'binary').mkdir(parents=True, exist_ok=True)
        for name in ('prepare', 'link_libc', 'link_modules', 'content_profile'):
            (port / 'scripts' / 'binary' / f'{name}.py').write_text('')
        probe = self.root / 'probe'
        probe.write_text(f'#!{sys.executable}\nimport json,sys,os\nfrom pathlib import Path\n'
            'game=Path(sys.argv[sys.argv.index("--app0")+1])\n'
            'Path(os.environ["SANCTUARY_DATA_DIR"],"mounted.json").write_text(json.dumps({\n'
            '"path":str(game),"content":(game/"dvdroot_ps4/data/a.wad").read_text()}))\n'
            'sys.exit(7)\n')
        probe.chmod(0o755)
        env = dict(os.environ, SANCTUARY_PROBE=str(probe),
            SANCTUARY_DATA_DIR=str(self.root), SANCTUARY_GAME_DIR=str(self.game),
            SANCTUARY_MODS_DIR=str(self.moddir), SANCTUARY_MODS_ENABLED='1', SANCTUARY_MODS_CONFIG=str(self.root/'mods.json'))
        result = subprocess.run([sys.executable, 'run.py'], cwd=port, env=env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 7, result.stderr)
        mounted = json.loads((self.root / 'mounted.json').read_text())
        self.assertEqual(mounted['content'], 'mod')
        self.assertFalse(Path(mounted['path']).exists())
        self.assertEqual((self.assets/'a.wad').read_bytes(), b'original')


class CpkDataLayout(unittest.TestCase):
    """A game that keeps its data in CPKs and Data at the game root, with no dvdroot_ps4 folder
    (#473, #574): mods may replace files in both folders."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.game = self.root / 'CUSA00243'
        for folder in ('Data/UI', 'CPKs', 'sce_sys'):
            (self.game / folder).mkdir(parents=True)
        (self.game / 'eboot.bin').write_bytes(b'original executable')
        (self.game / 'Data/UI/Menu.dat').write_bytes(b'original ui')
        (self.game / 'CPKs/ptBR_Sound.cpk').write_bytes(b'original voice')
        self.moddir = self.root / 'mods'

    def mod(self, name, path, contents=b'mod'):
        file = self.moddir / name / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(contents)
        return self.moddir / name

    def overlay(self, *names):
        return mods.build_overlay(self.game, self.root / 'out', [(n, self.moddir / n) for n in names])

    def test_cpks_and_data_folders_replace_game_files(self):
        self.mod('UI', 'data/ui/menu.dat', b'mod ui')
        self.mod('UI', 'cpks/ptBR_Sound.cpk', b'mod voice')
        (self.moddir / 'UI' / 'readme.txt').write_text('ignored')
        self.assertEqual(mods.discover(self.moddir), ['UI'])
        view = self.overlay('UI')
        self.assertEqual((view / 'Data/UI/Menu.dat').read_bytes(), b'mod ui')
        self.assertEqual((view / 'CPKs/ptBR_Sound.cpk').read_bytes(), b'mod voice')
        self.assertFalse((view / 'readme.txt').exists())
        self.assertEqual((self.game / 'Data/UI/Menu.dat').read_bytes(), b'original ui')

    def test_dvdroot_prefix_is_dropped_when_the_game_has_none(self):
        self.mod('Voice', 'dvdroot_ps4/CPKs/ptBR_Sound.cpk', b'mod voice')
        with mock.patch('sys.stderr') as log:
            view = self.overlay('Voice')
        self.assertEqual((view / 'CPKs/ptBR_Sound.cpk').read_bytes(), b'mod voice')
        self.assertFalse((view / 'dvdroot_ps4').exists())
        self.assertIn('1 game files replaced, 0 added', ''.join(c.args[0] for c in log.write.call_args_list))

    def test_wrapper_folder_around_data(self):
        self.mod('Pack', 'Pack v1.0/Data/UI/Menu.dat', b'wrapped')
        self.assertEqual(mods.discover(self.moddir), ['Pack'])
        self.assertEqual((self.overlay('Pack') / 'Data/UI/Menu.dat').read_bytes(), b'wrapped')

    def test_system_files_are_refused_with_or_without_the_prefix(self):
        self.mod('Bad', 'Data/UI/Menu.dat')
        self.mod('Bad', 'sce_sys/param.sfo')
        self.mod('Sneaky', 'dvdroot_ps4/eboot.bin')
        for name in ('Bad', 'Sneaky'):
            with self.assertRaises(ValueError):
                self.overlay(name)
        self.assertEqual((self.game / 'eboot.bin').read_bytes(), b'original executable')

    def test_conflicts_match_across_layouts(self):
        self.mod('A', 'Data/UI/Menu.dat')
        self.mod('B', 'dvdroot_ps4/Data/UI/Menu.dat')
        self.assertEqual(mods.conflicts(self.moddir, ['A', 'B']), [('Data/UI/Menu.dat', ['A', 'B'])])

    def test_region_folders_are_used_for_discovery_and_overlay(self):
        original = self.game / 'JAPANESE/text.wad'
        original.parent.mkdir()
        original.write_bytes(b'original')
        self.mod('JP', 'Pack/app0/japanese/text.wad', b'translated')
        self.assertEqual(mods.discover(self.moddir, self.game), ['JP'])
        view = self.overlay('JP')
        self.assertEqual((view / 'JAPANESE/text.wad').read_bytes(), b'translated')
        self.assertEqual(original.read_bytes(), b'original')

    def test_region_folders_do_not_leak_to_another_game(self):
        (self.game / 'JAPANESE').mkdir()
        self.mod('JP', 'JAPANESE/text.wad')
        self.assertEqual(mods.discover(self.moddir, self.game), ['JP'])
        other = self.root / 'other'
        other.mkdir()
        self.assertEqual(mods.discover(self.moddir, other), [])
        self.assertEqual(mods.discover(self.moddir), [])

    def test_region_mods_keep_metadata_conflicts_and_selection(self):
        (self.game / 'JAPANESE').mkdir()
        for name in ('A', 'B'):
            self.mod(name, 'JAPANESE/text.wad')
        self.assertEqual(mods.selected(self.moddir, None, self.game), ['A', 'B'])
        self.assertEqual(mods.conflicts(self.moddir, ['A', 'B'], self.game),
                         [('JAPANESE/text.wad', ['A', 'B'])])
        self.assertEqual(len(list(mods.mod_files(self.moddir / 'A', self.game))), 1)

    def test_learning_game_folders_does_not_allow_system_replacements(self):
        for folder in ('sce_sys', 'sce_module', 'eboot.bin'):
            mod = self.mod('Bad', folder + '/payload')
            self.assertEqual(mods.discover(self.moddir, self.game), [])
            with self.assertRaises(ValueError):
                mods.build_overlay(self.game, self.root / 'out', [('Bad', mod)])
            shutil.rmtree(mod)


class ModInfo(unittest.TestCase):
    """What the launcher's Mods page shows for a mod: mod.json, else the readme and an image."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.mod = Path(self.temp.name) / 'Gold Armor'
        (self.mod / 'Data').mkdir(parents=True)
        (self.mod / 'Data' / 'Hero.dat').write_bytes(b'x')

    def test_mod_json_fields(self):
        (self.mod / 'mod.json').write_text(json.dumps({
            'name': 'Golden Barbarian Armor', 'author': 'someone', 'version': '1.2',
            'description': 'Golden armor.', 'url': 'https://example.com/mod'}), encoding='utf-8')
        info = mods.mod_info(self.mod)
        self.assertEqual((info['name'], info['author'], info['version'], info['description'], info['url']),
                         ('Golden Barbarian Armor', 'someone', '1.2', 'Golden armor.', 'https://example.com/mod'))
        self.assertIsNone(info['image'])

    def test_without_mod_json_the_folder_name_and_readme_are_used(self):
        (self.mod / 'Readme.txt').write_text('\n  First line.\nSecond line.\n\n' + 'x' * 900, encoding='utf-8')
        info = mods.mod_info(self.mod)
        self.assertEqual(info['name'], 'Gold Armor')
        self.assertTrue(info['description'].startswith('First line.\nSecond line.'))
        self.assertLessEqual(len(info['description']), 400)
        self.assertEqual((info['author'], info['version'], info['url']), ('', '', ''))

    def test_invalid_mod_json_falls_back(self):
        (self.mod / 'mod.json').write_text('{not json', encoding='utf-8')
        self.assertEqual(mods.mod_info(self.mod)['name'], 'Gold Armor')
        (self.mod / 'mod.json').write_text('["a list"]', encoding='utf-8')
        self.assertEqual(mods.mod_info(self.mod)['name'], 'Gold Armor')

    def test_only_web_links_are_kept(self):
        (self.mod / 'mod.json').write_text(json.dumps({'url': 'file:///C:/Windows/system32'}), encoding='utf-8')
        self.assertEqual(mods.mod_info(self.mod)['url'], '')

    def test_preview_image_wins_over_other_images(self):
        for name in ('a.jpg', 'screenshot.png', 'Preview.PNG'):
            (self.mod / name).write_bytes(b'img')
        self.assertEqual(mods.mod_info(self.mod)['image'].name, 'Preview.PNG')
        (self.mod / 'Preview.PNG').unlink()
        self.assertEqual(mods.mod_info(self.mod)['image'].name, 'screenshot.png')
        (self.mod / 'screenshot.png').unlink()
        self.assertEqual(mods.mod_info(self.mod)['image'].name, 'a.jpg')

    def test_metadata_inside_a_wrapper_folder(self):
        wrapper = Path(self.temp.name) / 'Pack'
        (wrapper / 'Pack v1' / 'Data').mkdir(parents=True)
        (wrapper / 'Pack v1' / 'Data' / 'Menu.dat').write_bytes(b'x')
        (wrapper / 'Pack v1' / 'mod.json').write_text(json.dumps({'name': 'Wrapped'}), encoding='utf-8')
        (wrapper / 'Pack v1' / 'cover.jpg').write_bytes(b'img')
        self.assertEqual(mods.discover(Path(self.temp.name)), ['Gold Armor', 'Pack'])
        info = mods.mod_info(wrapper)
        self.assertEqual((info['name'], info['image'].name), ('Wrapped', 'cover.jpg'))

    def test_mod_json_beside_the_wrapper_folder_keeps_the_mod(self):
        wrapper = Path(self.temp.name) / 'Outer'
        (wrapper / 'Outer v2' / 'Data').mkdir(parents=True)
        (wrapper / 'Outer v2' / 'Data' / 'Menu.dat').write_bytes(b'x')
        (wrapper / 'mod.json').write_text(json.dumps({'name': 'Outer Mod'}), encoding='utf-8')
        self.assertIn('Outer', mods.discover(Path(self.temp.name)))
        self.assertEqual(mods.mod_info(wrapper)['name'], 'Outer Mod')


class ModSettingsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bundled = self.root / 'bundled'
        self.mods_dir = self.root / 'mods'
        self.config = self.root / 'mods.json'

    def tearDown(self):
        self.temp.cleanup()

    def _make_sample_mod(self, parent, name='sample-mod'):
        folder = parent / name
        (folder / 'patches').mkdir(parents=True)
        (folder / 'mod.json').write_text(json.dumps({
            'id': name,
            'name': 'Sample Mod',
            'settings': [
                {'key': 'budget', 'type': 'int', 'min': 60, 'max': 200, 'step': 10, 'default': 150},
                {'key': 'flag', 'type': 'bool', 'default': True},
                {'key': 'mode', 'type': 'choice', 'choices': ['a', 'b'], 'default': 'a'},
                {'key': 'ui_only', 'type': 'int', 'min': 1, 'max': 5, 'default': 2},
            ],
        }), encoding='utf-8')
        (folder / 'patches' / 'sample.xml').write_text(
            '<Patch><Metadata Name="Sample" Params="budget flag" AppVer="01.00" isEnabled="true">'
            '<PatchList><Line Type="bytes" Address="0x400000" Value="{param:budget:u32}"/></PatchList>'
            '</Metadata></Patch>',
            encoding='utf-8',
        )
        return folder

    def test_schema_coercion_and_config_preservation(self):
        folder = self._make_sample_mod(self.mods_dir)
        schema = mods.mod_settings_schema(folder)
        self.assertEqual([s['key'] for s in schema], ['budget', 'flag', 'mode', 'ui_only'])
        self.assertEqual(mods.mod_summary(folder)['settings'], 4)
        eff = mods.effective_mod_settings(folder, {'budget': 999, 'flag': '0', 'mode': 'bad'})
        self.assertEqual(eff, {'budget': 200, 'flag': False, 'mode': 'a', 'ui_only': 2})
        mods.save_mod_settings(self.config, 'sample-mod', eff)
        mods.save_config(self.config, ['sample-mod'], [], {'x': 'sample-mod'})
        self.assertEqual(mods.read_mod_settings(self.config)['sample-mod'], eff)
        # Only keys declared in sample.xml are emitted; ui_only and mode stay out.
        self.assertEqual(
            mods.enabled_patch_params(self.mods_dir, self.config, True),
            {'budget': '200', 'flag': '0'},
        )
        # Disabled mod emits no patch params.
        mods.save_config(self.config, ['sample-mod'], ['sample-mod'])
        self.assertEqual(mods.enabled_patch_params(self.mods_dir, self.config, True), {})
        # save_config preserves settings & seeded.
        raw = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertIn('settings', raw)

    def test_seed_bundled_mods_once_and_disabled(self):
        self._make_sample_mod(self.bundled, 'soldier-demo')
        added = mods.seed_bundled_mods(self.bundled, self.mods_dir, self.config)
        self.assertEqual(added, ['soldier-demo'])
        self.assertTrue((self.mods_dir / 'soldier-demo').is_dir())
        order, disabled, _ = mods.read_config(self.config)
        self.assertIn('soldier-demo', disabled)
        # Deleting the mod does not re-seed it.
        shutil.rmtree(self.mods_dir / 'soldier-demo')
        self.assertEqual(mods.seed_bundled_mods(self.bundled, self.mods_dir, self.config), [])
        self.assertFalse((self.mods_dir / 'soldier-demo').exists())

    def test_real_soldier_crowd_spawn_mod_compiles_on_both_eboots(self):
        import patches
        repo_root = Path(__file__).resolve().parent.parent
        bundled_mods = repo_root / 'mods'
        mod_dir = bundled_mods / 'soldier-crowd-spawn'
        self.assertTrue(mod_dir.is_dir())
        # Seed and enable the real mod in temp dir.
        mods.seed_bundled_mods(bundled_mods, self.mods_dir, self.config)
        mods.save_config(self.config, ['soldier-crowd-spawn'], [])
        params = mods.enabled_patch_params(self.mods_dir, self.config, True)
        self.assertEqual(set(params), {'soldier_budget', 'tier_close', 'tier_mid', 'tier_far',
                                       'no_thinning', 'spawn_per_frame'})
        xml_files = mods.enabled_patch_files(self.mods_dir, self.config, True)
        defaults = patches.default_enabled(xml_files, '01.00')
        self.assertEqual(defaults, ['Soldier Crowd', 'Soldier Spawn Rate'])
        merged = patches.merge_patch_files(repo_root / 'patches' / 'DW8XL.xml', xml_files, self.root / 'merged.xml')
        for label, rel in (('1.00', 'out/eboot.elf'), ('1.04', 'out/re104/eboot104.elf')):
            elf_path = repo_root / rel
            if not elf_path.is_file():
                continue
            elf_bytes = elf_path.read_bytes()
            skipped = []
            writes = patches.compile_patches(
                merged, defaults, '01.00', patches.eboot_segments(elf_bytes),
                patches.eboot_image(elf_bytes), skipped, patches.cave_regions(elf_bytes),
                params=params,
            )
            self.assertEqual(skipped, [], f'Skipped on {label}: {skipped}')
            self.assertEqual(len(writes), 10, f'Unexpected write count on {label}')

    def test_parameterised_mod_patch_survives_restrict_to_available(self):
        import graphics_options
        import patches
        repo_root = Path(__file__).resolve().parents[1]
        bundled_mods = repo_root / 'mods'
        mods.seed_bundled_mods(bundled_mods, self.mods_dir, self.config)
        mods.save_config(self.config, ['soldier-crowd-spawn'], [])
        params = mods.enabled_patch_params(self.mods_dir, self.config, True)
        xml_files = mods.enabled_patch_files(self.mods_dir, self.config, True)
        defaults = patches.default_enabled(xml_files, '01.00')
        merged = patches.merge_patch_files(repo_root / 'patches' / 'DW8XL.xml', xml_files, self.root / 'merged.xml')

        # Without parameterised_available(), both patches were falsely dropped.
        plain_avail = patches.available_patches(merged, '01.00')
        self.assertEqual(graphics_options.restrict_to_available(defaults, plain_avail), [])

        # With parameterised_available(), both patches survive and stay intact through with_values().
        full_avail = plain_avail | patches.parameterised_available(merged, '01.00', params)
        kept = graphics_options.restrict_to_available(defaults, full_avail)
        self.assertEqual(kept, ['Soldier Crowd', 'Soldier Spawn Rate'])
        run_names, _vals, _chosen = graphics_options.with_values(kept, patches.preset_choices(merged, '01.00'))
        self.assertEqual(run_names, ['Soldier Crowd', 'Soldier Spawn Rate'])

    def test_mod_settings_presets_coercion_and_validation(self):
        import mod_tool
        folder = self.mods_dir / 'preset-mod'
        folder.mkdir(parents=True)
        (folder / 'mod.json').write_text(json.dumps({
            'id': 'preset-mod',
            'name': 'Preset Mod',
            'settings': [
                {'key': 'budget', 'type': 'int', 'min': 60, 'max': 200, 'default': 120},
                {'key': 'fast', 'type': 'bool', 'default': False},
            ],
            'presets': [
                {
                    'id': 'clamped',
                    'label': '极高',
                    'label_en': 'Ultra',
                    'values': {'budget': 999, 'fast': 'yes', 'ignored_key': 1},
                },
                {'label': '   ', 'values': {'budget': 100}},
                {'label': '空值', 'values': {'unknown_only': 1}},
            ],
        }), encoding='utf-8')
        presets = mods.mod_settings_presets(folder)
        self.assertEqual(len(presets), 1)
        self.assertEqual(presets[0]['id'], 'clamped')
        self.assertEqual(presets[0]['label_en'], 'Ultra')
        self.assertEqual(presets[0]['values'], {'budget': 200, 'fast': True})

        errors, warnings = [], []
        mod_tool._validate_mod_json(folder, json.loads((folder / 'mod.json').read_text(encoding='utf-8')),
                                    errors, warnings)
        self.assertTrue(any('ignored_key' in e for e in errors))
        self.assertTrue(any('missing non-empty "label"' in e for e in errors))
        self.assertTrue(any('unknown_only' in e for e in errors))

        # Warning when presets declared without settings.
        errors, warnings = [], []
        mod_tool._validate_mod_json(folder, {'presets': [{'label': 'A', 'values': {'x': 1}}]}, errors, warnings)
        self.assertTrue(any('without "settings"' in w for w in warnings))
        self.assertTrue(any("unknown setting key 'x'" in e for e in errors))

    def test_real_soldier_crowd_spawn_mod_validates_with_presets(self):
        import mod_tool
        repo_root = Path(__file__).resolve().parents[1]
        mod_dir = repo_root / 'mods' / 'soldier-crowd-spawn'
        presets = mods.mod_settings_presets(mod_dir)
        self.assertEqual([p['id'] for p in presets], ['light', 'balanced', 'max'])
        report = mod_tool._validate_folder(mod_dir)
        self.assertTrue(report['ok'], report['errors'])
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['warnings'], [])

    def test_declared_conflicts_detected_and_deduped(self):
        a = self.mods_dir / 'mod-a'
        b = self.mods_dir / 'mod-b'
        (a / 'patches').mkdir(parents=True)
        (b / 'patches').mkdir(parents=True)
        (a / 'mod.json').write_text(json.dumps({'id': 'alpha', 'name': 'A', 'conflicts': ['beta']}), encoding='utf-8')
        (b / 'mod.json').write_text(json.dumps({'id': 'beta', 'name': 'B', 'conflicts': ['alpha']}), encoding='utf-8')
        issues = mods.dependency_issues(self.mods_dir, ['mod-a', 'mod-b'])
        self.assertEqual(issues['declared_conflicts'], [('mod-a', 'mod-b')])

    def test_png_texture_support_conflict_normalization_and_validation(self):
        import mod_tool
        from PIL import Image
        mod_png = self.mods_dir / 'png-mod'
        tex_dir = mod_png / 'textures'
        tex_dir.mkdir(parents=True)
        png_path = tex_dir / '0123456789abcdef.png'
        Image.new('RGBA', (8, 8), (200, 40, 20, 255)).save(png_path)
        self.assertEqual([p.name for p in mods.texture_files(mod_png)], ['0123456789abcdef.png'])

        mod_dds = self.mods_dir / 'dds-mod'
        (mod_dds / 'textures').mkdir(parents=True)
        (mod_dds / 'textures' / '0123456789abcdef.dds').write_bytes(b'DDS ' + b'\x00' * 124)
        # PNG and DDS with same hash collide cleanly.
        found = mods.conflicts(self.mods_dir, ['mod_missing', 'dds-mod', 'png-mod'])
        self.assertEqual(found, [('textures/0123456789abcdef.dds', ['dds-mod', 'png-mod'])])

        # prepare_texture_packs encodes the winning PNG to a valid DX9 DDS and caches it.
        out_dir = self.root / 'tex_out'
        dirs = mods.prepare_texture_packs(self.mods_dir, ['dds-mod', 'png-mod'], out_dir)
        self.assertEqual(dirs[-1], out_dir)
        encoded = out_dir / '0123456789abcdef.dds'
        self.assertTrue(encoded.is_file())
        raw = encoded.read_bytes()
        self.assertEqual(raw[:4], b'DDS ')
        self.assertEqual(raw[84:88], b'DXT5')
        cache_files = list((self.root / 'png-dds-cache').glob('*.dds'))
        self.assertEqual(len(cache_files), 1)
        mtime_before = cache_files[0].stat().st_mtime_ns
        mods.prepare_texture_packs(self.mods_dir, ['dds-mod', 'png-mod'], out_dir)
        self.assertEqual(cache_files[0].stat().st_mtime_ns, mtime_before)

        # Validation passes for valid 8x8 PNG and rejects non-multiple-of-4 PNG.
        report = mod_tool._validate_folder(mod_png)
        self.assertTrue(report['ok'], report['errors'])
        bad_png = tex_dir / 'fedcba9876543210.png'
        Image.new('RGBA', (6, 6), (0, 0, 0, 255)).save(bad_png)
        bad_report = mod_tool._validate_folder(mod_png)
        self.assertFalse(bad_report['ok'])
        self.assertTrue(any('multiples of 4' in e for e in bad_report['errors']))

    def test_addcont_discovery_conflicts_and_materialization(self):
        import mod_tool
        m1 = self.mods_dir / 'dlc-a'
        m2 = self.mods_dir / 'dlc-b'
        label = 'MYMODDLC00000001'
        for mod_root, payload in ((m1, b'from-a'), (m2, b'from-b')):
            info_dir = mod_root / 'addcont' / label / 'USRDIR' / 'DLC' / 'INFO'
            info_dir.mkdir(parents=True)
            (info_dir / '000001.bin').write_bytes(payload)
        self.assertEqual(mods.discover(self.mods_dir), ['dlc-a', 'dlc-b'])
        self.assertEqual(mods.mod_summary(m1)['addcont'], 1)
        self.assertEqual(mods.conflicts(self.mods_dir, ['dlc-a', 'dlc-b']),
                         [(f'addcont/{label}', ['dlc-a', 'dlc-b'])])
        out_ac = self.root / 'mod-addcont'
        count, out_dir = mods.prepare_addcont_dir(
            self.mods_dir, ['dlc-a', 'dlc-b'], out_ac,
            winners={f'addcont/{label.casefold()}': 'dlc-a'},
        )
        self.assertEqual(count, 1)
        self.assertEqual(out_dir, out_ac)
        self.assertEqual((out_ac / label / 'USRDIR' / 'DLC' / 'INFO' / '000001.bin').read_bytes(), b'from-a')
        report = mod_tool._validate_folder(m1)
        self.assertTrue(report['ok'], report['errors'])
        self.assertEqual(report['warnings'], [])

    def test_table_patches_conflict_free_merge_overlap_and_expect(self):
        import mod_tool
        import struct
        # Build a synthetic uncompressed LINKDATA1.IDX/.BIN with 1 slot of 32 bytes.
        gd = self.root / 'GameData'
        gd.mkdir()
        base_slot = bytearray(range(32))
        (gd / 'LINKDATA1.BIN').write_bytes(base_slot)
        (gd / 'LINKDATA1.IDX').write_bytes(struct.pack('<QQQQ', 0, len(base_slot), len(base_slot), 0))

        m1 = self.mods_dir / 'tbl-a'
        m2 = self.mods_dir / 'tbl-b'
        (m1 / 'tables').mkdir(parents=True)
        (m2 / 'tables').mkdir(parents=True)
        # Disjoint writes: m1 edits offset 0 (u32), m2 edits offset 8 (u16).
        (m1 / 'tables' / 'LINKDATA1_0_a.json').write_text(json.dumps({
            'writes': [{'offset': '0x0', 'type': 'u32', 'value': 0x11223344, 'expect': 0x03020100}],
        }), encoding='utf-8')
        (m2 / 'tables' / 'LINKDATA1_0_b.json').write_text(json.dumps({
            'pack': 'LINKDATA1',
            'slot': 0,
            'writes': [
                {'offset': 8, 'type': 'u16', 'value': 0xBEEF},
                # Wrong expect guard must be skipped safely without crashing or corrupting offset 16.
                {'offset': 16, 'type': 'u16', 'value': 0xDEAD, 'expect': 0x0000},
            ],
        }), encoding='utf-8')
        self.assertEqual(mods.discover(self.mods_dir), ['tbl-a', 'tbl-b'])
        self.assertEqual(mods.mod_summary(m1)['tables'], 1)
        # Zero conflicts for disjoint offsets on the same slot!
        self.assertEqual(mods.conflicts(self.mods_dir, ['tbl-a', 'tbl-b']), [])
        manifest = self.root / 'linkdata-mods.txt'
        table_out = self.root / 'mod-tables'
        count, overrides = mods.write_linkdata_manifest(
            self.mods_dir, ['tbl-a', 'tbl-b'], manifest, game_dir=gd, table_out_dir=table_out,
        )
        self.assertEqual(count, 1)
        merged = Path(overrides[(1, 0)][3]).read_bytes()
        self.assertEqual(struct.unpack_from('<I', merged, 0)[0], 0x11223344)
        self.assertEqual(struct.unpack_from('<H', merged, 8)[0], 0xBEEF)
        self.assertEqual(merged[16:18], bytes(base_slot[16:18]))  # expect mismatch skipped

        # Overlapping write triggers conflict and respects winner selection.
        (m2 / 'tables' / 'LINKDATA1_0_ov.json').write_text(json.dumps({
            'pack': 'LINKDATA1', 'slot': 0,
            'writes': [{'offset': 2, 'type': 'u16', 'value': 0xAAAA}],
        }), encoding='utf-8')
        ov_conflicts = mods.conflicts(self.mods_dir, ['tbl-a', 'tbl-b'])
        self.assertEqual(ov_conflicts, [('table/LINKDATA1/0@0x2', ['tbl-a', 'tbl-b'])])
        count, overrides = mods.write_linkdata_manifest(
            self.mods_dir, ['tbl-a', 'tbl-b'], manifest,
            winners={'table/linkdata1/0@0x2': 'tbl-a'},
            game_dir=gd, table_out_dir=table_out,
        )
        self.assertEqual(count, 1)
        merged_win = Path(overrides[(1, 0)][3]).read_bytes()
        self.assertEqual(struct.unpack_from('<I', merged_win, 0)[0], 0x11223344)

        # Validation passes for m1 and warns on m2's expect mismatch against GameData.
        r1 = mod_tool._validate_folder(m1, gd)
        self.assertTrue(r1['ok'], r1['errors'])
        r2 = mod_tool._validate_folder(m2, gd)
        self.assertTrue(r2['ok'], r2['errors'])
        self.assertTrue(any('expect bytes mismatch' in w for w in r2['warnings']))
