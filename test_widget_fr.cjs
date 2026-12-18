// Exécuter avec node test_widget_fr.cjs. Aucun accès au réseau, micro ou carnet.
const assert=require("node:assert/strict"),vm=require("node:vm"),fs=require("node:fs");
const code=fs.readFileSync(__dirname+"/copilot.py","utf8").split('WIDGET = r"""')[1].split('<script>')[1].split('</script>')[0];
function el(props={}) {
  return Object.assign({value:"",textContent:"",hidden:false,children:[],dataset:{},
    append(v){this.children.push(v)},click(){return this.onclick?.()},setAttribute(k,v){this[k]=v},
    addEventListener(){},focus(){},dispatchEvent(){},querySelectorAll(){return []}},props)
}
function run(path="/",storage=new Map(),local=true,rich=false){
  const nodes={},node=k=>nodes[k]??=el(),opened=[],requests=[],microphones=[];
  const root=el({querySelector:node});
  const form=el({elements:new Proxy({},{get:(_,k)=>node("field:"+k)}),closest:()=>node("dlg")});
  node("additem").onclick=()=>node("dlg").open=true;
  const document={readyState:"complete",getElementById:k=>k==="vt-copilot"?{attachShadow:()=>root}:node(k),
    querySelector:k=>k.startsWith("form")?form:null,createElement:()=>el(),addEventListener(){}};
  class Speech{
    static async available(opts){assert.equal(opts.processLocally,true);return "available"}
    get processLocally(){return this.local}
    set processLocally(value){this.local=value}
    start(){assert.equal(this.local,true);microphones.push(this)}
    abort(){}
  }
  let response={};const speeches=[];
  let clock=Date.now();
  const globals={Date:{now:()=>clock},document,window:{SpeechRecognition:local?Speech:null},AbortSignal,URL,Event,
    location:{pathname:path.split("?")[0],search:path.includes("?")?"?"+path.split("?")[1]:"",assign:dst=>opened.push(dst)},
    sessionStorage:{setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k),removeItem:k=>storage.delete(k)},
    localStorage:{getItem(){},setItem(){}},
    fetch:async(url,params)=>{assert.equal(url,"/api/copilot");requests.push(JSON.parse(params.body));return {ok:true,json:async()=>response}}};
  if(rich){
    globals.window.crypto=require('node:crypto').webcrypto;
    globals.window.setTimeout=fn=>setImmediate(fn);
    globals.window.SpeechSynthesisUtterance=class{constructor(text){this.text=text}};
    globals.window.speechSynthesis={
      getVoices:()=>[{lang:'fr-FR',localService:false},{lang:'fr-FR',localService:true}],
      speak:u=>speeches.push(u),cancel:()=>{}
    };
  }
  vm.runInNewContext(code,globals);
  const tick=()=>new Promise(r=>setImmediate(r));
  async function speak(q,data){
    response=data;
    await node("#mic").onclick();
    microphones.at(-1).onresult({results:[[{transcript:q}]]});
    await tick()
  }
  async function type(q,data){
    response=data;node("input").value=q;node("form").onsubmit({preventDefault(){}});await tick();
  }
  return {advance:ms=>{clock+=ms},node,opened,requests,microphones,speak,type,speeches,tick,setResponse:v=>{response=v}}
}
(async()=>{
  let storage=new Map(),app=run("/",storage);
  await app.speak("Ouvre mes ventes",{action:{kind:"page",view:"sales"}});
  assert.deepEqual(app.opened,["/dashboard?tab=ventes"]);
  assert.equal(app.requests[0].question,"Ouvre mes ventes");
  await app.type("ouvre",{action:{kind:"page",view:"https://other.invalid"}});
  assert.equal(app.opened.length,1);
  await app.node("#mic").onclick();
  const old=app.microphones.at(-1);app.node("#close").click();
  old.onresult({results:[[{transcript:"Ouvre mes ventes"}]]});
  assert.equal(app.requests.length,2);
  const off=run("/",new Map(),false);
  await off.node("#mic").onclick();
  assert.equal(off.requests.length,0);
  assert.match(off.node("#log").children.at(-1).textContent,/dictée/);
  const item={kind:"item",fields:{name:"Pull",sale_price:"150",fees:"5",id:"interdit",action:"interdit"}};
  await app.type("Prépare",{context:{key:"brouillon"},options:["Ouvre le formulaire"]});
  await app.speak("Ouvre le formulaire",{action:item});
  assert.equal(app.requests.at(-1).context.key,"brouillon");
  assert.equal(app.opened.at(-1),"/dashboard");
  const next=run("/dashboard",storage);
  assert.equal(storage.size,0);
  assert.equal(next.node("field:name").value,"Pull");
  assert.equal(next.node("field:fees").value,"5");
  assert.equal(next.node("field:id").value,"");
  assert.equal(next.node("field:buy_unknown").checked,true);
  assert.equal(next.node("field:status").value,"vendu");
  assert.equal(next.requests.length,0);
  const filter=run("/filters/new");
  await filter.type("Ouvre le formulaire",{action:{kind:"filter",fields:{search_text:"wax",price_to:"90"}}});
  assert.equal(filter.node("field:price_to").value,"90");
  assert.equal(filter.node("field:name").value,"wax");
  const transfer=run("/dashboard?tab=virements");
  await transfer.type("Ouvre le formulaire",{action:{kind:"transfer",fields:{amount:"39.90"}}});
  assert.equal(transfer.node("field:amount").value,"39.90");
  const feed=run("/feed");
  await feed.type("Cherche",{action:{kind:"search",fields:{query:"manteau",budget:"90"}}});
  assert.equal(feed.node("work-query").value,"manteau");
  assert.equal(feed.node("work-budget").value,"90");
  const store=new Map(), hands=run('/feed',store,true,true);
  hands.node('#launch').click();
  hands.node('#talk').click();await hands.tick();
  hands.setResponse({message:'Virement de 30 €',ticket:'ticket-demo',code:'4321'});
  hands.microphones.at(-1).onresult({results:[[{transcript:'Ajoute un virement de 30 euros'}]]});
  await hands.tick();
  assert.ok(hands.speeches[0].voice.localService);
  assert.ok(!hands.speeches[0].text.includes('4321'));
  hands.speeches[0].onend();await hands.tick();await hands.tick();
  assert.equal(hands.microphones.length,2);
  hands.setResponse({message:'Enregistré et vérifié.'});
  hands.microphones.at(-1).onresult({results:[[{transcript:'Confirme 4321'}]]});
  await hands.tick();
  assert.equal(hands.requests.at(-1).ticket,'ticket-demo');
  assert.match(hands.requests.at(-1).client,/^[a-f0-9]{32}$/);
  hands.node('#talk').click();
  assert.equal(hands.node('#talk')['aria-pressed'],'false');
  await hands.type('mes ventes',{context:{key:'sales',brand:'nike',period:'3 jours'},topic:'sales',message:'Deux ventes'});
  await hands.type('ouvre mon stock',{action:{kind:'page',view:'stock'}});
  const other=run('/dashboard?tab=stock',store,true,true);
  await other.type('et le bénéfice ?', {message:'Test'});
  assert.equal(other.requests[0].context.brand,'nike');
  assert.equal(other.requests[0].context.period,'3 jours');
  assert.equal(other.requests[0].ticket,'');
  const scoped=run('/dashboard',new Map(),true,true);
  await scoped.type('CA sur trois jours',{topic:'revenue',message:'130 €',
      context:{key:'revenue',brand:'nike',period:'3 jours',history:[{key:'sales',period:'hier'}]}});
  assert.equal(scoped.node('header small').textContent,'CA · nike · 3 jours');
  await scoped.type('Pardon ?', {message:'Précise',clarify:true});
  await scoped.type('Et le bénéfice ?', {message:'58 €',topic:'profit',context:{key:'profit',period:'3 jours'}});
  assert.equal(scoped.requests.at(-1).context.history[0].period,'hier');
  scoped.node('#fresh').click();
  await scoped.type('Et hier ?', {message:'Précise',clarify:true});
  assert.deepEqual(scoped.requests.at(-1).context,{});
  assert.equal(scoped.requests.at(-1).topic,'');
  const expired=run('/dashboard',new Map(),true,true);
  await expired.type('ventes',{topic:'sales',context:{key:'sales',period:'hier'},message:'Une vente'});
  expired.advance(1200001);
  await expired.type('et le bénéfice ?', {message:'Précise',clarify:true});
  assert.deepEqual(expired.requests.at(-1).context,{});
  assert.notEqual(expired.requests.at(-1).client,expired.requests[0].client);
  const sim=run('/purchase');
  sim.node('r_mode').value='dry_run';
  await sim.type('simulation',{action:{kind:'simulation',fields:{keywords:'parka',cap:'70'}}});
  assert.equal(sim.node('r_price').value,'70');
  assert.equal(sim.node('r_mode').value,'dry_run');
  assert.equal(sim.node('s_consent').checked,undefined);
  console.log("OK · mains libres, retour audio local, confirmation, contexte et simulation");
  console.log("OK · dictée locale simulée, annulation, navigation, brouillons, flux et transfert unique");
})().catch(err=>{console.error(err);process.exitCode=1});
