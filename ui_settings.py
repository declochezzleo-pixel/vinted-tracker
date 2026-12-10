import html
from purchase.db import fetch_all

def page_settings(con, cfg):
    clients = fetch_all(con, "SELECT id,name,session_state,session_updated_at,consent_accepted_at FROM purchase_clients ORDER BY created_at DESC")
    from purchase import link as PL
    if not clients:
        account = "<p class='sub'>Aucun profil. Crée-le pour obtenir ton code de liaison.</p><form class='form' method='post' action='/purchase/link/new'><input name='name' placeholder='Nom du profil' value='Mon compte Vinted'><button class='btn pri' type='submit'>Créer mon profil</button></form>"
    else:
        c = clients[0]
        code = PL.code_for(con, c["id"])
        state = (f"<span class='osrc collecte'>Relié</span> <span class='h2s'>session reçue le {html.escape(str(c.get('session_updated_at') or '')[:16].replace('T', ' à '))} (UTC), resynchronisée toutes les 6 h</span>"
                 if c.get("session_state") else "<span class='osrc observation'>Pas encore relié</span>")
        account = f"""<p>{state}</p>
        <ol class='steps'>
          <li>Dans Chrome, ouvre <code>chrome://extensions</code>, active <b>Mode développeur</b> (en haut à droite), clique sur
              <b>Charger l’extension non empaquetée</b> et choisis le dossier <code>extension-vinted</code> de ton projet
              (Bureau › vinted-tracker). <a class='lk' href='/extension-vinted.zip'>Ou télécharge-la ici.</a></li>
          <li>Connecte-toi normalement sur <a href='https://www.vinted.fr' target='_blank' rel='noopener'>vinted.fr</a> dans ce Chrome.
              La liaison se fait toute seule, puis toutes les 6 h. Recharge cette page pour voir « Relié ».</li>
        </ol>
        <details><summary class='h2s'>Code de liaison (si besoin)</summary>
          <div class='linkcode'><input id='lcode' readonly value='{html.escape(code or "")}'><button class='btn' type='button'
          onclick="navigator.clipboard.writeText(document.getElementById('lcode').value);this.textContent='Copié'">Copier</button></div></details>
        <p class='h2s'>Pourquoi pas une fenêtre de connexion ? Vinted bloque la connexion dans un navigateur automatisé.
        L’extension reprend la session de ton vrai Chrome : ton mot de passe ne passe jamais par le tracker, et le code ne
        fonctionne que sur cet ordinateur (localhost). Garde ce code pour toi.</p>"""
    return f"""<div class='top'><div><h1>Réglages</h1><p class='sub'>Compte Vinted et préférences de la plateforme.</p></div></div>
<div class='card form'><h2>Connexion Vinted</h2><div class='warn'>La session est chiffrée localement. Aucun mot de passe ni moyen de paiement n'est collecté.</div>{account}</div>
<style>.steps{{padding-left:20px;line-height:1.7}}.steps li{{margin:8px 0}}.linkcode{{display:flex;gap:8px;margin-top:6px}}.linkcode input{{flex:1;font:12px ui-monospace,Menlo,monospace}}</style>
<script>
async function post(url,body){{const r=await fetch(url,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});const j=await r.json();if(!r.ok)throw Error(j.error||'Erreur');return j;}}
async function createProfile(){{try{{await post('/api/purchase/clients',{{name:document.getElementById('new_name').value}});location.reload()}}catch(e){{alert(e.message)}}}}
async function createAndConnect(){{const out=document.getElementById('connect_status');try{{const j=await post('/api/purchase/clients',{{name:document.getElementById('new_name').value||'Mon compte Vinted'}});const id=j.client.id;out.textContent='Ouverture de Vinted…';await fetch('/api/purchase/connect/start',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});const poll=async()=>{{const s=await(await fetch('/api/purchase/connect/status?client_id='+encodeURIComponent(id)+'&_='+Date.now())).json();out.textContent=s.message||s.status;if(s.status==='ready'){{await fetch('/api/purchase/connect/finish',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});out.textContent='Vinted connecté.';setTimeout(()=>location.reload(),600)}}else if(s.status==='error'||s.status==='timeout')out.textContent='Erreur : '+s.message;else setTimeout(poll,1500)}};poll()}}catch(e){{out.textContent='Erreur : '+e.message}}}}
async function connectVinted(){{const id=document.getElementById('s_client').value,out=document.getElementById('connect_status');out.textContent='Ouverture de Vinted…';document.getElementById('finish_btn').hidden=false;try{{await fetch('/api/purchase/connect/start',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});out.textContent='Connecte-toi dans la fenêtre Vinted puis clique sur « J\'ai terminé ». ';const poll=async()=>{{const s=await(await fetch('/api/purchase/connect/status?client_id='+encodeURIComponent(id)+'&_='+Date.now())).json();if(s.status==='ready'){{out.textContent='Vinted connecté.';setTimeout(()=>location.reload(),600)}}else if(s.status==='error'||s.status==='timeout')out.textContent='Erreur : '+s.message;else setTimeout(poll,1500)}};poll()}}catch(e){{out.textContent='Erreur : '+e.message}}}}
async function finishVinted(){{const id=document.getElementById('s_client').value;document.getElementById('connect_status').textContent='Enregistrement de la session…';await fetch('/api/purchase/connect/finish',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'client_id='+encodeURIComponent(id)}});}}
</script>"""

