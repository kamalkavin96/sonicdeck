"""Build the pinned upstream Rust source as a shared library rather than staticlib."""
import os, pathlib, platform, shutil, subprocess, sys
ROOT=pathlib.Path(__file__).resolve().parents[1]
source=ROOT/'engine'/'upstream'; build=ROOT/'engine'/'build'; target=ROOT/'engine'/'native'
if build.exists(): shutil.rmtree(build)
shutil.copytree(source,build)
manifest=build/'Cargo.toml'; content=manifest.read_text(); old='crate-type = ["rlib", "staticlib"]'
if old not in content: raise RuntimeError('Unexpected upstream Cargo crate type')
manifest.write_text(content.replace(old,'crate-type = ["cdylib"]'))
cargo=shutil.which('cargo') or str(pathlib.Path.home()/'.cargo'/'bin'/('cargo.exe' if os.name=='nt' else 'cargo'))
subprocess.run([cargo,'build','--release','--features','c-api'],cwd=build,check=True)
name={'Windows':'tinyasr.dll','Darwin':'libtinyasr.dylib','Linux':'libtinyasr.so'}[platform.system()]
target.mkdir(exist_ok=True); shutil.copy2(build/'target'/'release'/name,target/name)
print('Built',target/name)
