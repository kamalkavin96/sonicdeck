// Test the actual AudioWorklet processing algorithm without a hardware microphone or browser.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code=fs.readFileSync(new URL('../frontend/public/pcm-worklet.js',import.meta.url),'utf8');
for(const rate of [16000,44100,48000]){
 let C; const messages=[];
 class AudioWorkletProcessor{constructor(){this.port={postMessage:(data)=>messages.push(data)}}}
 vm.runInNewContext(code,{AudioWorkletProcessor,sampleRate:rate,registerProcessor:(_,klass)=>C=klass});
 const processor=new C();
 const n=rate+Math.floor(rate/20); // 1.05 seconds, produces a final partial packet
 for(let i=0;i<n;i+=128){ const audio=new Float32Array(Math.min(128,n-i)); audio.fill(.5);processor.process([[audio]]); }
 processor.port.onmessage({data:'flush'});
 assert.equal(messages.pop(),'flushed'); const pcm=messages.flatMap(buffer=>Array.from(new Int16Array(buffer)));
 assert.equal(pcm.length,16800); assert.ok(pcm.every(v=>v===16383));
 assert.ok(messages.every(b=>b.byteLength<=3200));
 console.log(`${rate} Hz -> 16000 Hz: ${pcm.length} samples, signed PCM, packet and flush checks passed`);
}
// Stereo tab audio, spoken signal on the right channel only; a missing input
// render block must maintain the original timeline rather than skip samples.
{
 let C;const messages=[];
 class AudioWorkletProcessor{constructor(){this.port={postMessage:(data)=>messages.push(data)}}}
 vm.runInNewContext(code,{AudioWorkletProcessor,sampleRate:16000,registerProcessor:(_,klass)=>C=klass});
 const processor=new C(),left=new Float32Array(1600),right=new Float32Array(1600).fill(.8);
 processor.process([[left,right]]);
 processor.process([[]],[[new Float32Array(128)]]);
 processor.port.onmessage({data:'flush'});
 assert.equal(messages.pop(),'flushed');
 const pcm=messages.flatMap(buffer=>Array.from(new Int16Array(buffer)));
 assert.equal(pcm.length,1728);
 assert.ok(pcm.slice(0,1600).every(v=>v===13106));
 assert.ok(pcm.slice(1600).every(v=>v===0));
 console.log('Stereo downmix and missing-channel timeline checks passed');
}
// Paused input must not be sent; the partial packet before pause is preserved.
{
 let C;const messages=[];
 class AudioWorkletProcessor{constructor(){this.port={postMessage:(data)=>messages.push(data)}}}
 vm.runInNewContext(code,{AudioWorkletProcessor,sampleRate:16000,registerProcessor:(_,klass)=>C=klass});
 const p=new C();p.process([[new Float32Array(320).fill(.5)]]);
 p.port.onmessage({data:'pause'});assert.equal(messages.pop(),'paused');
 p.process([[new Float32Array(1600).fill(.9)]]);
 p.port.onmessage({data:'resume'});assert.equal(messages.pop(),'resumed');
 p.process([[new Float32Array(320).fill(-.5)]]);
 p.port.onmessage({data:'flush'});assert.equal(messages.pop(),'flushed');
 const pcm=messages.flatMap(b=>Array.from(new Int16Array(b)));
 assert.equal(pcm.length,640);assert.ok(pcm.slice(0,320).every(v=>v===16383));assert.ok(pcm.slice(320).every(v=>v===-16384));
 console.log('Pause/resume: pre-pause samples preserved, paused input excluded, resumed samples appended');
}
