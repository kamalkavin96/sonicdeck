import {useCallback,useEffect,useRef,useState} from 'react';

export type HistoryItem={continuation_of?:string|null;id:string;language:string;source:string;seconds:number;text:string;created?:string;text_length?:number;model_id?:string;model_name?:string;model_artifact?:string;review_model_name?:string;review_model_artifact?:string;capture_complete?:boolean|null;provider_name?:string;audio_profile?:string};
type HistoryPage={items:HistoryItem[];next_cursor:string|null;total:number|null;all_total:number|null};
type Filters={search:string;language:string;source:string};

/** Cursor feed: cancel stale requests, deduplicate rows, and fetch only at the scroll boundary. */
export function useHistoryFeed(enabled:boolean,key:string,filters:Filters){
 const {search,language,source}=filters;
 const [items,setItems]=useState<HistoryItem[]>([]),[total,setTotal]=useState(0),[allTotal,setAllTotal]=useState(0),[loading,setLoading]=useState(false),[error,setError]=useState(''),[hasMore,setHasMore]=useState(false);
 const cursor=useRef<string|null>(null),busy=useRef(false),generation=useRef(0),controller=useRef<AbortController|null>(null);
 const fetchPage=useCallback(async(reset:boolean)=>{
  if(!enabled||(!reset&&(busy.current||!cursor.current)))return;
  if(reset){generation.current++;controller.current?.abort();cursor.current=null;setItems([]);setHasMore(false);setTotal(0);setAllTotal(0)}
  const id=generation.current;const current=new AbortController();controller.current=current;busy.current=true;setLoading(true);setError('');
  const params=new URLSearchParams({limit:'50'});
  if(search.trim())params.set('search',search.trim());
  if(language!=='all')params.set('language',language);
  if(source!=='all')params.set('source',source);
  if(!reset&&cursor.current)params.set('cursor',cursor.current);
  try{
    const r=await fetch('/api/v1/transcriptions/page?'+params,{headers:{'X-API-Key':key},signal:current.signal});
    if(!r.ok){const data=await r.json().catch(()=>({detail:r.statusText}));throw new Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail))}
    const data:HistoryPage=await r.json();
    if(id!==generation.current||current.signal.aborted)return;
    cursor.current=data.next_cursor;setHasMore(!!data.next_cursor);
    if(data.total!==null)setTotal(data.total);if(data.all_total!==null)setAllTotal(data.all_total);
    setItems(previous=>{const seen=new Set<string>();return (reset?data.items:[...previous,...data.items]).filter(item=>{if(seen.has(item.id))return false;seen.add(item.id);return true})});
  }catch(e){if(!current.signal.aborted&&id===generation.current)setError(String(e))}
  finally{if(id===generation.current){busy.current=false;setLoading(false)}}
 },[enabled,key,search,language,source]);
 useEffect(()=>{
  if(!enabled){generation.current++;controller.current?.abort();busy.current=false;return}
  generation.current++;controller.current?.abort();cursor.current=null;busy.current=false;setItems([]);setHasMore(false);setError('');setTotal(0);setAllTotal(0);setLoading(true);
  const timer=window.setTimeout(()=>void fetchPage(true),search?250:0);
  return()=>{window.clearTimeout(timer);generation.current++;controller.current?.abort();busy.current=false};
 },[enabled,fetchPage,search]);
 const reload=useCallback(()=>void fetchPage(true),[fetchPage]);
 const loadMore=useCallback(()=>void fetchPage(false),[fetchPage]);
 return {items,total,allTotal,loading,error,hasMore,reload,loadMore};
}
