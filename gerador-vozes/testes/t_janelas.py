import subprocess, sys, time, urllib.request, json
import os
PY = sys.executable   # o mesmo Python que está rodando o teste
APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")
PORTA = 8768
B = f"http://127.0.0.1:{PORTA}"
def get(c):
    return json.loads(urllib.request.urlopen(B + c, timeout=5).read())
def fechar(j):
    r = urllib.request.Request(B + "/api/fechando?j=" + j, data=b"", method="POST", headers={"Origin": B})
    urllib.request.urlopen(r, timeout=5).read()
def vivo_agora():
    try: get("/api/vivo?j=X"); return True
    except Exception: return False
proc = subprocess.Popen([PY, APP, "--sem-navegador", f"--porta={PORTA}", "--sem-atualizar", "--grace=2", "--sai-ao-fechar"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
ok = True
try:
    for _ in range(40):
        try: get("/api/vivo?j=A"); break
        except Exception: time.sleep(0.5)
    get("/api/vivo?j=B")                       # duas janelas abertas: A e B
    fechar("A")                                # fecha a A
    time.sleep(5)                              # bem mais que o grace de 2 s
    r1 = proc.poll() is None
    print("fechou UMA de duas janelas -> servidor continua vivo:", r1); ok &= r1
    get("/api/vivo?j=B")
    fechar("B")                                # fecha a última
    time.sleep(5)
    r2 = proc.poll() is not None
    print("fechou a ÚLTIMA janela -> servidor desligou:", r2); ok &= r2
finally:
    if proc.poll() is None: proc.kill()
print("RESULTADO:", "OK" if ok else "FALHOU")
