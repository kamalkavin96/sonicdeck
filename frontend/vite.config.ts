import {defineConfig,loadEnv} from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
export default defineConfig(({mode})=>{
 const root=resolve(__dirname,'..');
 const env=loadEnv(mode,root,'');
 let port=Number(env.PORT||7860);
 try {const saved=JSON.parse(readFileSync(resolve(root,env.DATA_DIR||'data','settings.json'),'utf8'));if(Number.isInteger(saved.port))port=saved.port}catch{}
 const target='http://127.0.0.1:'+port;
 return {plugins:[react(),tailwindcss()],server:{port:5173,strictPort:true,proxy:{'/api':{target,ws:true},'/docs':target,'/openapi.json':target}}};
});
