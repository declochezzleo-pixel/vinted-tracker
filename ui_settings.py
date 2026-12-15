import html
from purchase.db import fetch_all

def page_settings(con, cfg):
    clients = fetch_all(con, "SELECT id,name,session_state,session_updated_at,consent_accepted_at FROM purchase_clients ORDER BY created_at DESC")
    from purchase import link as PL
    if not clients:
        PL.default_code(con)                      # profil créé tout seul : rien à remplir
        clients = fetch_all(con, "SELECT id,name,session_state,session_updated_at,consent_accepted_at FROM purchase_clients ORDER BY created_at DESC")
    c = clients[0]
    linked = bool(c.get("session_state"))
    when = html.escape(str(c.get("session_updated_at") or "")[:16].replace("T", " à "))
    state = (f"<span class='osrc collecte'>Relié</span> <span class='h2s'>dernière connexion le {when} (UTC)</span>"
             if linked else "<span class='osrc observation'>Pas encore relié</span>")
    account = f"""<p>{state}</p>
    <button class='btn pri' type='button' id='vconnect' data-client='{html.escape(c["id"])}'>{'Reconnecter Vinted' if linked else 'Connecter Vinted'}</button>
    <p class='h2s' id='vstatus'>Une fenêtre Chrome s’ouvre : connecte-toi à Vinted comme d’habitude. C’est tout, la liaison se fait toute seule.</p>
    <details><summary class='h2s'>Autre méthode (extension Chrome)</summary>
      <p class='h2s'>Si la fenêtre ne marche pas : <code>chrome://extensions</code> › Mode développeur › Charger l’extension non empaquetée ›
      dossier <code>extension-vinted</code> du projet, puis connecte-toi à vinted.fr.</p></details>
<script>
(()=>{{const b=document.getElementById('vconnect'),out=document.getElementById('vstatus');if(!b)return;
b.onclick=async()=>{{b.disabled=true;out.textContent='Ouverture de Chrome…';
 const id=b.dataset.client;
 try{{const start=await fetch('/api/purchase/connect/start',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});if(!start.ok)throw Error('Connexion impossible');}}
 catch(e){{out.textContent='Erreur : '+e.message;b.disabled=false;return;}}
 const poll=async()=>{{try{{const response=await fetch('/api/purchase/connect/status?client_id='+encodeURIComponent(id)+'&_='+Date.now(),{{signal:AbortSignal.timeout(15000)}});if(!response.ok)throw Error();const s=await response.json();
  out.textContent=s.message||'…';
  if(s.status==='linked'){{setTimeout(()=>location.reload(),1200);return;}}
  if(['error','timeout'].includes(s.status)){{b.disabled=false;return;}}
  setTimeout(poll,1500);}}catch(_){{out.textContent='Connexion non confirmée. Réessaie.';b.disabled=false;}}}};poll();}};}})();
</script>"""
    return f"""<div class='top'><div><h1>Réglages</h1><p class='sub'>Compte Vinted et préférences de la plateforme.</p></div></div>
<div class='card form'><h2>Connexion Vinted</h2><div class='warn'>La session est chiffrée localement. Aucun mot de passe ni moyen de paiement n'est collecté.</div>{account}</div>
<style>.steps{{padding-left:20px;line-height:1.7}}.steps li{{margin:8px 0}}.linkcode{{display:flex;gap:8px;margin-top:6px}}.linkcode input{{flex:1;font:12px ui-monospace,Menlo,monospace}}</style>
<script>
async function post(url,body){{const r=await fetch(url,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});const j=await r.json();if(!r.ok)throw Error(j.error||'Erreur');return j;}}
async function createProfile(){{try{{await post('/api/purchase/clients',{{name:document.getElementById('new_name').value}});location.reload()}}catch(e){{alert(e.message)}}}}
async function createAndConnect(){{const out=document.getElementById('connect_status');try{{const j=await post('/api/purchase/clients',{{name:document.getElementById('new_name').value||'Mon compte Vinted'}});const id=j.client.id;out.textContent='Ouverture de Vinted…';await fetch('/api/purchase/connect/start',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});const poll=async()=>{{const s=await(await fetch('/api/purchase/connect/status?client_id='+encodeURIComponent(id)+'&_='+Date.now())).json();out.textContent=s.message||s.status;if(s.status==='ready'){{await fetch('/api/purchase/connect/finish',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});out.textContent='Vinted connecté.';setTimeout(()=>location.reload(),600)}}else if(s.status==='error'||s.status==='timeout')out.textContent='Erreur : '+s.message;else setTimeout(poll,1500)}};poll()}}catch(e){{out.textContent='Erreur : '+e.message}}}}
async function connectVinted(){{const id=document.getElementById('s_client').value,out=document.getElementById('connect_status');out.textContent='Ouverture de Vinted…';document.getElementById('finish_btn').hidden=false;try{{await fetch('/api/purchase/connect/start',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});out.textContent='Connecte-toi dans la fenêtre Vinted puis clique sur « J’ai terminé ». ';const poll=async()=>{{const s=await(await fetch('/api/purchase/connect/status?client_id='+encodeURIComponent(id)+'&_='+Date.now())).json();if(s.status==='ready'){{out.textContent='Vinted connecté.';setTimeout(()=>location.reload(),600)}}else if(s.status==='error'||s.status==='timeout')out.textContent='Erreur : '+s.message;else setTimeout(poll,1500)}};poll()}}catch(e){{out.textContent='Erreur : '+e.message}}}}
async function finishVinted(){{const id=document.getElementById('s_client').value;document.getElementById('connect_status').textContent='Enregistrement de la session…';await fetch('/api/purchase/connect/finish',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});}}
</script>"""

