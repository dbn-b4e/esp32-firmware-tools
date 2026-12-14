import copy,importlib.util,json,subprocess,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
def descriptor():
 return {'schema_version':1,'device':{'model':'C6-TOOLS-DEMO','manufacturer':'Example','description':'BOOT, LED and simulated temperature','firmware_version':65536},'ota':False,'endpoints':[
  {'id':10,'name':'led','clusters':{'input':[0,3,6],'output':[]},'features':[{'type':'on_off'}]},
  {'id':20,'name':'boot','clusters':{'input':[0,3,15],'output':[]},'features':[{'type':'binary_input','property':'pressed'}]},
  {'id':30,'name':'simulated','clusters':{'input':[0,3,1026],'output':[]},'features':[{'type':'temperature'}]}]}
class ConverterTests(unittest.TestCase):
 def api(self):
  self.assertIsNotNone(importlib.util.find_spec('z2m'),'Generic Z2M module missing')
  from z2m import converter
  return converter
 def test_render_uses_exact_identity_and_endpoints_without_mutating_input(self):
  a=self.api();d=descriptor();before=copy.deepcopy(d);code=a.generate(d)
  self.assertEqual(d,before);self.assertIn('fingerprint:',code);self.assertIn('"manufacturerName": "Example"',code)
  self.assertIn('m.deviceEndpoints',code);self.assertIn('"led": 10',code);self.assertIn('"boot": 20',code)
  self.assertIn('m.onOff',code);self.assertIn('m.binary',code);self.assertIn('m.temperature',code);self.assertIn('ota: false',code)
  d['endpoints'].reverse();self.assertEqual(a.generate(d),code)
 def test_bad_identifiers_clusters_and_feature_types_rejected(self):
  a=self.api()
  for change in ('duplicate_id','duplicate_name','bool_id','bad_name','wrong_cluster','unsupported','secret','duplicate_type','wrong_ota','bad_reporting'):
   d=descriptor()
   if change=='duplicate_id':d['endpoints'][1]['id']=10
   if change=='duplicate_name':d['endpoints'][1]['name']='led'
   if change=='bool_id':d['endpoints'][0]['id']=True
   if change=='bad_name':d['endpoints'][0]['name']='x;process.exit()'
   if change=='wrong_cluster':d['endpoints'][1]['clusters']['input']=[6]
   if change=='unsupported':d['endpoints'][0]['features'][0]['type']='custom_arbitrary_javascript'
   if change=='secret':d['wifi_password']='private-data-must-not-be-exported'
   if change=='duplicate_type':d['endpoints'][0]['features'].append({'type':'on_off'})
   if change=='wrong_ota':d['ota']=True
   if change=='bad_reporting':d['endpoints'][2]['features'][0]['reporting']={'min':90,'max':60,'change':10}
   with self.subTest(change=change),self.assertRaises(ValueError):a.generate(d)
 def test_unrepresented_and_custom_server_clusters_are_not_silently_ignored(self):
  a=self.api()
  for cluster in (1026,0xfc00):
   d=descriptor();d['endpoints'][0]['clusters']['input'].append(cluster)
   with self.subTest(cluster=cluster),self.assertRaises(ValueError):a.generate(d)
 def test_final_property_collisions_rejected(self):
  a=self.api();d=descriptor()
  d['endpoints'][0]['clusters']['input'].append(15)
  d['endpoints'][0]['features'].append({'type':'binary_input'})
  with self.assertRaisesRegex(ValueError,'property'):a.validate(d)
  d=descriptor();d['endpoints'][0]['name']='x_y'
  d['endpoints'][0]['clusters']['input']=[15]
  d['endpoints'][0]['features']=[{'type':'binary_input','property':'foo'}]
  d['endpoints'][1]['name']='y';d['endpoints'][1]['features'][0]['property']='foo_x'
  with self.assertRaisesRegex(ValueError,'property'):a.validate(d)
 def test_strings_are_encoded_as_data(self):
  a=self.api();d=descriptor();payload='quote"; globalThis.injected=true; //'
  d['device']['description']=payload
  self.assertIn(json.dumps(payload),a.generate(d))
 def test_cli_preserves_existing_file_and_rejects_same_input(self):
  a=self.api()
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as t:
   r=Path(t);inp=r/'descriptor.json';out=r/'device.mjs';inp.write_text(json.dumps(descriptor()))
   cmd=[sys.executable,str(ROOT/'z2m/converter.py'),'generate','--input',str(inp),'--output',str(out)]
   p=subprocess.run(cmd,capture_output=True,text=True);self.assertEqual(p.returncode,0,p.stderr);expected=out.read_bytes()
   p=subprocess.run(cmd,capture_output=True,text=True);self.assertNotEqual(p.returncode,0);self.assertEqual(out.read_bytes(),expected)
   p=subprocess.run(cmd+['--force'],capture_output=True,text=True);self.assertEqual(p.returncode,0,p.stderr)
   same=cmd.copy();same[-1]=str(inp);p=subprocess.run(same+['--force'],capture_output=True,text=True)
   self.assertNotEqual(p.returncode,0);self.assertEqual(json.loads(inp.read_text()),descriptor())
 def test_duplicate_json_keys_and_oversized_files_rejected(self):
  a=self.api()
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as t:
   p=Path(t)/'d.json';p.write_text('{"schema_version":1,"schema_version":2}')
   with self.assertRaises(ValueError):a.load_descriptor(p)
   p.write_bytes(b'x'*65537)
   with self.assertRaises(ValueError):a.load_descriptor(p)
