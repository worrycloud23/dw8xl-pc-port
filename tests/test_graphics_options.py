import json
import re
import tempfile
import unittest
from pathlib import Path

import paths  # noqa: F401 (puts scripts/ on sys.path)
import graphics_options as g
import patches


class GraphicsOptionsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ini = Path(self.temp.name) / 'dw8xl.ini'
        self.state = Path(self.temp.name) / 'state.json'

    def tearDown(self):
        self.temp.cleanup()

    def test_defaults_and_invalid_values(self):
        self.ini.write_text(
            'render_resolution=8K\nengine_fps=90\nstale_readback=yes\n',
            encoding='utf-8',
        )
        options, reverted = g.prepare(self.ini, self.state)
        self.assertFalse(reverted)
        self.assertEqual(
            options,
            {
                'render_resolution': 'native',
                'engine_fps': '120',
                'deferred_readback': '1',
                'stale_readback': '1',
                'async_shaders': '1',
            },
        )

    def test_corrupt_state_file_preserves_current_settings(self):
        self.ini.write_text(
            'render_resolution=1440p\nengine_fps=240\n',
            encoding='utf-8',
        )
        self.state.write_text('{invalid json', encoding='utf-8')

        options, reverted = g.prepare(self.ini, self.state)

        self.assertFalse(reverted)
        self.assertEqual(options['render_resolution'], '1440p')
        self.assertEqual(options['engine_fps'], '240')

    def test_corrupt_state_file_preserves_current_settings(self):
        self.ini.write_text('render_resolution=1440p\nengine_fps=240\n', encoding='utf-8')
        self.state.write_text('{invalid json', encoding='utf-8')

        options, reverted = g.prepare(self.ini, self.state)

        self.assertFalse(reverted)
        self.assertEqual(options['render_resolution'], '1440p')
        self.assertEqual(options['engine_fps'], '240')

    def test_write_keys_keeps_other_lines(self):
        self.ini.write_text(
            '# comment\nshow_fps=1\nengine_fps=60\n',
            encoding='utf-8',
        )
        g.write_keys(self.ini, {'engine_fps': '240', 'vsync': '0'})
        self.assertEqual(
            self.ini.read_text(encoding='utf-8'),
            '# comment\nshow_fps=1\nengine_fps=240\nvsync=0\n',
        )

    def test_unconfirmed_restart_is_tried_once_then_reverted(self):
        self.ini.write_text(
            'render_resolution=1440p\nengine_fps=120\n',
            encoding='utf-8',
        )
        good, _ = g.prepare(self.ini, self.state)
        g.write_keys(
            self.ini,
            {
                'render_resolution': '4K',
                'engine_fps': '240',
                'restart_unconfirmed': '1',
            },
        )

        tried, reverted = g.prepare(self.ini, self.state)
        self.assertFalse(reverted)
        self.assertEqual(
            (tried['render_resolution'], tried['engine_fps']),
            ('4K', '240'),
        )

        back, reverted = g.prepare(self.ini, self.state)
        self.assertTrue(reverted)
        self.assertEqual(back, good)

        ini = g.read_ini(self.ini)
        self.assertEqual(
            (ini['render_resolution'], ini['restart_unconfirmed']),
            ('1440p', '0'),
        )

    def test_confirmed_restart_becomes_the_last_good(self):
        g.prepare(self.ini, self.state)
        g.write_keys(
            self.ini,
            {'engine_fps': '240', 'restart_unconfirmed': '1'},
        )
        g.prepare(self.ini, self.state)
        g.write_keys(self.ini, {'restart_unconfirmed': '0'})
        g.prepare(self.ini, self.state)

        self.assertEqual(
            json.loads(self.state.read_text())['last_good']['engine_fps'],
            '240',
        )

    def test_second_restart_in_one_session_is_not_reverted(self):
        self.ini.write_text('stale_readback=1\n', encoding='utf-8')
        g.prepare(self.ini, self.state)
        # First restart: tried, then the game confirms it (ini only).
        g.write_keys(self.ini, {'engine_fps': '240', 'restart_unconfirmed': '1'})
        g.prepare(self.ini, self.state)
        g.write_keys(self.ini, {'restart_unconfirmed': '0'})
        # In that session another change and restart.
        g.write_keys(self.ini, {'stale_readback': '0', 'restart_unconfirmed': '1'})
        options, reverted = g.prepare(self.ini, self.state)
        self.assertFalse(reverted)
        self.assertEqual((options['stale_readback'], options['engine_fps']), ('0', '240'))
        self.assertEqual(json.loads(self.state.read_text())['last_good']['engine_fps'], '240')

    def test_patch_names(self):
        launcher = [
            'Bug Fix - Texture Corruption Fix',
            'Frame Rate Patch - 120 FPS',
            'Skip Any Video With X Button',
        ]
        options = g.startup_options(
            {'render_resolution': '1440p', 'engine_fps': '240'}
        )
        self.assertEqual(
            g.patch_names(launcher, options),
            [
                'Skip Any Video With X Button',
                'Resolution Patch - 1440p',
                'Frame Rate Patch - 240 FPS',
            ],
        )

        native = g.startup_options({'engine_fps': '60'})
        self.assertEqual(
            g.patch_names(
                ['Resolution Patch - 4K', 'Skip Any Video With X Button'],
                native,
            ),
            ['Skip Any Video With X Button'],  # native: no resolution patch, no texture fix added
        )

    def test_resolution_labels_show_the_size_and_aspect_ratio(self):
        self.assertEqual(g.resolution_label('native'), 'Native · 1920 × 1080 · 16:9')
        self.assertEqual(g.resolution_label('480p'), '480p · 854 × 480 · 16:9')
        self.assertEqual(g.resolution_label('900p'), '900p · 1600 × 900 · 16:9')
        self.assertEqual(g.resolution_label('3440x1440'), '3440 × 1440 · 21:9 (beta)')
        self.assertEqual(g.resolution_label('5120x1440'), '5120 × 1440 · 32:9 (beta)')
        self.assertEqual(g.resolution_label('2560x1600'), '2560 × 1600 · 16:10 (beta)')
        self.assertEqual(g.resolution_label('1280x800'), '1280 × 800 · 16:10')  # the Steam Deck's screen, tested
        self.assertEqual(g.resolution_label('1280x960'), '1280 × 960 · 4:3')
        self.assertEqual(g.resolution_label('1920x1440'), '1920 × 1440 · 4:3 (beta)')
        self.assertEqual(g.resolution_label('3840x1080'), '3840 × 1080 · 32:9')  # a mod's size, not beta
        self.assertEqual(g.resolution_label('1600x1200'), '1600 × 1200 · 4:3')
        self.assertEqual(g.resolution_label('custom'), 'custom')
        # Every ultrawide and 16:10 size is beta; the 16:9 ones are not.
        self.assertEqual([r for r in g.RESOLUTIONS if g.resolution_label(r).endswith('(beta)')],
                         list(g.BETA_RESOLUTIONS))

    def test_resolutions_of_enabled_mods(self):
        # A mod's "Resolution Patch - <size>" is a render resolution only while its mod is on.
        self.assertEqual(g.resolutions(), g.RESOLUTIONS)
        self.assertEqual(g.resolutions(['3840x1080', '4K']), g.RESOLUTIONS + ('3840x1080',))
        # Without its mod a size is still a free render size when custom_resolution accepts it (run.py
        # applies it where the game has the parameterised Resolution Patch); an odd one is native.
        ini = {'render_resolution': '3840x1080', 'engine_fps': '60'}
        self.assertEqual(g.startup_options(ini)['render_resolution'], '3840x1080')
        self.assertEqual(g.startup_options({'render_resolution': '3841x1080'})['render_resolution'], 'native')
        options = g.startup_options(ini, ['3840x1080'])
        self.assertEqual(options['render_resolution'], '3840x1080')
        self.assertEqual(g.patch_names(['Bug Fix - Texture Corruption Fix'], options), ['Resolution Patch - 3840x1080'])

    def test_a_confirmed_mod_resolution_is_restored_while_its_mod_is_on(self):
        with tempfile.TemporaryDirectory() as folder:
            ini, state = Path(folder) / 'dw8xl.ini', Path(folder) / 'state.json'
            g.write_keys(ini, {'render_resolution': '3840x1080', 'engine_fps': '60'})
            tried, _ = g.prepare(ini, state, ['3840x1080'])
            self.assertEqual(tried['render_resolution'], '3840x1080')
            g.write_keys(ini, {'render_resolution': '4K', 'restart_unconfirmed': '1'})
            self.assertEqual(g.prepare(ini, state, ['3840x1080'])[0]['render_resolution'], '4K')  # attempt
            options, reverted = g.prepare(ini, state, ['3840x1080'])  # the restart never confirmed
            self.assertTrue(reverted)
            self.assertEqual(options['render_resolution'], '3840x1080')

    def test_engine_rate_100_for_100hz_displays(self):
        self.assertIn(100, g.ENGINE_FPS)
        options = g.startup_options({'render_resolution': 'native', 'engine_fps': '100'})
        self.assertEqual(options['engine_fps'], '100')
        self.assertEqual(g.patch_names(['Bug Fix - Texture Corruption Fix'], options),
                         ['Bug Fix - Texture Corruption Fix', 'Frame Rate Patch - 100 FPS'])
        self.assertEqual(g.startup_options({'engine_fps': '90'})['engine_fps'], '120')  # not a choice: the default

    def test_applied_engine_fps(self):
        self.assertEqual(
            g.applied_engine_fps(
                ['Skip Any Video With X Button', 'Frame Rate Patch - 240 FPS']
            ),
            240,
        )
        self.assertEqual(
            g.applied_engine_fps(['Frame Rate Patch - 120 FPS']),
            120,
        )
        self.assertEqual(
            g.applied_engine_fps(['Frame Rate Patch - 100 FPS']),
            100,
        )
        self.assertEqual(
            g.applied_engine_fps(['Bug Fix - Texture Corruption Fix']),
            60,
        )
        self.assertEqual(g.applied_engine_fps([]), 60)

    def test_environment(self):
        env = g.environment(
            g.startup_options({'stale_readback': '0'})
        )
        self.assertEqual(
            env,
            {
                'SANCTUARY_DEFERRED_READBACK': '1',
                'SANCTUARY_STALE_READBACK': '0',
                'SANCTUARY_ASYNC_SHADERS': '1',
            },
        )


