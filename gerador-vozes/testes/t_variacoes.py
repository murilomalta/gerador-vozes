"""5 versões da frase selecionada (09/11/2026), com HeyGen FALSO: plano/custo, 5 pedidos diferentes, emenda só da frase."""
import sys, json, shutil, subprocess, pathlib, time
sys.argv = ["x", "--sem-navegador"]
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # pasta do app, onde quer que esteja
import app
# 25/11/2026: o teste usa o HeyGen DE MENTIRA, nunca a conta escolhida no app (com a ElevenLabs escolhida ele chamava a API de verdade)
app.motor = lambda: {"tipo": "heygen", "conta": "heygen", "chave": None, "modelo": "padrao"}
OK, F = [], []
def conf(n, c, x=""):
    (OK if c else F).append(n); print(("  OK   " if c else "  FALHA ") + n + (f"  ({x})" if x != "" else ""))
CH, FR = [], []
def tom(d, s=0.8, h=400):
    subprocess.run([str(app.FFMPEG), "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={h}:duration={s}", "-ac", "1", "-c:a", "libmp3lame", str(d)], check=True, creationflags=app.SEM_JANELA)
class M:
    def call(self, nome, a, tentativas=1):
        CH.append((nome, a.get("text"), a.get("voiceId"))); FR.append(a.get("forceRegenerate")); return {"audio_url": "fake://x", "engine": "elevenlabs"}
class H: m = M()
app.hg = lambda: H(); app.baixar = lambda u, d: tom(d, 1.2, 300 + 40 * len(CH)); app.clonar = lambda i, n, log: i.split(":")[-1]
titulo = "zz variacoes"; p = app.SAIDA / titulo; shutil.rmtree(p, ignore_errors=True)
mapa = {"A": {"id": "hg:va", "nome": "A"}}
texto = "First sentence here. Second one is the bad one. Third goes last."
app.gerar(titulo, [{"personagem": "A", "texto": texto}], mapa)
arq = p / app.nome_arquivo(1, "A"); tom(arq, 6.0); CH.clear()
pj = app.carregar_projeto(p); pj["falas"][0]["texto"] = texto; app.salvar_projeto(p, pj)

print("plano (sem gastar)")
ini = texto.index("bad"); pl = app.plano_variacoes(titulo, 0, ini, ini + 3, qtd=3)
conf("seleção no meio pega a frase inteira", pl["texto"] == "Second one is the bad one." and (pl["o1"], pl["o2"]) == (1, 1), pl)
conf("custo = 3 × frase", pl["chars"] == 3 * len("Second one is the bad one."), pl["chars"])
pl2 = app.plano_variacoes(titulo, 0, texto.index("here"), texto.index("Third") + 3)
conf("seleção atravessando 3 frases", (pl2["o1"], pl2["o2"]) == (0, 2), pl2)
conf("plano não chamou o HeyGen", CH == [])
try: app.plano_variacoes(titulo, 0, 5, 5); conf("seleção vazia recusada", False)
except RuntimeError: conf("seleção vazia recusada", True)

print("gerar 5")
app.VARIACOES.update(rodando=True, feitas=0, total=5, itens=[], erro="", gasto=0, parar=False)
FR.clear(); app.gerar_variacoes(titulo, pl)
conf("3 pedidos, todos com a frase e a voz certas", len(CH) == 3 and all(c == ("create_speech_without_player", pl["texto"], "va") for c in CH), CH[:1])
conf("3 arquivos diferentes", len({i["arquivo"] for i in app.VARIACOES["itens"]}) == 3 and all((p / "_variacoes" / i["arquivo"]).exists() for i in app.VARIACOES["itens"]))
conf("gasto contado", app.VARIACOES["gasto"] == pl["chars"], app.VARIACOES["gasto"])
conf("pede áudio novo (sem cache) em toda versão", FR == [True] * 3, FR)
print("jeito de falar")
pt = app.plano_variacoes(titulo, 0, ini, ini + 3, qtd=3, tom="whispering, [excited]; breathless")
conf("vira marcações", pt["tags"] == "[whispering] [excited] [breathless] ", pt["tags"])
conf("custo conta as marcações", pt["chars"] == 3 * len(pt["tags"] + pt["texto"]), pt["chars"])
CH.clear(); app.VARIACOES.update(rodando=True, feitas=0, itens=[], erro="", gasto=0, parar=False); app.gerar_variacoes(titulo, pt)
conf("texto enviado com as marcações na frente", CH and CH[0][1] == pt["tags"] + pt["texto"], CH[:1])
conf("tom vazio = sem marcação", app.plano_variacoes(titulo, 0, ini, ini + 3, tom="  , ")["tags"] == "")
CH.clear(); FR.clear()
conf("terminou e sem erro", not app.VARIACOES["rodando"] and not app.VARIACOES["erro"], app.VARIACOES["erro"])
conf("tocável pela tela", all(app.caminho_audio(i["id"]) for i in app.VARIACOES["itens"]))

