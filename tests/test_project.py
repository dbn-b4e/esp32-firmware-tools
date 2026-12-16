import importlib.util,json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
class ProjectTests(unittest.TestCase):
 def api(self):
  self.assertIsNotNone(importlib.util.find_spec('arduino'),'Shared engine package missing')
  from arduino import project
  return project
 def fixture(self,root):
  (root/'src/node').mkdir(parents=True)
  (root/'src/node/node.ino').write_text('void setup(){} void loop(){}')
  (root/'src/node/version.h').write_text('#define TEST_FW 0x010203u\n')
  (root/'src/node/partitions.csv').write_text('nvs,data,nvs,0x9000,0x5000\notadata,data,ota,0xe000,0x2000\napp0,app,ota_0,0x10000,0x100000\napp1,app,ota_1,0x110000,0x100000\nlittlefs,data,spiffs,0x210000,0x100000\n')
  (root/'libs.txt').write_text('Example==1.0.0\n')
  c={'schema_version':1,'project':'Other project','core':{'id':'esp32:esp32','version':'3.3.4'},'board':{'id':'esp32c6','options':{'FlashSize':'4M','PartitionScheme':'custom'}},'chip':'esp32c6','bootloader_offset':'0x0','version':{'macro':'TEST_FW'},'paths':{'sketch':'src/node','partitions':'src/node/partitions.csv','version_header':'src/node/version.h','requirements':'libs.txt','build':'out/cache','firmware':'out/images'},'upload_baud':921600}
  (root/'build-config.json').write_text(json.dumps(c));return c
 def test_second_project_without_b4e_paths_or_version_macro(self):
  a=self.api()
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as t:
   r=Path(t);self.fixture(r);c=a.load_config(r)
   self.assertEqual(a.firmware_version(r,c),(0x010203,'1.2.3'))
   self.assertEqual(a.fqbn(c),'esp32:esp32:esp32c6:FlashSize=4M,PartitionScheme=custom')
   self.assertEqual(a.check_environment(r,c,{'platforms':[{'id':'esp32:esp32','installed_version':'3.3.4'}]})['maximum_size'],0x100000)
   with self.assertRaisesRegex(ValueError,'Core'):a.check_environment(r,c,{'platforms':[{'id':'esp32:esp32','installed_version':'3.3.5'}]})
 def test_escape_and_uncompiled_partition_file_rejected(self):
  a=self.api()
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as t:
   r=Path(t);c=self.fixture(r)
   for k,v in [('build','../outside'),('partitions','elsewhere.csv')]:
    b=json.loads(json.dumps(c));b['paths'][k]=v;(r/'build-config.json').write_text(json.dumps(b))
    with self.subTest(key=k),self.assertRaises(ValueError):a.load_config(r)
 def test_overlapping_partitions_rejected(self):
  self.api()
  from arduino.partitions import parse_layout
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as t:
   r=Path(t);self.fixture(r);p=r/'src/node/partitions.csv';p.write_text(p.read_text().replace('0x110000','0x100000'))
   with self.assertRaisesRegex(ValueError,'overlap|Invalid'):parse_layout(p,0x400000)
 def test_reserved_partition_names_require_correct_types(self):
  self.api()
  from arduino.partitions import parse_layout
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as t:
   r=Path(t);self.fixture(r);p=r/'src/node/partitions.csv';original=p.read_text()
   for change in [('littlefs,data,spiffs','littlefs,app,ota_1'),('otadata,data,ota','otadata,data,nvs')]:
    p.write_text(original.replace(*change))
    with self.subTest(change=change),self.assertRaises(ValueError):parse_layout(p,0x400000)
 def test_named_configuration_selects_a_second_board(self):
  a=self.api()
  from unittest.mock import patch
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as t:
   r=Path(t);c=self.fixture(r)
   s=json.loads(json.dumps(c));s['board']={'id':'esp32s31','options':{'FlashSize':'16M','PartitionScheme':'custom'}}
   s['chip']='esp32s31';s['bootloader_offset']='0x2000';s['paths']['partitions']='src/node/partitions-b.csv'
   (r/'src/node/partitions-b.csv').write_text((r/'src/node/partitions.csv').read_text())
   (r/'build-config.b.json').write_text(json.dumps(s))
   with patch.dict('os.environ',{'ESP32_BUILD_CONFIG':'build-config.b.json'}):
    self.assertEqual(a.load_config(r)['chip'],'esp32s31')
   with patch.dict('os.environ',{'ESP32_BUILD_CONFIG':''}):
    self.assertEqual(a.load_config(r)['chip'],'esp32c6')
   for name in ['../build-config.json','other.json','build-config..json','build-config.B.json']:
    with self.subTest(name=name),patch.dict('os.environ',{'ESP32_BUILD_CONFIG':name}),self.assertRaises(ValueError):a.load_config(r)
 def test_partition_csv_must_sit_in_the_sketch_folder(self):
  a=self.api()
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as t:
   r=Path(t);c=self.fixture(r)
   (r/'src/node/sub').mkdir();(r/'src/node/sub/p.csv').write_text('x')
   for value in ['src/node/sub/p.csv','src/node/version.h']:
    b=json.loads(json.dumps(c));b['paths']['partitions']=value;(r/'build-config.json').write_text(json.dumps(b))
    with self.subTest(value=value),self.assertRaises(ValueError):a.load_config(r)
 def test_other_partition_csv_replaces_the_arduino_copy_hook(self):
  self.api()
  from arduino.partitions import partition_build_properties
  self.assertEqual(partition_build_properties('/p/sketch/partitions.csv'),[])
  props=partition_build_properties('/p/sketch/partitions-s31.csv')
  csv=str(Path('/p/sketch/partitions-s31.csv'))   # the engine quotes the native path (backslashes on Windows)
  self.assertIn(f'recipe.hooks.prebuild.3.pattern=/bin/cp -f "{csv}" "{{build.path}}/partitions.csv"',props)
  self.assertEqual(props.count('--build-property'),2)
