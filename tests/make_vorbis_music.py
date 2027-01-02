"""Converts an Ogg Vorbis file as scripts/steam_dlc.py does with DLC music, for tests/test_vorbis_music.c."""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import script_paths  # noqa: E402
script_paths.add_script_paths(Path(__file__).resolve().parents[1] / 'scripts')
import steam_dlc as dlc  # noqa: E402


def kovs(ogg, loop):
    """The Steam version's form of an Ogg file."""
    return (b'KOVS' + struct.pack('<2I', len(ogg), loop) + bytes(20)
            + bytes(b ^ k for k, b in enumerate(ogg[:256])) + ogg[256:])


if __name__ == '__main__':
    ogg = Path(sys.argv[1]).read_bytes()
    Path(sys.argv[2]).write_bytes(dlc.music_track(kovs(ogg, int(sys.argv[3]) if len(sys.argv) > 3 else 100_000))[0])
