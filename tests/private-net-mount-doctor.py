import http.server,json,os,pathlib,subprocess,sys,tempfile,threading
assert os.geteuid()==0 and os.readlink('/proc/self/ns/net')!=os.readlink('/proc/1/ns/net') and os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt')
subprocess.run(['/usr/sbin/ip','link','set','lo','up'],check=True,timeout=10)
class Handler(http.server.BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_GET(self):
  self.send_response(200 if self.path=='/health' else 404);self.end_headers()
with tempfile.TemporaryDirectory(prefix='doctor-port-fixture-') as value:
 root=pathlib.Path(value);root.chmod(0o700)
 journal=root/'ports.json';journal.write_text(json.dumps({'version':1,'backend':18001,'mcp':18788}));journal.chmod(0o600)
 subprocess.run(['mount','--bind',str(root),'/var/lib/cptr-oneclick'],check=True,timeout=10)
 servers=[];threads=[]
 try:
  for port in (18001,18788):
   server=http.server.ThreadingHTTPServer(('127.0.0.1',port),Handler);servers.append(server)
   thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();threads.append(thread)
  result=subprocess.run(['bash',sys.argv[1],'doctor'],capture_output=True,text=True,timeout=15)
  print(result.stdout,result.stderr,sep='')
  assert result.returncode==0 and '18001: PASS' in result.stdout and '18788: PASS' in result.stdout, result.returncode
  journal.chmod(0o644)
  broken=subprocess.run(['bash',sys.argv[1],'doctor'],capture_output=True,text=True,timeout=15)
  assert broken.returncode!=0 and 'PASS' not in broken.stdout,broken.stdout
  print('DOCTOR_PERSISTENT_PORTS_AND_JOURNAL_PERMISSIONS=PASS')
 finally:
  for server in servers:server.shutdown();server.server_close()
  for thread in threads:thread.join(timeout=2)
  subprocess.run(['umount','/var/lib/cptr-oneclick'],check=True,timeout=10)
