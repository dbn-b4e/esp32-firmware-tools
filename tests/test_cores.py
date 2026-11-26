import sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from arduino import cores

def cfg(v): return {'core':{'id':'esp32:esp32','version':v}}

class Cores(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); base=Path(self.t.name)
        self.default=base/'Arduino15'; self.root=base/'Arduino15-cores'
        (self.default/'packages/esp32/hardware/esp32/3.3.4').mkdir(parents=True)
    def tearDown(self): self.t.cleanup()

    def test_default_core_keeps_default_directory(self):
        env={}
        self.assertIsNone(cores.select(cfg('3.3.4'),env,self.default,self.root))
        self.assertEqual(env,{})

    def test_other_core_gets_its_own_directory(self):
        env={}
        target=cores.select(cfg('4.0.0'),env,self.default,self.root)
        self.assertEqual(target,self.root/'esp32-4.0.0')
        self.assertEqual(env['ARDUINO_DIRECTORIES_DATA'],str(self.root/'esp32-4.0.0'))
        self.assertEqual(env['ARDUINO_DIRECTORIES_DOWNLOADS'],str(self.root/'esp32-4.0.0'/'staging'))
        self.assertIn('package_esp32_index.json',env['ARDUINO_BOARD_MANAGER_ADDITIONAL_URLS'])

    def test_explicit_environment_wins(self):
        env={'ARDUINO_DIRECTORIES_DATA':'/elsewhere'}
        self.assertEqual(cores.select(cfg('4.0.0'),env,self.default,self.root),Path('/elsewhere'))
        self.assertEqual(env,{'ARDUINO_DIRECTORIES_DATA':'/elsewhere'})

if __name__=='__main__': unittest.main()
