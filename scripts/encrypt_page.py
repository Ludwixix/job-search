#!/usr/bin/env python3
"""Password-protect the Command Center so it can be hosted on any PUBLIC static host.

    python3 scripts/encrypt_page.py "my passphrase"      # or JCC_PASSPHRASE=... python3 scripts/encrypt_page.py

Output: app/protected/index.html  – contains only AES-256-GCM ciphertext (PBKDF2-SHA256, 600k iterations)
plus a tiny password prompt. Decryption happens in the visitor's browser (WebCrypto); the host never sees
the passphrase or your data. Anyone without the passphrase sees only ciphertext.
"""
import base64, os, sys
from pathlib import Path
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ROOT = Path(__file__).resolve().parent.parent
ITER = 600_000
pw_file = ROOT / "data" / ".jcc_passphrase"
pw_str = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("JCC_PASSPHRASE", "")
if not pw_str and pw_file.exists():
    pw_str = pw_file.read_text().strip()
pw = pw_str.encode()
if len(pw) < 6:
    sys.exit("Passphrase must be at least 6 characters.")
if len(pw) < 12:
    print("Warning: passphrase is under 12 characters; consider a longer passphrase for public hosting.", file=sys.stderr)
plain = (ROOT / "app" / "command_center.html").read_bytes()
salt, iv = os.urandom(16), os.urandom(12)
key = PBKDF2HMAC(hashes.SHA256(), 32, salt, ITER).derive(pw)
ct = AESGCM(key).encrypt(iv, plain, None)
b = lambda x: base64.b64encode(x).decode()

PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Private</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0f1420;color:#e8edf7;font:15px system-ui,sans-serif}
form{background:#171e2e;border:1px solid #2a3550;border-radius:14px;padding:28px;width:min(92vw,340px)}h1{font-size:18px;margin:0 0 14px}
input,button{width:100%;padding:10px;border-radius:8px;border:1px solid #2a3550;background:#0f1420;color:inherit;font:inherit;box-sizing:border-box}
button{background:#5b9dff;color:#07101f;font-weight:600;margin-top:10px;cursor:pointer}#e{color:#ff6b6b;font-size:13px;min-height:18px;margin-top:8px}</style></head>
<body><form id="f"><h1>🔒 Job Command Center</h1><input id="p" type="password" placeholder="Passphrase" autocomplete="current-password" autofocus>
<button>Unlock</button><div id="e"></div></form>
<script>
const D={s:"__SALT__",i:"__IV__",c:"__CT__",n:__ITER__};
const u=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
document.getElementById('f').onsubmit=async ev=>{ev.preventDefault();const e=document.getElementById('e');e.textContent='Unlocking…';
try{const k=await crypto.subtle.importKey('raw',new TextEncoder().encode(document.getElementById('p').value),'PBKDF2',false,['deriveKey']);
const key=await crypto.subtle.deriveKey({name:'PBKDF2',salt:u(D.s),iterations:D.n,hash:'SHA-256'},k,{name:'AES-GCM',length:256},false,['decrypt']);
const pt=await crypto.subtle.decrypt({name:'AES-GCM',iv:u(D.i)},key,u(D.c));
document.open();document.write(new TextDecoder().decode(pt));document.close();}
catch(x){e.textContent='Wrong passphrase.';}};
</script></body></html>"""
out = ROOT / "app" / "protected"
out.mkdir(exist_ok=True)
html = PAGE.replace("__SALT__", b(salt)).replace("__IV__", b(iv)).replace("__CT__", b(ct)).replace("__ITER__", str(ITER))
(out / "index.html").write_text(html)
print(f"wrote {out/'index.html'} ({len(html)//1024} KB)")
