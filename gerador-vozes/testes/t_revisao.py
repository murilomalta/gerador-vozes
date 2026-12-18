"""Testes da revisão, SEM gastar crédito: o HeyGen é trocado por um falso que devolve tons do ffmpeg."""
import sys, json, shutil, subprocess, threading, time, base64, io, zipfile, urllib.request, http.client
sys.argv = ["x", "--sem-navegador", "--porta=8799"]
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # pasta do app, onde quer que esteja
import app
# 25/11/2026: o teste usa o HeyGen DE MENTIRA, nunca a conta escolhida no app (com a ElevenLabs escolhida ele chamava a API de verdade)
app.motor = lambda: {"tipo": "heygen", "conta": "heygen", "chave": None, "modelo": "padrao"}

OK, FALHA = [], []
def confere(nome, cond, extra=""):
    (OK if cond else FALHA).append(nome)
    print(("  OK   " if cond else "  FALHA ") + nome + (f"  ({extra})" if extra else ""))

def tom(destino, seg=1.0, hz=440):
    subprocess.run([str(app.FFMPEG), "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration={seg}",
                    "-c:a", "libmp3lame", str(destino)], check=True, creationflags=app.SEM_JANELA)

# ---- HeyGen falso
CHAMADAS = []
class M:
    falhar_na = None
    def call(self, nome, args, tentativas=1):
        CHAMADAS.append(args.get("text", ""))
        if M.falhar_na is not None and len(CHAMADAS) == M.falhar_na:
            raise RuntimeError("internet caiu (simulado)")
        return {"audio_url": "fake://" + str(len(CHAMADAS)), "engine": "elevenlabs"}
class H: m = M()
app.hg = lambda: H()
app.baixar = lambda url, destino: tom(destino, 0.6, 300 + 50 * (len(CHAMADAS) % 8))
app.clonar = lambda i, n, log: "voz-" + i.split(":")[-1][:10]
app.chave = lambda: True

def limpa(nome):
    p = app.SAIDA / nome
    shutil.rmtree(p, ignore_errors=True)
    return p

print("1) apóstrofo no nome do projeto e do personagem (montar / juntar)")
pasta = limpa("Doug's VSL"); pasta.mkdir()
falas = [{"personagem": "O'BRIEN", "texto": "a"}, {"personagem": "ANA", "texto": "b"}]
for n, f in enumerate(falas, 1):
    tom(pasta / app.nome_arquivo(n, f["personagem"]), 1.0)
r = app.montar(pasta, falas, lambda m: None)
confere("montar com apóstrofo gera mp3 + xml", r and (pasta / "roteiro completo.mp3").exists() and (pasta / "Doug's VSL.xml").exists())
a, b = pasta / "pa'1.mp3", pasta / "pa'2.mp3"; tom(a, 0.5); tom(b, 0.5)
app.juntar([a, b], pasta / "junto'x.mp3")
confere("juntar com apóstrofo", (pasta / "junto'x.mp3").exists() and abs(app.duracao(pasta / "junto'x.mp3") - 1.0) < 0.15)
shutil.rmtree(pasta)

print("2) Gerar parado no meio: fala não refeita guarda o texto DO ÁUDIO; o áudio trocado entra no Desfazer")
pasta = limpa("zz gerar")
mapa = {"A": {"id": "lib:x", "nome": "A"}, "B": {"id": "lib:y", "nome": "B"}}
v1 = [{"personagem": "A", "texto": "Um texto."}, {"personagem": "B", "texto": "Dois texto."}, {"personagem": "A", "texto": "Tres texto."}]
app.TRABALHO.update(rodando=True); app.gerar("zz gerar", v1, mapa)
confere("1ª geração: 3 falas", len(app.TRABALHO["arquivos"]) == 3, app.TRABALHO["log"][-1])
v2 = [{"personagem": "A", "texto": "Um texto MUDADO."}, {"personagem": "B", "texto": "Dois texto."}, {"personagem": "A", "texto": "Tres MUDADO."}]
orig = app.hg
class M2(M):
    def call(self, nome, args, tentativas=1):
        r = M.call(self, nome, args); app.TRABALHO["parar"] = True; return r   # ele clica em Parar durante a 1ª