class NodeEndpointTests(unittest.TestCase):
 """B4E zone-node, lot 2 of milestone 2: endpoint 1 carries Basic, Identify and the OTA client, and no feature."""
 def test_endpoint_without_feature(self):
  from z2m import converter
  d=descriptor();d['ota']=True
  d['endpoints'].insert(0,{'id':1,'name':'node','clusters':{'input':[0,3],'output':[25]},'features':[]})
  code=converter.generate(d)
  self.assertIn('"node": 1',code);self.assertIn('ota: true',code)
  d['endpoints'][0]['clusters']['input'].append(6)   # a server cluster with no feature stays refused
  with self.assertRaises(ValueError):converter.generate(d)
class MeasureEndpointTests(unittest.TestCase):
 """B4E zone-node, lot 3 of milestone 2: a measure endpoint carries temperature, humidity and pressure; the ZCL invalid
 values (0x8000, 0xFFFF) are published as null, as the C6 converter did for its DS18B20 slots."""
 def measure(self):
  d=descriptor();d['endpoints'].append({'id':11,'name':'pressure','clusters':{'input':[0,3,1026,1027],'output':[]},'features':[{'type':'pressure'},{'type':'temperature'}]})
  return d
 def test_pressure_feature(self):
  from z2m import converter
  code=converter.generate(self.measure())
  self.assertIn('m.pressure({"endpointNames": ["pressure"], "reporting": {"min": 5, "max": 60, "change": 1}})',code)
  d=self.measure();d['endpoints'][-1]['clusters']['input'].remove(1027)
  with self.assertRaises(ValueError):converter.generate(d)
 def test_invalid_values_become_null(self):
  from z2m import converter
  code=converter.generate(self.measure())
  self.assertIn('const nullInvalid = (extend, raw, valid) => {',code)
  self.assertIn('msg.data.measuredValue === raw',code)
  self.assertIn('for (const converter of extend.fromZigbee) {',code)
  self.assertIn('nullInvalid(m.temperature({"endpointNames": ["simulated"]',code)
  self.assertIn(', -32768, (v) => v > -327)',code)
  self.assertIn('nullInvalid(m.pressure(',code);self.assertIn(', -32768, (v) => v > 0)',code)
  d=self.measure();d['endpoints'][-1]['clusters']['input'].append(1029);d['endpoints'][-1]['features'].append({'type':'humidity'})
  self.assertIn(', 65535, (v) => v >= 0 && v <= 100)',converter.generate(d))
 def test_null_wrapper_runs_under_node(self):
  """The generated wrapper executed (node, with a stand-in for modernExtend): the raw invalid value and a value out of
  its domain give null, a measure passes (review m2-l3-claude, P2-4)."""
  import shutil
  node=shutil.which('node')
  if not node:self.skipTest('node unavailable')
  from z2m import converter
  code=converter.generate(self.measure())
  fake=("const conv=(key,scale)=>()=>({fromZigbee:[{convert:(model,msg)=>({[key]:msg.data.measuredValue/scale})}]});\n"
        "export const deviceEndpoints=()=>({});export const onOff=()=>({fromZigbee:[]});export const binary=()=>({fromZigbee:[]});\n"
        "export const temperature=conv('temperature',100);export const pressure=conv('pressure',1);export const humidity=conv('humidity',100);\n")
  runner=("import def from './converter.mjs';const out=[];\n"
          "for(const e of def.extend)for(const c of (e.fromZigbee||[])){out.push(c.convert(null,{data:{measuredValue:-32768}},null,{},{}));"
          "out.push(c.convert(null,{data:{measuredValue:2134}},null,{},{}));}\nconsole.log(JSON.stringify(out));\n")
  folder=ROOT/'tmp'/'z2m-null-test';folder.mkdir(parents=True,exist_ok=True)
  (folder/'fake.mjs').write_text(fake)
  (folder/'converter.mjs').write_text(code.replace("'zigbee-herdsman-converters/lib/modernExtend'","'./fake.mjs'"))
  (folder/'run.mjs').write_text(runner)
  out=subprocess.run([node,str(folder/'run.mjs')],capture_output=True,text=True,timeout=20)
  self.assertEqual(out.returncode,0,out.stderr)
  self.assertEqual(json.loads(out.stdout),[{'pressure':None},{'pressure':2134},{'temperature':None},{'temperature':21.34},{'temperature':None},{'temperature':21.34}])
 def test_no_helper_without_measures(self):
  from z2m import converter
  d=descriptor();d['endpoints']=[e for e in d['endpoints'] if e['id']!=30]
  self.assertNotIn('nullInvalid',converter.generate(d))
if __name__=='__main__':unittest.main()
