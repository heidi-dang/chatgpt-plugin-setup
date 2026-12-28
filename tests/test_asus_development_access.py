import hashlib,json,runpy,tempfile,unittest
from pathlib import Path
BASE=Path(__file__).resolve().parents[1]/'oneclick'
class ScopeTests(unittest.TestCase):
    def test_exact_scopes_and_guard_binding(self):
        m=runpy.run_path(str(BASE/'asus-development-access.py'))
        compile(m['DB_CODE'],'<db>','exec')
        self.assertEqual(set(m['NEW'])-set(m['OLD']),{'coding:write','command:external'})
        self.assertNotIn('autonomous:run',m['NEW'])
        self.assertIn('root_prompt_approval',m['GUARDS'])
        p={'principal_id':'p','key_id':'k','scopes':m['OLD']}
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'plan'
            fn=m['effective_scopes'];g=fn.__globals__;g['EXTENSION']=path
            g['T']={**m['T'],'read_file':lambda path,**kw:path.read_bytes()}
            self.assertEqual(fn(p),m['OLD'])
            rec={'version':1,'original_plan_sha256':hashlib.sha256(m['record'](p)).hexdigest(),
                 'principal_id':'p','key_id':'k','scopes':m['NEW'],'required_guards':m['GUARDS']}
            path.write_bytes(m['record'](rec));self.assertEqual(fn(p),m['NEW'])
            rec['scopes']=[*m['NEW'],'autonomous:run'];path.write_bytes(m['record'](rec))
            with self.assertRaises(ValueError):fn(p)
if __name__=='__main__':unittest.main()