class FreeValuesTest(unittest.TestCase):
    """Any sane render size in dw8xl.ini or --set: the parameterised Resolution Patch (and Camera
    Distance) take values worked out by the same formulas as the presets."""

    XML = Path(__file__).resolve().parent.parent / 'patches' / 'DW8XL.xml'

    def test_custom_resolution_limits(self):
        self.assertEqual(g.custom_resolution('1700x956'), (1700, 956))
        self.assertEqual(g.custom_resolution('7680x4320'), (7680, 4320))
        for bad in ('1701x956', '1700x957', '638x360', '640x358', '7682x4320', '1000x2000', '5000x1000',
                    'native', '1440p', 'x', '1700x', '1700x956x2', '-1700x956', ' 1700x956', None):
            self.assertIsNone(g.custom_resolution(bad), bad)

    def test_free_size(self):
        presets = patches.preset_choices(self.XML, '01.00')
        names, values, chosen_as = g.with_values(['Resolution Patch - 1700x956'], presets)
        self.assertEqual(names, ['Resolution Patch'])
        self.assertEqual(values['render_width'], '1700')
        self.assertEqual(values['render_height'], '956')
        self.assertEqual(values['camera_aspect'], '0')  # 1.778: 16:9
        self.assertEqual(values['small_fonts'], '1')
        self.assertEqual(values['big_heap'], '1')
        # Near 16:9 but not it: the camera gets its own ratio.
        self.assertEqual(g.resolution_values('1800x1000')['camera_aspect'], '1')
        # Every resolution preset still gets its size from the same formula.
        for preset, (patch, preset_values) in presets.items():
            if patch == g.RESOLUTION_PATCH:
                computed = g.with_values([preset], presets)[1]
                self.assertEqual((computed['render_width'], computed['render_height']),
                                 (preset_values['render_width'], preset_values['render_height']), preset)
        self.assertEqual(g.free_value_names(['Resolution Patch - 1700x956', 'Resolution Patch - 1701x956',
                                             'Resolution Patch - 1440p'], presets),
                         {'Resolution Patch - 1700x956'})
        # A file without the parameterised patch (another game's) offers no free size.
        self.assertEqual(g.free_value_names(['Resolution Patch - 1700x956', 'Camera Distance - 133%'], {}), set())

    def test_free_camera_distance(self):
        presets = patches.preset_choices(self.XML, '01.00')
        names, values, chosen_as = g.with_values(['Camera Distance - 133%'], presets)
        self.assertEqual(names, ['Camera Distance'])
        self.assertEqual(sorted(values), ['camera_far', 'camera_near'])
        self.assertEqual(chosen_as, {'Camera Distance': 'Camera Distance - 133%'})
        # 100% is the game's own distance: no patch.
        self.assertEqual(g.camera_distance_names([], {'camera_distance': '100'}), [])
        self.assertEqual(g.camera_distance_names([], {'camera_distance': '125'}), ['Camera Distance - 125%'])

    def test_steady_camera(self):
        name = g.STEADY_CAMERA_PATCH
        self.assertIn(name, patches.available_patches(self.XML, '01.00'))
        self.assertEqual(g.steady_camera_names(['A'], {}), ['A', name])
        self.assertEqual(g.steady_camera_names(['A', name], {'camera_steady': '1'}), ['A', name])
        self.assertEqual(g.steady_camera_names(['A', name], {'camera_steady': '0'}), ['A'])

    def test_fire_shadow(self):
        name = g.FIRE_SHADOW_PATCH
        self.assertIn(name, patches.available_patches(self.XML, '01.00'))
        self.assertEqual(g.fire_shadow_names(['A'], {}), ['A', name])
        self.assertEqual(g.fire_shadow_names(['A', name], {'fire_shadow_fix': '1'}), ['A', name])
        self.assertEqual(g.fire_shadow_names(['A', name], {'fire_shadow_fix': '0'}), ['A'])

    def test_soldiers(self):
        available = patches.available_patches(self.XML, '01.00')
        for key, patch, choices in (('soldier_detail', g.SOLDIER_DETAIL_PATCH, g.SOLDIER_DETAILS),
                                    ('soldier_shadow', g.SOLDIER_SHADOW_PATCH, g.SOLDIER_SHADOWS)):
            for percent in choices:
                name = f'{patch} - {percent}%'
                self.assertIn(name, available)
                self.assertEqual(g.soldier_names(['A', name], {key: percent}), ['A', name])
            for ini in ({}, {key: '100'}, {key: '600'}, {key: 'x'}):
                self.assertEqual(g.soldier_names(['A', f'{patch} - 150%'], ini), ['A'])
        self.assertEqual(g.soldier_names([], {'soldier_detail': '300', 'soldier_shadow': '150'}),
                         ['Soldier Detail - 300%', 'Soldier Shadow Distance - 150%'])


