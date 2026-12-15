"""Compile the native decoder on a synthetic ABI without any kernel I/O."""
from pathlib import Path
import platform
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'contrib/experimental/native_read_probe.c'


class NativeDecoderTests(unittest.TestCase):
    @unittest.skipUnless(platform.system()=='Linux','Linux sanitizer fixture')
    def test_decoder_mutation_matrix_under_undefined_behavior_sanitizer(self):
        # Fail rather than silently skip if the Linux CI toolchain is absent.
        env={'PATH':'/usr/bin:/bin','LC_ALL':'C','UBSAN_OPTIONS':'halt_on_error=1'}
        with tempfile.TemporaryDirectory(prefix='asqm-decoder-') as directory:
            binary=Path(directory)/'decoder'
            subprocess.run(['/usr/bin/cc','-std=c11','-O2','-Wall','-Wextra',
                            '-Werror','-fsanitize=undefined','-fno-sanitize-recover=all',
                            '-DASQM_DECODER_FIXTURE',str(SOURCE),'-o',str(binary)],
                           env=env,check=True,capture_output=True,timeout=30)
            result=subprocess.run([str(binary)],env=env,check=True,capture_output=True,
                                  timeout=10,stdin=subprocess.DEVNULL)
            self.assertEqual(result.stdout,b'{"schema":1,"ok":true}\n')
            self.assertEqual(result.stderr,b'')
