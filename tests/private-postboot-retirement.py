"""Root/builder ownership and actual atomic archive fixture; no live paths."""
import hashlib, importlib.util, json, os, time, tempfile
from pathlib import Path
assert os.geteuid()==0
builder=int(os.environ['SUDO_UID']);assert builder>=1000
base=Path(__file__).resolve().parents[1]/'oneclick'
spec=importlib.util.spec_from_file_location('retire',base/'retire-legacy-development.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
with tempfile.TemporaryDirectory(prefix='cptr-private-retirement-') as d:
 root=Path(d)
 for name in ('var','var/lib','var/lib/cptr-oneclick','opt','opt/cptr','opt/cptr/releases'):
  (root/name).mkdir(mode=0o700)
 parent=root/'opt/cptr/releases';parent.chmod(0o755);os.chown(parent,builder,builder)
 release=parent/'legacy';release.mkdir(mode=0o700);(release/'partial').write_bytes(b'protected bytes');os.chown(release,builder,builder);os.chown(release/'partial',builder,builder)
 status=parent/'legacy.status.json';status.write_text(json.dumps({'state':'running','pid':1234}));status.chmod(0o600);os.chown(status,builder,builder)
 journal=root/'var/lib/.cptr-development-pipeline.json';journal.write_text(json.dumps({'version':1,'stage':'build-intent','release':'/opt/cptr/releases/legacy','binding':{'uid':builder}}));journal.chmod(0o600)
 jdigest=hashlib.sha256(journal.read_bytes()).hexdigest();rdigest=hashlib.sha256(status.read_bytes()).hexdigest()
 kwargs=dict(root=root,root_uid=0,previous_boot='11111111-1111-4111-8111-111111111111',current_boot='22222222-2222-4222-8222-222222222222',journal_digest=jdigest,receipt_digest=rdigest,boot_time=int(time.time())+60)
 def fail(point):
  if point=='release-archived':raise RuntimeError('fixture interruption')
 try:m.retire(**kwargs,fault=fail);raise AssertionError('fault not triggered')
 except RuntimeError:pass
 assert parent.stat().st_uid==0 and not release.exists() and status.exists() and journal.exists()
 result=m.retire(**kwargs);assert parent.stat().st_uid==0 and not list(parent.iterdir())
 assert hashlib.sha256(result['receipt_archive'].read_bytes()).hexdigest()==rdigest
 assert hashlib.sha256(result['journal_archive'].read_bytes()).hexdigest()==jdigest
 assert (result['release_archive']/'partial').read_bytes()==b'protected bytes'
 assert m.retire(**kwargs)==result
 print('ACTUAL_ROOT_BUILDER_POSTBOOT_RETIREMENT=PASS')