class WindowSizeTest(unittest.TestCase):
    def test_the_game_knows_the_launcher_sizes(self):
        """gpu/shim/sanctuary_graphics.h ResolutionSizes, which sizes the window, matches SIZES."""
        header = (paths.ROOT / 'gpu' / 'shim' / 'sanctuary_graphics.h').read_text(encoding='utf-8')
        found = {name: (int(w), int(h)) for name, w, h in re.findall(r'\{"(\w+)", \{(\d+), (\d+)\}\}', header)}
        self.assertEqual(found, g.SIZES)



class AspectRatioTest(unittest.TestCase):
    """The launcher's Aspect ratio filter: the render resolutions of one aspect ratio."""

    def test_aspect_of_a_resolution(self):
        self.assertEqual([g.aspect_of(r) for r in ('native', '720p', '1360x768', '1280x800', '3440x1440',
                                                   '5120x1440', '1280x960', '5120x2160')],
                         ['16:9', '16:9', '16:9', '16:10', '21:9', '32:9', '4:3', '21:9'])
        self.assertEqual(g.aspect_of('1280x1024'), '5:4')  # a mod's size outside the named ones

    def test_aspects_in_a_fixed_order_with_the_others_last(self):
        self.assertEqual(g.aspects(g.RESOLUTIONS), ['16:9', '16:10', '21:9', '32:9', '4:3'])
        self.assertEqual(g.aspects(g.resolutions(('1280x1024',))), ['16:9', '16:10', '21:9', '32:9', '4:3', '5:4'])

    def test_resolutions_of_an_aspect_smallest_first_native_on_top(self):
        self.assertEqual(g.resolutions_for('16:9', g.RESOLUTIONS),
                         ['native', '480p', '720p', '1360x768', '900p', '1440p', '1800p', '4K'])
        self.assertEqual(g.resolutions_for('16:10', g.RESOLUTIONS), ['1280x800', '1440x900', '1920x1200', '2560x1600'])
        self.assertEqual(g.resolutions_for('4:3', g.RESOLUTIONS),
                         ['1280x960', '1440x1080', '1920x1440', '2048x1536', '2560x1920'])

    def test_switching_aspect_keeps_the_closest_size(self):
        self.assertEqual(g.closest_resolution('16:10', '1440p', g.RESOLUTIONS), '2560x1600')
        self.assertEqual(g.closest_resolution('4:3', 'native', g.RESOLUTIONS), '1440x1080')
        self.assertEqual(g.closest_resolution('16:9', '1280x800', g.RESOLUTIONS), '1360x768')
        self.assertEqual(g.closest_resolution('16:10', '1440x900', g.RESOLUTIONS), '1440x900')  # already of it

    def test_labels_without_the_aspect_ratio_for_the_filtered_list(self):
        self.assertEqual(g.resolution_label('1800p', aspect=False), '1800p · 3200 × 1800')
        self.assertEqual(g.resolution_label('3440x1440', aspect=False), '3440 × 1440 (beta)')
        self.assertEqual(g.resolution_label('1800p'), '1800p · 3200 × 1800 · 16:9')  # elsewhere it stays

if __name__ == '__main__':
    unittest.main()
