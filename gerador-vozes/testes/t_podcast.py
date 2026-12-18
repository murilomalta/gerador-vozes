"""Modo podcast sem gastar crédito: falas = tons com silêncio nas pontas; Codex de verdade (grátis para a voz)."""
import sys, json, shutil, subprocess, pathlib, xml.dom.minidom as md, tempfile
sys.argv = ["x", "--sem-navegador"]
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # pasta do app, onde quer que esteja
import app, podcast
# 25/11/2026: o teste usa o HeyGen DE MENTIRA, nunca a conta escolhida no app (com a ElevenLabs escolhida ele chamava a API de verdade)
app.motor = lambda: {"tipo": "heygen", "conta": "heygen", "chave": None, "modelo": "padrao"}
podcast.configurar(app)
OK, F = [], []
def conf(n, c, x=""):
    (OK if c else F).append(n); print(("  OK   " if c else "  FALHA ") + n + (f"  ({x})" if x != "" else ""))
def tom(d, seg, hz=440, pad=0.25):
    subprocess.run([str(app.FFMPEG), "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration={seg}", "-af",
                    f"adelay={int(pad*1000)}:all=1,apad=pad_dur={pad}", "-ac", "1", "-c:a", "libmp3lame", str(d)], check=True, creationflags=app.SEM_JANELA)
pasta = pathlib.Path(tempfile.mkdtemp()) / "Doug's podcast"; pasta.mkdir()
ROTEIRO = """AVATAR 01: So I tried it for two weeks and honestly my sleep changed completely.
AVATAR 02: Wait, really? You always said you never believed in this kind of thing.
AVATAR 01: I know, I know. But my sister kept sending me stories, so I gave it a, well...
AVATAR 02: And what happened on the first night?
AVATAR 01: I fell asleep in ten minutes and woke up before the alarm, which never happens to me.
AVATAR 02: That is wild. Tell me what you actually did, step by step.
AVATAR 01: Nothing fancy, just a small routine before bed and a glass of water.
AVATAR 02: Okay, I need to try this myself starting tonight."""
falas = app.ler_roteiro(ROTEIRO)   # texto no próprio teste: não depende de arquivo do Drive
for i, f in enumerate(falas, 1):
    f["arquivo"] = app.nome_arquivo(i, f["personagem"]); f["voz"] = "hg:x"
    tom(pasta / f["arquivo"], max(0.5, len(f["texto"]) / 15), 300 if "01" in f["personagem"] else 500)
print("1) ritmo e XML sem elementos")
r = podcast.montar(pasta, falas)
print("  ", r)
t = podcast.linha_do_tempo(pasta, falas, podcast.ler(pasta))
print("   inícios:", [(x["i"], x["inicio"], round(x["ini_c"], 2)) for x in t])
conf("corta o silêncio da ponta (não apaga: fica no Premiere)", all(x["ini_c"] > 0.15 for x in t))
conf("frase cortada: o outro entra em cima", t[3]["inicio"] < t[2]["inicio"] + t[2]["fim_c"] - t[2]["ini_c"])
d = md.parse(r["sem_xml"]); tr = d.getElementsByTagName("sequence")[0].getElementsByTagName("audio")[0].getElementsByTagName("track")
conf("sem elementos = 3 camadas (2 pessoas + sala)", len(tr) == 3, len(tr))
conf("mp3 existe", pathlib.Path(r["sem_mp3"]).exists() and app.duracao(pathlib.Path(r["sem_mp3"])) > 3, app.duracao(pathlib.Path(r["sem_mp3"])))
print("2) Codex de verdade")
e, aviso = podcast.sugerir(pasta, falas)
print("   origem:", e["origem"], aviso); print("   elementos:", json.dumps(e["elementos"], ensure_ascii=False)); print("   transições:", e["transicoes"])
conf("veio do Codex", e["origem"] == "Codex")
conf("nada em cima da fala com promessa isolada", all(not podcast.PROTEGIDO.search(app.frases_de(falas[x["fala"]]["texto"])[x["frase"]]) for x in e["elementos"] if x["frase"] is not None))
print("3) reações simuladas: XML com elementos")
if not e["elementos"]:
    e["elementos"] = [{"id": "r1", "quem": "AVATAR 02", "texto": "[chuckles]", "fala": 3, "frase": None, "borda": "fim", "offset": 0.05, "ganho_db": -10, "ativo": True, "arquivo": ""}]
(pasta / "elementos").mkdir(exist_ok=True)
for x in e["elementos"]:
    p = pasta / "elementos" / f"{x['id']}.mp3"; tom(p, 0.3, 900, 0); x["arquivo"] = f"elementos/{p.name}"
podcast.salvar(pasta, e)
r = podcast.montar(pasta, falas); print("  ", r)
if r.get("com_xml"):
    d = md.parse(r["com_xml"]); tr = d.getElementsByTagName("sequence")[0].getElementsByTagName("audio")[0].getElementsByTagName("track")
    conf("com elementos = mais camadas", len(tr) >= 4, len(tr))
    conf("apóstrofo no nome ok", "Doug" in pathlib.Path(r["com_xml"]).name)
print("4) proteções")
els, tr = podcast.validar({"elementos": [{"quem": "AVATAR 02", "texto": "Grow 5 inches now", "fala": 1}, {"quem": "NINGUEM", "texto": "Yeah.", "fala": 1}, {"quem": "avatar 02", "texto": "Mhm.", "fala": 99}, {"quem": "AVATAR 01", "texto": "Mhm.", "fala": 1, "offset": 9}], "transicoes": {"0": -5, "99": 1}}, falas)
conf("recusa número, pessoa inventada e fala que não existe", len(els) == 1, els)
conf("limita sobreposição", tr == {"0": -0.25}, tr)
e2 = podcast.ler(pasta); e2["elementos"][0]["ativo"] = False; podcast.salvar(pasta, e2)
n1 = podcast.custo(e2); conf("custo só conta o que falta gerar", n1 == 0, n1)
shutil.rmtree(pasta.parent, ignore_errors=True)
print(f"\n{len(OK)} OK, {len(F)} falha(s)", F)
