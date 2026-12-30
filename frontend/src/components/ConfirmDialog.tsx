import {createContext,useCallback,useContext,useEffect,useRef,useState,type ReactNode} from 'react';
import {AlertTriangle,X,ShieldCheck} from 'lucide-react';
type Options={title:string;message:string;confirmLabel?:string;danger?:boolean};
type Confirm=(options:Options)=>Promise<boolean>;
const Context=createContext<Confirm>(async()=>false);
export const useConfirm=()=>useContext(Context);
export function ConfirmProvider({children}:{children:ReactNode}){
 const [options,setOptions]=useState<Options|null>(null);
 const resolver=useRef<((value:boolean)=>void)|null>(null),previous=useRef<HTMLElement|null>(null),cancelButton=useRef<HTMLButtonElement|null>(null),confirmButton=useRef<HTMLButtonElement|null>(null);
 const open=useCallback<Confirm>(opts=>{if(resolver.current)return Promise.resolve(false);previous.current=document.activeElement instanceof HTMLElement?document.activeElement:null;setOptions(opts);return new Promise(resolve=>{resolver.current=resolve})},[]);
 const close=useCallback((value:boolean)=>{const resolve=resolver.current;resolver.current=null;setOptions(null);resolve?.(value);requestAnimationFrame(()=>previous.current?.focus())},[]);
 useEffect(()=>{if(!options)return;cancelButton.current?.focus();const key=(e:KeyboardEvent)=>{if(e.key==='Escape'){e.preventDefault();close(false)}if(e.key==='Tab'){const first=cancelButton.current,last=confirmButton.current;if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus()}}};document.addEventListener('keydown',key);return()=>document.removeEventListener('keydown',key)},[options,close]);
 return <Context.Provider value={open}><div inert={!!options} className="app-container">{children}</div>{options&&<div className="modal-backdrop" onMouseDown={e=>{if(e.target===e.currentTarget)close(false)}}><section className="confirm-modal" role="alertdialog" aria-modal="true" aria-labelledby="confirm-title" aria-describedby="confirm-message"><div className="confirm-head"><span className={'confirm-symbol '+(options.danger?'danger':'info')}>{options.danger?<AlertTriangle size={22}/>:<ShieldCheck size={22}/>}</span><h2 id="confirm-title">{options.title}</h2><button className="iconbtn" tabIndex={-1} aria-label="Close confirmation" onClick={()=>close(false)}><X size={18}/></button></div><p id="confirm-message">{options.message}</p><div className="confirm-actions"><button ref={cancelButton} onClick={()=>close(false)}>Cancel</button><button ref={confirmButton} className={options.danger?'stop':'primary'} onClick={()=>close(true)}>{options.confirmLabel||'Confirm'}</button></div></section></div>}</Context.Provider>
}
