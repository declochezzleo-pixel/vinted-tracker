// Exécuter avec node test_widget_fr.cjs. Aucun accès au réseau, micro ou carnet.
const assert=require("node:assert/strict"),vm=require("node:vm"),fs=require("node:fs");
const code=fs.readFileSync(__dirname+"/copilot.py","utf8").split('WIDGET = r"""')[1].split('<script>')[1].split('</script>')[0];
function el(props={}) {
  return Object.assign({value:"",textContent:"",hidden:false,children:[],dataset:{},
    append(v){this.children.push(v)},click(){return this.onclick?.()},setAttribute(k,v){this[k]=v},
    addEventListener(){},focus(){},dispatchEvent(){},querySelectorAll(){return []}},props)
}
function run(path="/",storage=new Map(),local=true){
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
  let response={};
  const globals={document,window:{SpeechRecognition:local?Speech:null},AbortSignal,URL,Event,
    location:{pathname:path.split("?")[0],search:path.includes("?")?"?"+path.split("?")[1]:"",assign:dst=>opened.push(dst)},
    sessionStorage:{setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k),removeItem:k=>storage.delete(k)},
    localStorage:{getItem(){},setItem(){}},
    fetch:async(url,params)=>{assert.equal(url,"/api/copilot");requests.push(JSON.parse(params.body));return {ok:true,json:async()=>response}}};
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
  return {node,opened,requests,microphones,speak,type}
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
  console.log("OK · dictée locale simulée, annulation, navigation, brouillons, flux et transfert unique");
})().catch(err=>{console.error(err);process.exitCode=1});
