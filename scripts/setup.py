"""Cross-platform installer: prerequisites are intentionally not installed with elevated permissions."""
import argparse, pathlib, os, secrets, shutil, subprocess, sys
ROOT=pathlib.Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(); p.add_argument('--skip-models',action='store_true'); p.add_argument('--skip-frontend',action='store_true'); a=p.parse_args()
os.chdir(ROOT)
for name in ['ffmpeg']+([] if a.skip_frontend else ['node','npm']):
    if not shutil.which(name) and not shutil.which(name+'.cmd'): raise SystemExit(f'Install {name} and add it to PATH first.')
if not shutil.which('cargo') and not (pathlib.Path.home()/'.cargo'/'bin'/('cargo.exe' if os.name=='nt' else 'cargo')).exists(): raise SystemExit('Install Rust via https://rustup.rs first.')
def run(cmd,**kw): subprocess.run(cmd,check=True,**kw)
venv=ROOT/'.venv'; run([sys.executable,'-m','venv',str(venv)])
py=venv/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
run([str(py),'-m','pip','install','-r','backend/requirements.txt'])
if not (ROOT/'.env').exists():
    (ROOT/'.env').write_text((ROOT/'.env.example').read_text().replace('APP_API_KEY=\n','APP_API_KEY='+secrets.token_urlsafe(32)+'\n'))
    if os.name!='nt': os.chmod(ROOT/'.env',0o600)
    print('Generated API key in .env')
run([str(py),'scripts/build_native.py'])
if not a.skip_models: run([str(py),'-m','backend.cli','download','en','ta','auto'])
if not a.skip_frontend:
    npm=shutil.which('npm.cmd') if os.name=='nt' else shutil.which('npm')
    run([npm,'ci'],cwd=ROOT/'frontend'); run([npm,'run','build'],cwd=ROOT/'frontend')
print('Setup complete. Start using scripts/run.py (with .venv Python).')
