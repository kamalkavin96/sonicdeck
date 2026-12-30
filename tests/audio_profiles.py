"""Exercise all FFmpeg presets with synthetic speech and steady noise; no external audio needed."""
import pathlib,subprocess,tempfile
from backend.audio import convert,PROFILES
def main():
    with tempfile.TemporaryDirectory() as tmp:
        path=pathlib.Path(tmp)/'speech.wav'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',"flite=text='This is a spoken audio test.':voice=slt",'-f','lavfi','-i','anoisesrc=color=pink:amplitude=0.015','-filter_complex','[0:a][1:a]amix=inputs=2:duration=first','-ar','16000','-ac','1',str(path)],check=True)
        samples={id:convert(path,30,id) for id in PROFILES}
        assert all(len(data)>0 and len(data)%2==0 for data in samples.values())
        assert len(set(samples.values()))==4
        assert all(abs(len(data)-len(samples['raw']))<3200 for data in samples.values())
        print('PASS: all four FFmpeg processing profiles on synthetic noisy speech')
if __name__=='__main__':main()
