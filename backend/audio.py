"""FFmpeg decoding and opt-in conditioning. No source separation or accuracy guarantee."""
import subprocess
from . import config as c
PROFILES={
 'raw':dict(name='Original audio',description='Decode and resample only.',filter=''),
 'speech':dict(name='Clean speech',description='Remove low rumble and extreme highs; gentle compression.',filter='highpass=f=70,lowpass=f=7200,acompressor=threshold=0.12:ratio=2:attack=20:release=150'),
 'noisy':dict(name='Noisy speech',description='Reduce steady background noise, then gently level speech.',filter='highpass=f=90,lowpass=f=7000,afftdn=nr=12:nf=-45,acompressor=threshold=0.12:ratio=2:attack=20:release=150'),
 'music':dict(name='Song / music background',description='Emphasize vocal frequency range; does not isolate vocals.',filter='highpass=f=85,lowpass=f=6800,afftdn=nr=6:nf=-45,acompressor=threshold=0.15:ratio=1.5:attack=30:release=200'),
}
def convert(path,max_file=None,profile='raw'):
    max_file=max_file if max_file is not None else c.runtime().max_file_seconds
    if profile not in PROFILES:raise ValueError('Unknown audio processing profile')
    filters=PROFILES[profile]['filter']
    cmd=['ffmpeg','-nostdin','-v','error','-protocol_whitelist','file,pipe','-format_whitelist','wav,mp3,mov,flac,ogg,matroska,webm,aac,amr,ac3,aiff,au,avi,mpeg,mpegts','-i',str(path),'-map','0:a:0','-t',str(max_file+1),'-ac','1','-ar','16000']
    if filters:cmd+=['-af','aresample=16000,aformat=channel_layouts=mono,'+filters]
    p=subprocess.run(cmd+['-f','s16le','pipe:1'],capture_output=True,timeout=max(180,min(600,max_file*2)))
    if p.returncode or not p.stdout:raise ValueError('Invalid or unsupported audio file, or selected processing filter is unavailable in FFmpeg')
    if len(p.stdout)>max_file*32000:raise ValueError('Audio duration limit exceeded')
    return p.stdout
