// Continuous box-filter resampling, preserving phase across render blocks.
class PCMWorklet extends AudioWorkletProcessor {
  constructor(){super();this.phase=0;this.sum=0;this.count=0;this.buf=new Int16Array(1600);this.i=0;this.stopped=false;this.paused=false;this.port.onmessage=e=>{if(this.stopped)return;if(e.data==='pause'&&!this.paused){this.paused=true;this.emit();this.phase=0;this.sum=0;this.count=0;this.port.postMessage('paused')}else if(e.data==='resume'&&this.paused){this.paused=false;this.port.postMessage('resumed')}else if(e.data==='flush'){this.stopped=true;this.emit();this.port.postMessage('flushed')}}}
  emit(){if(this.i)this.port.postMessage(this.buf.slice(0,this.i).buffer);this.i=0}
  process(inputs,outputs){if(this.stopped)return false;if(this.paused)return true;const ch=inputs[0]||[];const n=ch[0]?.length||outputs?.[0]?.[0]?.length||128;for(let k=0;k<n;k++){let s=0;for(const c of ch)s+=c[k]||0;if(ch.length)s/=ch.length;this.sum+=s;this.count++;this.phase+=16000;if(this.phase>=sampleRate){this.phase-=sampleRate;let v=Math.max(-1,Math.min(1,this.sum/this.count));this.buf[this.i++]=v<0?v*32768:v*32767;this.sum=0;this.count=0;if(this.i===1600){this.port.postMessage(this.buf.buffer,[this.buf.buffer]);this.buf=new Int16Array(1600);this.i=0}}}return true}
}
registerProcessor('pcm-worklet',PCMWorklet);