class ArduinoLibsTests(unittest.TestCase):
 """Pinned precompiled ESP-IDF libraries (B4E S31, voie c): verified before every build, passed to arduino-cli."""
 def setUp(self):
  from arduino import project
  self.p=project
 def folder(self,root):
  (root/'lib').mkdir(parents=True);(root/'lib/libx.a').write_bytes(b'archive');(root/'sdkconfig').write_text('CONFIG_X=y\n')
  return root
 def config(self,folder,files,digest):
  return {'arduino_libs':{'path':str(folder),'files':files,'sha256':digest,'bootloader':'core'}}
 # arduino_libs.path is POSIX by design (absolute "/..." or "~/..."), and the test also needs symbolic links.
 @unittest.skipIf(sys.platform=='win32','pinned library paths are POSIX-only (arduino_libs.path)')
 def test_fingerprint_counts_files_and_follows_every_byte(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as t:
   f=self.folder(Path(t)/'libs');n,d=self.p.libs_fingerprint(f);self.assertEqual(n,2);self.assertRegex(d,r'^[0-9a-f]{64}$')
   self.assertEqual(self.p.verify_arduino_libs(self.config(f,n,d)),f)
   (f/'lib/libx.a').write_bytes(b'archivE')
   with self.assertRaisesRegex(ValueError,'differ'):self.p.verify_arduino_libs(self.config(f,n,d))
   (f/'lib/libx.a').write_bytes(b'archive');(f/'extra.h').write_text('')
   with self.assertRaisesRegex(ValueError,'differ'):self.p.verify_arduino_libs(self.config(f,n,d))
   (f/'extra.h').unlink();(f/'link').symlink_to(f/'sdkconfig')
   with self.assertRaisesRegex(ValueError,'Symbolic'):self.p.verify_arduino_libs(self.config(f,n,d))
 def test_missing_folder_and_bad_fields_refused(self):
  with self.assertRaisesRegex(ValueError,'missing'):self.p.verify_arduino_libs(self.config('/nonexistent/libs',1,'0'*64))
  for bad in ({'path':'relative/libs'},{'files':0},{'sha256':'abc'},{'bootloader':'ours'}):
   c=self.config('/x',1,'0'*64);c['arduino_libs'].update(bad)
   with self.subTest(bad=bad),self.assertRaises(ValueError):self.p.arduino_libs(c)
  c=self.config('/x',1,'0'*64);c['arduino_libs']['extra']=1
  with self.assertRaises(ValueError):self.p.arduino_libs(c)
 def test_properties_point_to_the_libraries_and_keep_the_core_bootloader(self):
  self.assertEqual(self.p.arduino_libs_properties({}),[])
  props=self.p.arduino_libs_properties(self.config('~/esp/libs/esp32s31',1,'0'*64))
  self.assertEqual(props[:2],['--build-property','tools.esp32-arduino-libs.path='+str(Path.home()/'esp/libs/esp32s31')])
  self.assertEqual(props[2],'--build-property')
  self.assertTrue(props[3].startswith('recipe.hooks.prebuild.4.pattern='))
  self.assertIn('{runtime.tools.{build.chip_variant}-libs.path}/bin/bootloader_{build.boot}_{build.boot_freq}.elf',props[3])
if __name__=='__main__':unittest.main()