class H2: m = M2()
app.hg = lambda: H2()
app.TRABALHO.update(rodando=True); app.gerar("zz gerar", v2, mapa); app.hg = orig
pj = json.loads((pasta / "projeto.json").read_text(encoding="utf-8"))
confere("fala 1 (refeita) com texto novo", pj["falas"][0]["texto"] == "Um texto MUDADO.")
confere("fala 3 (não refeita, áudio velho) continua com o texto velho", pj["falas"][2]["texto"] == "Tres texto.", pj["falas"][2]["texto"])
confere("áudio velho da fala 1 entrou no Desfazer", len(pj["versoes"].get("001 - A.mp3", [])) == 1)
confere("rodando voltou a False", app.TRABALHO["rodando"] is False)

print("3) título só com pontos não sai da pasta saida")
app.TRABALHO.update(rodando=True); app.gerar("..", [{"personagem": "A", "texto": "x."}], mapa)
confere("título '..' vira pasta própria dentro de saida", app.SAIDA.resolve() in pathlib_parent(app.TRABALHO["pasta"]) if (pathlib_parent := (lambda s: __import__("pathlib").Path(s).resolve().parents)) else False, app.TRABALHO["pasta"])
confere("nada de projeto.json solto em saida", not (app.SAIDA / "projeto.json").exists())
shutil.rmtree(app.TRABALHO["pasta"], ignore_errors=True)

print("4) sintetizar: parte já paga é reaproveitada depois de um erro")
app.LIMITE = 20
CHAMADAS.clear(); M.falhar_na = 2
dest = pasta / "_s.mp3"
try:
    app.sintetizar("Primeira frase longa. Segunda frase longa.", "v1", dest, lambda m: None, "t")
    confere("devia ter falhado", False)
except RuntimeError:
    pass
M.falhar_na = None; n_antes = len(CHAMADAS)
app.sintetizar("Primeira frase longa. Segunda frase longa.", "v1", dest, lambda m: None, "t")
partes = app.dividir("Primeira frase longa. Segunda frase longa.")
confere("parte 1 (já paga) não foi pedida de novo", CHAMADAS.count(partes[0]) == 1 and len(CHAMADAS) - n_antes == len(partes) - 1,
        f"{len(partes)} partes, 2ª tentativa pediu {len(CHAMADAS) - n_antes}")
confere("áudio juntado existe", dest.exists())
app.LIMITE = 2500

print("5) Corrigir: erro DEPOIS de pagar guarda o áudio como (não aplicada)")
pj = app.carregar_projeto(pasta)
real = app.guardar_versao
app.guardar_versao = lambda *a: (_ for _ in ()).throw(PermissionError("arquivo aberto (simulado)"))
app.TRABALHO.update(rodando=True)
app.regravar("zz gerar", [{"n": 1, "texto": "Dois texto totalmente outro agora sim.", "inteira": True}], {})
app.guardar_versao = real
nao = list((pasta / "versões antigas").glob("*não aplicada*"))
confere("áudio pago ficou guardado", len(nao) == 1, [p.name for p in nao])

print("6) Desfazer com montagem falhando: avisa, não dá erro")
real_m = app.montar
app.montar = lambda *a, **k: (_ for _ in ()).throw(PermissionError("roteiro completo aberto no Premiere (simulado)"))
r = app.voltar_versao("zz gerar", 0)
app.montar = real_m
confere("voltar devolve ok + aviso", r.get("ok") and "aviso" in r, r.get("aviso", "")[:60])

print("7) caminho_audio não sai das pastas")
confere("lib:..\\..\\ recusado", app.caminho_audio("lib:..\\..\\app.py") is None)
confere("saida:../x recusado", app.caminho_audio("saida:../app.py") is None)
confere("saida normal aceito", app.caminho_audio("saida:zz gerar/001 - A.mp3") is not None)

print("8) Word: Shift+Enter (w:br) separa o personagem da fala")
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
doc = f'<w:document {W}><w:body><w:p><w:r><w:t>JOHN:</w:t><w:br/><w:t>Hello there.</w:t></w:r></w:p><w:p><w:r><w:t>MARY: Hi.</w:t></w:r></w:p></w:body></w:document>'
buf = io.BytesIO(); z = zipfile.ZipFile(buf, "w"); z.writestr("word/document.xml", doc); z.close()
falas = app.ler_roteiro(app.texto_do_arquivo("c.docx", buf.getvalue()))
confere("JOHN e MARY separados", [f["personagem"] for f in falas] == ["JOHN", "MARY"] and falas[0]["texto"] == "Hello there.", falas)

