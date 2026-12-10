import html
from purchase.db import fetch_all

def page_settings(con, cfg):
    clients = fetch_all(con, "SELECT id,name,session_state,consent_accepted_at FROM purchase_clients ORDER BY created_at DESC")
    opts = ''.join(f'<option value="{html.escape(str(c["id"]))}">{html.escape(str(c["name"]))} — {"connecté" if c.get("session_state") else "non connecté"}</option>' for c in clients)
    if not clients:
        account = "<p class='sub'>Aucun compte configuré. Crée un profil local pour associer ton compte Vinted.</p><form class='form' method='post' action='/purchase/connect/new'><input name='name' placeholder='Nom du profil' value='Mon compte Vinted'><button class='btn pri' type='submit'>Créer mon profil et connecter Vinted</button></form><p class='h2s'>Une fenêtre Vinted s'ouvrira après l'envoi du formulaire.</p>"
    else:
        account = f"""<label>Profil Vinted</label>
        <div style='display:flex;gap:8px;flex-wrap:wrap'><form method='post' action='/purchase/connect/start-form'><select name='client_id'>{opts}</select><button class='btn pri' type='submit'>Connecter Vinted</button></form>
        <form method='post' action='/purchase/connect/finish-form'><select name='client_id'>{opts}</select><button class='btn' type='submit'>J'ai terminé</button></form></div>
        <p class='h2s'>Clique sur « Connecter Vinted », connecte-toi dans la fenêtre, puis clique sur « J'ai terminé ». Le mot de passe n'est jamais enregistré.</p>"""
    return f"""<div class='top'><div><h1>Réglages</h1><p class='sub'>Compte Vinted et préférences de la plateforme.</p></div></div>
<div class='card form'><h2>Connexion Vinted</h2><div class='warn'>La session est chiffrée localement. Aucun mot de passe ni moyen de paiement n'est collecté.</div>{account}</div>
<script>
async function post(url,body){{const r=await fetch(url,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});const j=await r.json();if(!r.ok)throw Error(j.error||'Erreur');return j;}}
async function createProfile(){{try{{await post('/api/purchase/clients',{{name:document.getElementById('new_name').value}});location.reload()}}catch(e){{alert(e.message)}}}}
async function createAndConnect(){{const out=document.getElementById('connect_status');try{{const j=await post('/api/purchase/clients',{{name:document.getElementById('new_name').value||'Mon compte Vinted'}});const id=j.client.id;out.textContent='Ouverture de Vinted…';await fetch('/api/purchase/connect/start',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});const poll=async()=>{{const s=await(await fetch('/api/purchase/connect/status?client_id='+encodeURIComponent(id)+'&_='+Date.now())).json();out.textContent=s.message||s.status;if(s.status==='ready'){{await fetch('/api/purchase/connect/finish',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});out.textContent='Vinted connecté.';setTimeout(()=>location.reload(),600)}}else if(s.status==='error'||s.status==='timeout')out.textContent='Erreur : '+s.message;else setTimeout(poll,1500)}};poll()}}catch(e){{out.textContent='Erreur : '+e.message}}}}
async function connectVinted(){{const id=document.getElementById('s_client').value,out=document.getElementById('connect_status');out.textContent='Ouverture de Vinted…';document.getElementById('finish_btn').hidden=false;try{{await fetch('/api/purchase/connect/start',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});out.textContent='Connecte-toi dans la fenêtre Vinted puis clique sur « J\'ai terminé ». ';const poll=async()=>{{const s=await(await fetch('/api/purchase/connect/status?client_id='+encodeURIComponent(id)+'&_='+Date.now())).json();if(s.status==='ready'){{out.textContent='Vinted connecté.';setTimeout(()=>location.reload(),600)}}else if(s.status==='error'||s.status==='timeout')out.textContent='Erreur : '+s.message;else setTimeout(poll,1500)}};poll()}}catch(e){{out.textContent='Erreur : '+e.message}}}}
async function finishVinted(){{const id=document.getElementById('s_client').value;document.getElementById('connect_status').textContent='Enregistrement de la session…';await fetch('/api/purchase/connect/finish',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});}}
</script>"""

