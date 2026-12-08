const $=(s,r=document)=>r.querySelector(s);
const h=(t,a={},...k)=>{const e=document.createElement(t);for(const[x,v]of Object.entries(a))x==="class"?e.className=v:x.startsWith("on")?e.addEventListener(x.slice(2),v):e.setAttribute(x,v);k.flat().forEach(c=>e.append(c?.nodeType?c:document.createTextNode(c??"")));return e};
const Auth={
  get token(){return sessionStorage.getItem("t")},
  get user(){return sessionStorage.getItem("u")},
  get claims(){try{return JSON.parse(atob(this.token.split(".")[1].replace(/-/g,"+").replace(/_/g,"/")))}catch{return null}},
  async login(u,p){const r=await fetch("/api/auth/login/",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({username:u,password:p})});
    if(!r.ok)throw new Error("Invalid username or password");sessionStorage.setItem("t",(await r.json()).access);sessionStorage.setItem("u",u)},
  logout(){sessionStorage.clear();location.reload()}
};
async function api(path,opt={}){const t0=performance.now();
  const r=await fetch(path,{...opt,headers:{"Content-Type":"application/json",Authorization:"Bearer "+Auth.token,...opt.headers}});
  let body=null;try{body=await r.json()}catch{}
  if(r.status===401&&Auth.token){toast("Session expired, please sign in again","bad");sessionStorage.clear();setTimeout(()=>location.reload(),1200)}
  return{ok:r.ok,status:r.status,ms:Math.round(performance.now()-t0),body}}
const list=b=>b?.results??(Array.isArray(b)?b:[]);
function toast(msg,kind){let t=$("#toast");if(!t)document.body.append(t=h("div",{id:"toast"}));const d=h("div",{},msg);t.append(d);setTimeout(()=>d.remove(),4500)}
function live(kinds,onEvent,replay=0,onState=()=>{}){
  const es=new EventSource(`/api/v1/stream/?access_token=${Auth.token}&replay=${replay}`);
  es.onopen=()=>onState(true);es.onerror=()=>onState(false);
  kinds.forEach(k=>es.addEventListener(k,e=>onEvent(k,JSON.parse(e.data))));return es}
function lineChart(svg,vals){const W=600,H=150,P=8;if(!vals.length){svg.replaceChildren();return}
  const mx=Math.max(...vals,1),x=i=>P+i*(W-2*P)/Math.max(vals.length-1,1),y=v=>H-P-v/mx*(H-2*P);
  const d=vals.map((v,i)=>`${i?"L":"M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
  svg.setAttribute("viewBox",`0 0 ${W} ${H}`);svg.setAttribute("preserveAspectRatio","none");
  svg.innerHTML=`<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0e7c86" stop-opacity=".35"/><stop offset="1" stop-color="#0e7c86" stop-opacity="0"/></linearGradient></defs><path class="a" d="${d}L${x(vals.length-1)},${H}L${x(0)},${H}Z"/><path class="l" d="${d}"/>`}
const copy=(t)=>navigator.clipboard?.writeText(t).then(()=>toast("Copied"));

/* Light/dark switch: light by default, choice remembered in this browser. */
(function(){const KEY="theme",root=document.documentElement;
  const get=()=>{try{return localStorage.getItem(KEY)}catch{return null}};
  const apply=t=>{t==="dark"?root.setAttribute("data-theme","dark"):root.removeAttribute("data-theme")};
  apply(get());
  const btn=h("button",{class:"theme-toggle",type:"button"});
  const label=()=>{const d=root.getAttribute("data-theme")==="dark";btn.textContent=d?"Light mode":"Dark mode";btn.setAttribute("aria-label",d?"Switch to light mode":"Switch to dark mode")};
  btn.onclick=()=>{const next=root.getAttribute("data-theme")==="dark"?"light":"dark";apply(next);try{localStorage.setItem(KEY,next)}catch{}label()};
  label();
  const host=document.querySelector("header .row")||document.querySelector("header");if(host)host.append(btn);
})();