print("9) servidor: dois cliques em Gerar ao mesmo tempo, pedido de fora, áudio por pedaço, anexo com nome repetido")
INICIOS = []
def gerar_lento(*a):
    INICIOS.append(1); time.sleep(1.5); app.TRABALHO["rodando"] = False
app.gerar = gerar_lento
# 27/11/2026: a rota agora confere se o HeyGen está conectado; aqui ele está (de mentira)
app.info_contas = lambda forcar=False: ([{"id": "heygen", "tipo": "heygen", "nome": "HeyGen", "creditos": 1000}], [])
srv = app.Servidor(("127.0.0.1", 8799), app.Tela); threading.Thread(target=srv.serve_forever, daemon=True).start()
def post(caminho, corpo, tipo="application/json", origem=None):
    c = http.client.HTTPConnection("127.0.0.1", 8799, timeout=10)
    h = {"Content-Type": tipo}
    if origem: h["Origin"] = origem
    c.request("POST", caminho, json.dumps(corpo).encode(), h); r = c.getresponse(); return r.status, r.read()
res = []
ts = [threading.Thread(target=lambda: res.append(post("/api/gerar", {"titulo": "x", "falas": [], "mapa": {}})[0])) for _ in range(5)]
[t.start() for t in ts]; [t.join() for t in ts]
time.sleep(0.3)
confere("5 cliques simultâneos = 1 geração só", len(INICIOS) == 1 and sorted(res).count(200) == 1, f"inícios={len(INICIOS)} respostas={sorted(res)}")
time.sleep(1.6)
confere("site de fora (text/plain) recusado", post("/api/gerar", {}, tipo="text/plain")[0] == 403)
confere("site de fora (Origin) recusado", post("/api/parar", {}, origem="https://site-mal.com")[0] == 403)
confere("a própria tela aceita", post("/api/parar", {}, origem="http://127.0.0.1:8799")[0] == 200)
app.TRABALHO["parar"] = False
def get(caminho, rng=None):
    c = http.client.HTTPConnection("127.0.0.1", 8799, timeout=10); c.request("GET", caminho, headers={"Range": rng} if rng else {})
    r = c.getresponse(); return r.status, r.getheader("Content-Range"), len(r.read())
u = "/audio?id=" + urllib.parse.quote("saida:zz gerar/001 - A.mp3")
tam = (pasta / "001 - A.mp3").stat().st_size
confere("Range normal", get(u, "bytes=100-199")[0::2] == (206, 100))
s, cr, n = get(u, "bytes=-50"); confere("Range dos últimos 50 bytes", s == 206 and n == 50 and cr.startswith(f"bytes {tam-50}-"), cr)
confere("Range fora do arquivo = 416", get(u, f"bytes={tam+10}-")[0] == 416)
confere("sem Range = arquivo todo", get(u)[0::2] == (200, tam))
confere("áudio inexistente = 404", get("/audio?id=" + urllib.parse.quote("lib:nao existe.mp3"))[0] == 404)
nome = "zz teste anexo.mp3"
for p in app.ANEXOS.glob("zz teste anexo*"): p.unlink()
# "pessoal": nunca grava na biblioteca da EQUIPE (Google Drive de todo mundo) durante o teste
ids = [json.loads(post("/api/anexar", {"nome": nome, "dados": base64.b64encode(d).decode(), "pessoal": True})[1])["id"] for d in (b"AAA", b"BBB", b"AAA")]
confere("mesmo nome, outro áudio = outro arquivo", ids[0] != ids[1] and ids[2] == ids[0], ids)
for p in app.ANEXOS.glob("zz teste anexo*"): p.unlink()
st, _ = post("/api/anexar", {"nome": "virus.exe", "dados": base64.b64encode(b"MZ").decode(), "pessoal": True})
confere("anexar .exe recusado", st == 400)
st, _ = post("/api/biblioteca_config", {"pasta": "C:\\"})
confere("biblioteca = C:\\ recusada", st == 400)
c = http.client.HTTPConnection("127.0.0.1", 8799, timeout=10); c.request("GET", "/api/projetos", headers={"Host": "site-mal.com:8799"})
confere("Host estranho recusado (DNS rebinding)", c.getresponse().status == 403)
confere("áudio .py recusado", get("/audio?id=" + urllib.parse.quote("saida:../app.py"))[0] == 404)
srv.shutdown()

shutil.rmtree(pasta, ignore_errors=True)
print(f"\n{len(OK)} OK, {len(FALHA)} falha(s)", FALHA)
