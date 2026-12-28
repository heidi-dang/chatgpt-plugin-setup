import importlib.util, os, pathlib, signal, socket, stat, subprocess, sys, tempfile
assert os.geteuid() == 0
assert os.readlink('/proc/self/ns/net') != os.readlink('/proc/1/ns/net')
subprocess.run(['/usr/sbin/ip','link','set','lo','up'], check=True,timeout=10)
module=pathlib.Path(sys.argv[1]).resolve()
spec=importlib.util.spec_from_file_location('ports',module); ports=importlib.util.module_from_spec(spec);spec.loader.exec_module(ports)
listeners=[]
try:
 for port in (8000,8787,18000,18787):
  sock=socket.socket();sock.bind(('127.0.0.1',port));sock.listen();listeners.append(sock)
 with tempfile.TemporaryDirectory(prefix='cptr-port-fixture-') as value:
  root=pathlib.Path(value); root.chmod(0o700)
  child_code='''import importlib.util,os,pathlib,signal,stat,sys
spec=importlib.util.spec_from_file_location('ports',sys.argv[1]);ports=importlib.util.module_from_spec(spec);spec.loader.exec_module(ports)
real=os.fsync
def fail(fd):
 if stat.S_ISDIR(os.fstat(fd).st_mode):os.kill(os.getpid(),signal.SIGKILL)
 return real(fd)
ports.os.fsync=fail
ports.allocate(pathlib.Path(sys.argv[2]),os.getuid())
'''
  child=subprocess.run([sys.executable,'-c',child_code,str(module),str(root)],timeout=10)
  assert child.returncode == -signal.SIGKILL, child.returncode
  actual=ports.read_ports(root/'ports.json',0)
  assert actual=={'backend':18001,'mcp':18788},actual
  assert (root/'ports.json').stat().st_nlink==1
  assert ports.allocate(root,0)==actual
  for sock in listeners: assert sock.fileno()>=0 and not ports.available(sock.getsockname()[1])
  print('ACTUAL_PORT_CONFLICTS_AND_SIGKILL_RECOVERY=PASS',actual,'journal_mode',oct(stat.S_IMODE((root/'ports.json').stat().st_mode)))
finally:
 for sock in listeners:sock.close()
