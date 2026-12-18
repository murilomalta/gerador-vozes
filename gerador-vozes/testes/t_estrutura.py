"""Mudar a estrutura depois de gerado, com HeyGen falso: só paga o que é novo. Recorte de trecho."""
import sys, json, shutil, subprocess, pathlib
sys.argv = ["x", "--sem-navegador"]
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # pasta do app, onde quer que esteja
import app
# 25/11/2026: o teste usa o HeyGen DE MENTIRA, nunca a conta escolhida no app (com a ElevenLabs escolhida ele chamava a API de verdade)
app.motor = lambda: {"tipo": "heygen", "conta": "heygen", "chave": None, "modelo": "padrao"}
OK, F = [], []
def conf(n, c, x=""):
    (OK if c else F).append(n); print(("  OK   " if c else "  FALHA ") + n + (f"  ({x})" if x != "" else ""))
CH = []
def tom(d, s=0.8, h=400):
    subprocess.run([str(app.FFMPEG), "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={h}:duration={s}", "-ac", "1", "-c:a", "libmp3lame", str(d)], check=True, creationflags=app.SEM_JANELA)
class M:
    def call(self, nome, a, tentativas=1):
        CH.append(a["text"]); return {"audio_url": "fake://x", "engine": "elevenlabs"}
class H: m = M()
app.hg = lambda: H(); app.baixar = lambda u, d: tom(d, 1.0, 300 + 40 * len(CH)); app.clonar = lambda i, n, log: i.split(":")[-1]
app.voice_id_de = lambda i: i.split(":")[-1] if i else None
titulo = "zz estrutura"; p = app.SAIDA / titulo; shutil.rmtree(p, ignore_errors=True)
mapa = {"A": {"id": "hg:va", "nome": "A"}, "B": {"id": "hg:vb", "nome": "B"}}
fs = [{"personagem": "A", "texto": "Um."}, {"personagem": "B", "texto": "Dois."}, {"personagem": "A", "texto": "Tres."}]
print("custo e 1ª geração")
c = app.custo_gerar(titulo, fs, mapa); conf("custo inicial = tudo", (c["total"], c["falas"]) == (3 + 5 + 5, 3), c)
app.gerar(titulo, fs, mapa); conf("3 chamadas", len(CH) == 3, CH)
marca = {i: (p / app.nome_arquivo(i + 1, f["personagem"])).read_bytes()[:4000] for i, f in enumerate(fs)}
print("acrescenta fala no meio")
fs2 = [fs[0], {"personagem": "B", "texto": "Nova aqui."}, fs[1], fs[2]]
c = app.custo_gerar(titulo, fs2, mapa); conf("custo = só a nova", (c["total"], c["falas"]) == (10, 1), c)
CH.clear(); app.gerar(titulo, fs2, mapa); conf("só 1 pedido pago", CH == ["Nova aqui."], CH)
arqs = sorted(x.name for x in p.glob("*.mp3") if x.name != "roteiro completo.mp3"); conf("4 arquivos com os números novos", arqs == ["001 - A.mp3", "002 - B.mp3", "003 - B.mp3", "004 - A.mp3"], arqs)
conf("áudio antigo foi junto com a fala", (p / "003 - B.mp3").read_bytes()[:4000] == marca[1] and (p / "004 - A.mp3").read_bytes()[:4000] == marca[2])
conf("sem sobra de _reuso", not (p / "_reuso").exists())
conf("nada em versões antigas por só mudar de número", not list((p / "versões antigas").glob("*")) if (p / "versões antigas").exists() else True)
print("tira fala, troca a ordem")
fs3 = [fs2[2], fs2[0], fs2[3]]
c = app.custo_gerar(titulo, fs3, mapa); conf("reordenar custa zero", c["total"] == 0, c)
CH.clear(); app.gerar(titulo, fs3, mapa); conf("nenhum pedido pago", CH == [], CH)
pj = json.loads((p / "projeto.json").read_text(encoding="utf-8")); conf("projeto com 3 falas na ordem nova", [f["texto"] for f in pj["falas"]] == ["Dois.", "Um.", "Tres."])
print("troca quem fala (voz diferente) paga só essa")
fs4 = [{"personagem": "A", "texto": "Dois."}, fs3[1], fs3[2]]
c = app.custo_gerar(titulo, fs4, mapa); conf("só a fala trocada", (c["total"], c["falas"]) == (5, 1), c)
print("recorte")
longo = "First part of it. Second part here."
pa = p / app.nome_arquivo(1, "A")
pj["falas"][0].update(texto=longo, arquivo=pa.name); app.salvar_projeto(p, pj); tom(pa, 6.0)
app.alinhar_fala = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sem ouvido no teste"))
r = app.recortar(titulo, 0, longo.index("Second"), len(longo)); print("  ", r)
conf("sem ouvido: corte proporcional", not r["exato"] and 2.5 < r["dur"] < 3.5, r["dur"]); conf("arquivo do trecho existe", pathlib.Path(r["arquivo"]).exists() and app.caminho_audio(r["id"]) is not None)
toks = [{"ini": 0.0 + k, "fim": 0.9 + k} for k in range(7)]
app.alinhar_fala = lambda *a, **k: {"tokens": toks}
r = app.recortar(titulo, 0, longo.index("Second"), longo.index(" here")); print("  ", r)
conf("com ouvido: corta na palavra", r["exato"] and abs(r["dur"] - (1.9 + 0.1)) < 0.15, r["dur"])
try:
    app.recortar(titulo, 0, 3, 3); conf("trecho vazio recusado", False)
except RuntimeError: conf("trecho vazio recusado", True)
shutil.rmtree(p, ignore_errors=True)
print(f"\n{len(OK)} OK, {len(F)} falha(s)", F)
