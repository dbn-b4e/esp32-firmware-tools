"""Explicit project configuration and optional project-specific safety policy."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def require(ok, message):
    if not ok:
        raise ValueError(message)


def project_path(root, relative):
    require(isinstance(relative,str) and relative and not Path(relative).is_absolute(), 'Relative project path required')
    root=Path(root).resolve();result=(root/relative).resolve()
    require(result.is_relative_to(root), 'Path outside project refused')
    return result


def policy(root, config):
    if not config.get('policy'):
        return None
    path=project_path(root,config['policy'])
    name='_esp32_policy_'+hashlib.sha256(str(path).encode()).hexdigest()
    if name not in sys.modules:
        spec=importlib.util.spec_from_file_location(name,path)
        module=importlib.util.module_from_spec(spec)
        # Project policy may import its own adjacent helpers; common package uses qualified imports.
        sys.path.insert(0,str(path.parent))
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.pop(0)
        sys.modules[name]=module
    return sys.modules[name]


CONFIG_ENV='ESP32_BUILD_CONFIG'

BUILD_PROPERTY_KEYS = frozenset({
    'compiler.c.extra_flags',
    'compiler.cpp.extra_flags',
    'compiler.S.extra_flags',
    'compiler.c.elf.extra_flags',
    'compiler.ar.extra_flags',
})
MAX_BUILD_PROPERTY_LENGTH = 1024
_DEFINE_TOKEN = r'-D[A-Za-z_][A-Za-z0-9_]*(?:=[A-Za-z0-9_.+-]+)?'
_DEFINE_FLAGS = re.compile(rf'{_DEFINE_TOKEN}(?: +{_DEFINE_TOKEN})*')


def _validate_build_properties(properties):
    require(isinstance(properties, dict), 'build_properties must be a JSON object')
    for key, value in properties.items():
        require(key in BUILD_PROPERTY_KEYS, f'build_properties: unsupported key {key!r}')
        label = f'build_properties[{key!r}]'
        require(isinstance(value, str), f'{label} must be a string')
        require(len(value) <= MAX_BUILD_PROPERTY_LENGTH,
                f'{label} must be at most {MAX_BUILD_PROPERTY_LENGTH} characters')
        require(_DEFINE_FLAGS.fullmatch(value),
                f'{label} must contain space-separated -DNAME or -DNAME=VALUE tokens')


def config_name(environ=None):
    """build-config.json, or build-config.<profile>.json chosen by ESP32_BUILD_CONFIG (one sketch, several boards)."""
    name=(os.environ if environ is None else environ).get(CONFIG_ENV) or 'build-config.json'
    require(re.fullmatch(r'build-config(?:\.[a-z0-9][a-z0-9_-]*)?\.json',name),'Invalid build configuration name: '+name)
    return name


def load_config(root):
    root=Path(root).resolve()
    name=config_name()
    try:
        c=json.loads((root/name).read_text())
        require(c['schema_version']==1,'Unsupported configuration schema')
        require(c['core']['id']=='esp32:esp32','ESP32 core required')
        require(re.fullmatch(r'\d+\.\d+\.\d+',c['core']['version']), 'Exact core version required')
        require(re.fullmatch(r'[A-Za-z0-9_-]+',c['board']['id']), 'Invalid board ID')
        require(isinstance(c['board']['options'],dict) and all(isinstance(k,str) and isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_-]+',k) and re.fullmatch(r'[A-Za-z0-9_.-]+',v) for k,v in c['board']['options'].items()),'Invalid board options')
        require(c['board']['options'].get('PartitionScheme')=='custom','Custom partition scheme required')
        require(re.fullmatch(r'esp32[a-z0-9]*',c['chip']), 'Explicit ESP32 chip required')
        require(c['bootloader_offset'] in ('0x0','0x1000','0x2000'), 'Explicit bootloader offset required')
        require(re.fullmatch(r'[A-Za-z_]\w*',c['version']['macro']), 'Invalid version macro')
        for name in ['sketch','partitions','version_header','requirements','build','firmware']:
            project_path(root,c['paths'][name])
        for relative in c['paths'].values():project_path(root,relative)
        sketch=project_path(root,c['paths']['sketch'])
        partitions=project_path(root,c['paths']['partitions'])
        require(partitions.parent==sketch and partitions.suffix=='.csv','Partition CSV must be a .csv file of the sketch folder')
        require(type(c['upload_baud']) is int and 0<c['upload_baud']<=2000000,'Invalid upload baud')
        _validate_build_properties(c.get('build_properties', {}))
        p=policy(root,c)
        if p is not None:p.validate_config(root,c)
        return c
    except (KeyError,TypeError,json.JSONDecodeError) as e:
        raise ValueError(f'Invalid {name}: {e}') from e


def fqbn(config):
    options=','.join(f'{k}={v}' for k,v in config['board']['options'].items())
    return f"{config['core']['id']}:{config['board']['id']}:"+options


def firmware_version(root,config):
    text=project_path(root,config['paths']['version_header']).read_text()
    matches=re.findall(r'^\s*#define\s+'+re.escape(config['version']['macro'])+r'\s+(0x[0-9a-fA-F]+|\d+)[uU]?\s*$',text,re.M)
    require(len(matches)==1,'Firmware version macro must be defined exactly once')
    n=int(matches[0],0);require(0<=n<=0xffffffff,'Firmware version outside uint32')
    return n,f'{n>>16}.{(n>>8)&255}.{n&255}'


def installed_cores():
    result=subprocess.run(['arduino-cli','core','list','--json'],capture_output=True,text=True,timeout=90)
    require(result.returncode==0,'Arduino core list failed')
    return json.loads(result.stdout)


def check_environment(root,config,core_list=None):
    from .partitions import layout_for
    cores=installed_cores() if core_list is None else core_list
    require(isinstance(cores,dict) and isinstance(cores.get('platforms'),list),'Invalid Arduino core response')
    versions=[x.get('installed_version') for x in cores['platforms'] if x.get('id')==config['core']['id']]
    require(versions==[config['core']['version']],f"Core {config['core']['version']} required; installed: {versions}")
    rows=layout_for(root,config,project_path(root,config['paths']['partitions']))
    lines=project_path(root,config['paths']['requirements']).read_text().splitlines()
    requirements=[x.strip() for x in lines if x.strip() and not x.lstrip().startswith('#')]
    require(requirements and all(re.fullmatch(r'.+?(==|>=|>|<=|<)\d+(?:\.\d+)*',x) for x in requirements),'Invalid library requirements')
    libs=verify_arduino_libs(config)
    result=dict(version=firmware_version(root,config)[1],core=config['core']['version'],maximum_size=rows['app0'][3],zigbee_changed_files=[],
                arduino_libs=str(libs) if libs else 'core')
    p=policy(root,config)
    if p is not None:result.update(p.check_environment(root,config,cores))
    return result


def arduino_libs(config):
    """Optional precompiled ESP-IDF libraries in place of the core's own (tools.esp32-arduino-libs.path): a folder outside
    the project, pinned by its file count and the SHA-256 of its listing ("<sha256>  <path>" per file, sorted by path).
    bootloader "core": the bootloader stays the core's precompiled one, already on the boards. None: the core's libraries."""
    libs=config.get('arduino_libs')
    if libs is None:return None
    require(isinstance(libs,dict) and set(libs)=={'path','files','sha256','bootloader'},'arduino_libs needs path, files, sha256 and bootloader')
    require(isinstance(libs['path'],str) and (libs['path'].startswith('/') or libs['path'].startswith('~/')),'arduino_libs.path must be absolute or start with ~/')
    require(type(libs['files']) is int and libs['files']>0 and isinstance(libs['sha256'],str) and re.fullmatch(r'[0-9a-f]{64}',libs['sha256']),
            'arduino_libs: invalid fingerprint')
    require(libs['bootloader']=='core','arduino_libs.bootloader: only "core" (the bootloader the boards already hold)')
    return Path(os.path.expanduser(libs['path']))


def libs_fingerprint(folder):
    """(file count, SHA-256 of the sorted listing); a symbolic link is refused (it could point anywhere)."""
    folder=Path(folder);lines=[]
    for p in sorted(folder.rglob('*'),key=lambda x:x.relative_to(folder).as_posix()):
        require(not p.is_symlink(),f'Symbolic link refused in pinned libraries: {p}')
        if p.is_file():
            h=hashlib.sha256()
            with p.open('rb') as f:
                for block in iter(lambda:f.read(1<<20),b''):h.update(block)
            lines.append(f'{h.hexdigest()}  {p.relative_to(folder).as_posix()}\n')
    return len(lines),hashlib.sha256(''.join(lines).encode()).hexdigest()


def verify_arduino_libs(config):
    """Refuses to build when the pinned libraries are missing or differ by a single byte."""
    folder=arduino_libs(config)
    if folder is None:return None
    require(folder.is_dir(),f'Pinned libraries missing: {folder}')
    count,digest=libs_fingerprint(folder);libs=config['arduino_libs']
    require(count==libs['files'] and digest==libs['sha256'],
            f"Pinned libraries differ: {folder} holds {count} files, SHA-256 {digest}; expected {libs['files']} files, {libs['sha256']}")
    return folder


def arduino_libs_properties(config):
    """arduino-cli build properties of the pinned libraries; the bootloader recipe keeps the core's precompiled ELF."""
    folder=arduino_libs(config)
    if folder is None:return []
    boot=('recipe.hooks.prebuild.4.pattern="{tools.esptool_py.path}/{tools.esptool_py.cmd}" {recipe.hooks.prebuild.4.pattern_args} '
          '"{build.path}/{build.project_name}.bootloader.bin" "{runtime.tools.{build.chip_variant}-libs.path}/bin/bootloader_{build.boot}_{build.boot_freq}.elf"')
    return ['--build-property',f'tools.esp32-arduino-libs.path={folder}','--build-property',boot]


def current():
    value=os.environ.get('ESP32_BUILD_PROJECT')
    require(value,'Use build.py --project PROJECT to select a project explicitly')
    root=Path(value).resolve()
    return root,load_config(root)