print("uma por vez (padrão) e pela frase verde")
p1 = app.plano_variacoes(titulo, 0, 0, 0, o=2)
conf("frase pelo número", (p1["o1"], p1["o2"], p1["texto"], p1["qtd"]) == (2, 2, "Third goes last.", 1), p1)
conf("custo de 1 versão", p1["chars"] == len("Third goes last."), p1["chars"])
try: app.plano_variacoes(titulo, 0, 0, 0, o=9); conf("frase inexistente recusada", False)
except RuntimeError: conf("frase inexistente recusada", True)
CH.clear(); app.VARIACOES.update(rodando=True, feitas=0, itens=[], erro="", gasto=0, parar=False); app.gerar_variacoes(titulo, p1)
app.VARIACOES["rodando"] = True; app.gerar_variacoes(titulo, p1)
ks = [i["k"] for i in app.VARIACOES["itens"]]
conf("2 cliques = versões 1 e 2 na mesma lista, 1 pedido cada", ks == [1, 2] and len(CH) == 2, ks)
print("parar no meio")
CH.clear(); app.VARIACOES.update(rodando=True, feitas=0, itens=[], erro="", gasto=0, parar=False)
orig = app.baixar
def baixar_e_parar(u, d): orig(u, d); app.VARIACOES["parar"] = True
app.baixar = baixar_e_parar; app.gerar_variacoes(titulo, pl); app.baixar = orig
conf("parou depois da 1ª", len(CH) == 1 and len(app.VARIACOES["itens"]) == 1, len(CH))

print("usar uma versão")
al = {"confianca": 0.95, "dur": 6.0, "frases": [{"a": 0.0, "b": 2.0, "ini": 0.05, "fim": 1.9}, {"a": 2.0, "b": 4.0, "ini": 2.1, "fim": 3.9}, {"a": 4.0, "b": 6.0, "ini": 4.1, "fim": 5.9}]}
app.alinhar_fala = lambda *a, **k: al
antes = arq.read_bytes(); escolhida = sorted((p / "_variacoes").glob("*v2.mp3"))[0].name
r = app.usar_variacao(titulo, 0, 1, 1, escolhida)
conf("aplicou", r.get("ok"), r)
conf("áudio mudou", arq.read_bytes() != antes)
d = app.duracao(arq); conf("só a frase 2 trocada (6 s - 2 s + ~1,2 s)", 4.6 < d < 5.6, d)
pj = app.carregar_projeto(p); conf("versão anterior guardada (Desfazer)", len(pj["versoes"].get(arq.name, [])) == 1)
conf("texto não mudou", pj["falas"][0]["texto"] == texto)
ap = app.alinhamento_pronto(p, pj["falas"][0])
conf("análise atualizada sem ouvir de novo", ap is not None, ap and ap.get("dur"))
if ap:
    dl = ap["dur"] - 6.0
    conf("frase 1 igual", ap["frases"][0]["a"] == 0.0 and ap["frases"][0]["b"] == 2.0, ap["frases"][0])
    conf("frase 3 andou a diferença", abs(ap["frases"][2]["a"] - (4.0 + dl)) < 0.01 and abs(ap["frases"][2]["b"] - ap["dur"]) < 0.01, (ap["frases"][2], dl))
    conf("frase 2 cabe no trecho novo", 2.0 <= ap["frases"][1]["ini"] < ap["frases"][1]["fim"] <= ap["frases"][2]["a"], ap["frases"][1])
conf("versões pagas continuam na pasta", len(list((p / "_variacoes").glob("*.mp3"))) == 9)
al["confianca"] = 0.3
try: app.usar_variacao(titulo, 0, 1, 1, escolhida); conf("ouvido incerto recusa a emenda", False)
except RuntimeError as e: conf("ouvido incerto recusa a emenda", "segurança" in str(e))
try: app.usar_variacao(titulo, 0, 1, 1, "..\\..\\x.mp3"); conf("nome de arquivo de fora recusado", False)
except RuntimeError: conf("nome de arquivo de fora recusado", True)
shutil.rmtree(p, ignore_errors=True)
print(f"\n{len(OK)} ok, {len(F)} falhas", F)
